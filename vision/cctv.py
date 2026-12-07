"""CCTV feeds: pull RTSP/HTTP camera streams and re-serve them to the browser as JPEG frames.

Browsers cannot play RTSP, so each camera gets one ffmpeg process that decodes the stream and
writes MJPEG (back-to-back JPEGs) to stdout. A reader thread keeps the latest frame; the API sends
it to any number of dashboard viewers. ffmpeg is started on first view and stopped when nobody
has asked for a frame for `idle_timeout_s`, so unwatched cameras cost nothing.

A laptop webcam published with MediaMTX + ffmpeg, a phone app (IP Webcam) and a real IP camera
(Hikvision/Dahua/CP Plus) all look the same here: only the URL in data/cameras.json changes.
"""

import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Dict, List, Literal, Optional, Tuple, Union
from urllib.parse import urlsplit, urlunsplit

from pydantic import BaseModel, Field

DEFAULT_CAMERAS_FILE = Path(__file__).resolve().parent.parent / "data" / "cameras.json"

# Fixed camera slots shown on the dashboard; only their URLs are configurable.
DEFAULT_CAMERAS: List[Tuple[str, str]] = [
    ("CAM-01", "Inbound Gate & Weighbridge"),
    ("CAM-02", "Zone A · Steel Scrap Bays"),
    ("CAM-03", "Zone B/D · Sponge Iron & Cast Iron"),
    ("CAM-04", "Melt Shop · Furnaces F1–F4"),
]

# Only network streams: a file:// or bare path would let an admin read server files via ffmpeg.
ALLOWED_SCHEMES = ("rtsp", "rtsps", "http", "https")

STREAM_FPS = 5               # frames/s sent to the browser (CCTV review doesn't need more)
MAX_WIDTH = 960              # downscale large camera streams before JPEG encoding
JPEG_QUALITY = 7             # ffmpeg -q:v (2 = best, 31 = worst)
IDLE_TIMEOUT_S = 30.0        # stop ffmpeg when no viewer has asked for a frame this long
RETRY_DELAY_S = 3.0          # wait before restarting ffmpeg after the stream drops
CONNECT_TIMEOUT_US = 10_000_000  # ffmpeg network timeout (microseconds)
STALE_FRAME_S = 10.0         # a frame older than this means the feed has stalled

_SOI = b"\xff\xd8"
_EOI = b"\xff\xd9"

CameraState = Literal["not_configured", "idle", "connecting", "live", "error"]


class CameraConfig(BaseModel):
    camera_id: str
    name: str
    url: str = ""


class CameraStatus(BaseModel):
    camera_id: str
    name: str
    configured: bool
    url: str = Field(default="", description="Stream URL with any password masked")
    state: CameraState
    last_frame_age_s: Optional[float] = None
    error: Optional[str] = None


class InvalidCameraUrl(ValueError):
    pass


def validate_url(url: str) -> str:
    url = url.strip()
    if not url:
        return ""
    parts = urlsplit(url)
    if parts.scheme.lower() not in ALLOWED_SCHEMES or not parts.hostname:
        raise InvalidCameraUrl(f"Use an rtsp://, rtsps://, http:// or https:// camera URL (got '{mask_url(url)}').")
    return url


def mask_url(url: str) -> str:
    """rtsp://admin:secret@host/x -> rtsp://admin:***@host/x (camera passwords never leave the server)."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return "<invalid url>"
    if parts.password is None:
        return url
    host = parts.hostname or ""
    if parts.port:
        host = f"{host}:{parts.port}"
    return urlunsplit(parts._replace(netloc=f"{parts.username}:***@{host}"))


def split_jpegs(buffer: bytes) -> Tuple[List[bytes], bytes]:
    """Cut complete JPEGs out of an MJPEG byte stream; returns (frames, unconsumed tail)."""
    frames = []
    while True:
        start = buffer.find(_SOI)
        if start < 0:
            return frames, b""
        end = buffer.find(_EOI, start + 2)
        if end < 0:
            return frames, buffer[start:]
        frames.append(buffer[start:end + 2])
        buffer = buffer[end + 2:]


def ffmpeg_command(url: str, ffmpeg: str = "ffmpeg") -> List[str]:
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin"]
    scheme = urlsplit(url).scheme.lower()
    if scheme in ("rtsp", "rtsps"):
        # TCP survives Wi-Fi packet loss far better than the UDP default.
        cmd += ["-rtsp_transport", "tcp", "-timeout", str(CONNECT_TIMEOUT_US)]
    elif scheme in ("http", "https"):
        cmd += ["-rw_timeout", str(CONNECT_TIMEOUT_US)]
    cmd += [
        "-i", url, "-an",
        "-vf", f"fps={STREAM_FPS},scale='min({MAX_WIDTH},iw)':-2",
        "-q:v", str(JPEG_QUALITY), "-f", "mjpeg", "pipe:1",
    ]
    return cmd


class CameraStream:
    """One camera's ffmpeg decoder, started on demand and stopped when idle."""

    def __init__(self, url: str, ffmpeg: Optional[str] = None, idle_timeout_s: float = IDLE_TIMEOUT_S):
        self.url = url
        self.ffmpeg = ffmpeg or shutil.which("ffmpeg")
        self.idle_timeout_s = idle_timeout_s
        self._frame: Optional[bytes] = None
        self._frame_at = 0.0
        self._seq = 0
        self._last_access = 0.0
        self._error: Optional[str] = None
        self._proc: Optional[subprocess.Popen] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._lock = threading.Lock()

    # --- viewer side ---------------------------------------------------------

    def touch(self) -> None:
        """Mark the feed as watched, starting ffmpeg if it isn't running."""
        with self._lock:
            self._last_access = time.monotonic()
            if self._thread and self._thread.is_alive():
                return
            if not self.ffmpeg:
                self._error = "ffmpeg is not installed on the server."
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name=f"cctv-{self.url[:30]}", daemon=True)
            self._thread.start()

    def latest(self) -> Tuple[int, Optional[bytes]]:
        with self._lock:
            return self._seq, self._frame

    def wait_frame(self, timeout_s: float = 10.0) -> Optional[bytes]:
        """Latest fresh frame, waiting up to timeout_s for the first one (snapshots)."""
        deadline = time.monotonic() + timeout_s
        while True:
            self.touch()
            with self._lock:
                if self._frame is not None and time.monotonic() - self._frame_at < STALE_FRAME_S:
                    return self._frame
            if time.monotonic() >= deadline:
                return None
            time.sleep(0.1)

    def state(self) -> Tuple[CameraState, Optional[float], Optional[str]]:
        with self._lock:
            running = bool(self._thread and self._thread.is_alive())
            age = time.monotonic() - self._frame_at if self._frame is not None else None
            if running and age is not None and age < STALE_FRAME_S:
                return "live", round(age, 1), None
            if self._error:
                return "error", age, self._error
            return ("connecting" if running else "idle"), age, None

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            proc = self._proc
        if proc and proc.poll() is None:
            proc.kill()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=5)

    # --- decoder thread ------------------------------------------------------

    def _idle(self) -> bool:
        with self._lock:
            return time.monotonic() - self._last_access > self.idle_timeout_s

    def _run(self) -> None:
        while not self._stop.is_set() and not self._idle():
            self._run_ffmpeg_once()
            if self._stop.wait(RETRY_DELAY_S):
                break

    def _run_ffmpeg_once(self) -> None:
        try:
            proc = subprocess.Popen(ffmpeg_command(self.url, self.ffmpeg), stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except OSError as e:
            with self._lock:
                self._error = f"Could not start ffmpeg: {e}"
            return
        with self._lock:
            self._proc = proc
        stderr_tail: List[bytes] = []
        err_thread = threading.Thread(target=_drain, args=(proc.stderr, stderr_tail), daemon=True)
        err_thread.start()

        buffer = b""
        try:
            while not self._stop.is_set():
                chunk = proc.stdout.read1(65536)
                if not chunk:
                    break
                frames, buffer = split_jpegs(buffer + chunk)
                if frames:
                    with self._lock:
                        self._frame = frames[-1]
                        self._frame_at = time.monotonic()
                        self._seq += 1
                        self._error = None
                if self._idle():
                    break
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            err_thread.join(timeout=1)
            if not self._stop.is_set() and not self._idle():
                msg = b"".join(stderr_tail).decode(errors="replace").strip().splitlines()
                with self._lock:
                    self._error = (msg[-1] if msg else "Stream ended.")[:300]


def _drain(pipe, tail: List[bytes], keep: int = 20) -> None:
    for line in iter(pipe.readline, b""):
        tail.append(line)
        del tail[:-keep]


class CameraHub:
    """Camera slots + their URLs (data/cameras.json) and the running streams. path=None: in memory."""

    def __init__(self, path: Optional[Union[Path, str]] = DEFAULT_CAMERAS_FILE, ffmpeg: Optional[str] = None):
        self.path = Path(path) if path else None
        self.ffmpeg = ffmpeg
        self._cameras: Dict[str, CameraConfig] = {cid: CameraConfig(camera_id=cid, name=name)
                                                  for cid, name in DEFAULT_CAMERAS}
        self._streams: Dict[str, CameraStream] = {}
        self._lock = threading.Lock()
        self._load()

    def _load(self) -> None:
        if not self.path or not self.path.exists():
            return
        data = json.loads(self.path.read_text())
        for cam in data.get("cameras", []):
            cfg = CameraConfig.model_validate(cam)
            if cfg.camera_id in self._cameras:
                self._cameras[cfg.camera_id].url = cfg.url

    def _save(self) -> None:
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"cameras": [c.model_dump() for c in self._cameras.values()]}
        tmp = self.path.with_suffix(".tmp")
        # Owner-only permissions: camera URLs often carry the NVR password.
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(payload, f, indent=2)
        os.replace(tmp, self.path)

    def has(self, camera_id: str) -> bool:
        return camera_id in self._cameras

    def statuses(self) -> List[CameraStatus]:
        with self._lock:
            cams = list(self._cameras.values())
            streams = dict(self._streams)
        out = []
        for cam in cams:
            if not cam.url:
                state, age, err = "not_configured", None, None
            elif cam.camera_id in streams:
                state, age, err = streams[cam.camera_id].state()
            else:
                state, age, err = "idle", None, None
            out.append(CameraStatus(camera_id=cam.camera_id, name=cam.name, configured=bool(cam.url),
                                    url=mask_url(cam.url), state=state, last_frame_age_s=age, error=err))
        return out

    def set_url(self, camera_id: str, url: str) -> CameraStatus:
        url = validate_url(url)
        with self._lock:
            cam = self._cameras[camera_id]
            cam.url = url
            old = self._streams.pop(camera_id, None)
            self._save()
        if old:
            old.stop()
        return next(s for s in self.statuses() if s.camera_id == camera_id)

    def stream(self, camera_id: str) -> Optional[CameraStream]:
        """The camera's stream (started), or None if no URL is set."""
        with self._lock:
            cam = self._cameras[camera_id]
            if not cam.url:
                return None
            stream = self._streams.get(camera_id)
            if stream is None:
                stream = self._streams[camera_id] = CameraStream(cam.url, ffmpeg=self.ffmpeg)
        stream.touch()
        return stream

    def stop_all(self) -> None:
        with self._lock:
            streams = list(self._streams.values())
        for s in streams:
            s.stop()
