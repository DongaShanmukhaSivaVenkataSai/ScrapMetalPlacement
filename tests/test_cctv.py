import shutil
import subprocess

import pytest

from problem2.vision.cctv import (
    CameraHub,
    CameraStream,
    InvalidCameraUrl,
    ffmpeg_command,
    mask_url,
    split_jpegs,
    validate_url,
)

JPEG_A = b"\xff\xd8AAAA\xff\xd9"
JPEG_B = b"\xff\xd8BB\xff\xd9"


def test_split_jpegs_keeps_partial_frame():
    frames, tail = split_jpegs(b"junk" + JPEG_A + JPEG_B + b"\xff\xd8CC")
    assert frames == [JPEG_A, JPEG_B]
    assert tail == b"\xff\xd8CC"
    frames, tail = split_jpegs(tail + b"\xff\xd9")
    assert frames == [b"\xff\xd8CC\xff\xd9"] and tail == b""


def test_mask_url_hides_password():
    assert mask_url("rtsp://admin:secret@10.0.0.5:554/Streams/101") == "rtsp://admin:***@10.0.0.5:554/Streams/101"
    assert mask_url("rtsp://10.0.0.5:8554/cam") == "rtsp://10.0.0.5:8554/cam"


@pytest.mark.parametrize("url", ["file:///etc/passwd", "/dev/video0", "-i x", "rtsp://", "ftp://host/x"])
def test_validate_url_rejects_non_network_inputs(url):
    with pytest.raises(InvalidCameraUrl):
        validate_url(url)


def test_rtsp_uses_tcp_transport():
    cmd = ffmpeg_command("rtsp://10.0.0.5:8554/cam")
    assert cmd[cmd.index("-rtsp_transport") + 1] == "tcp"
    assert cmd[cmd.index("-i") + 1] == "rtsp://10.0.0.5:8554/cam"


def test_hub_in_memory_and_url_update():
    hub = CameraHub(path=None)
    statuses = hub.statuses()
    assert len(statuses) == 4 and all(s.state == "not_configured" for s in statuses)
    st = hub.set_url("CAM-01", "rtsp://admin:pw@10.0.0.5/1")
    assert st.configured and st.url == "rtsp://admin:***@10.0.0.5/1" and st.state == "idle"
    assert hub.set_url("CAM-01", "").state == "not_configured"
    assert hub.stream("CAM-01") is None


def test_hub_persists_urls(tmp_path):
    path = tmp_path / "cameras.json"
    CameraHub(path=path).set_url("CAM-02", "rtsp://10.0.0.7:8554/cam")
    assert (path.stat().st_mode & 0o777) == 0o600
    assert CameraHub(path=path).statuses()[1].url == "rtsp://10.0.0.7:8554/cam"


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_stream_decodes_frames_with_ffmpeg(tmp_path):
    # A local test clip stands in for a camera (the URL check lives in CameraHub, not CameraStream).
    clip = tmp_path / "clip.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=10",
                    "-t", "3", "-pix_fmt", "yuv420p", str(clip)], check=True)
    stream = CameraStream(str(clip))
    try:
        jpeg = stream.wait_frame(timeout_s=15)
        assert jpeg is not None and jpeg.startswith(b"\xff\xd8") and jpeg.endswith(b"\xff\xd9")
        assert stream.state()[0] == "live"
    finally:
        stream.stop()


# --- API ---

def test_cameras_require_sign_in(anon_client):
    assert anon_client.get("/api/cctv/cameras").status_code == 401


def test_viewer_lists_cameras(viewer_client):
    res = viewer_client.get("/api/cctv/cameras")
    assert res.status_code == 200
    assert [c["camera_id"] for c in res.json()] == ["CAM-01", "CAM-02", "CAM-03", "CAM-04"]


def test_only_admin_sets_camera_url(operator_client, admin_client):
    body = {"url": "rtsp://admin:secret@10.0.0.5:554/1"}
    assert operator_client.put("/api/cctv/cameras/CAM-01", json=body).status_code == 403
    res = admin_client.put("/api/cctv/cameras/CAM-01", json=body)
    assert res.status_code == 200
    assert "secret" not in res.text
    listed = admin_client.get("/api/cctv/cameras").json()
    assert listed[0]["configured"] and "secret" not in str(listed)


def test_bad_camera_url_and_unknown_camera(admin_client):
    assert admin_client.put("/api/cctv/cameras/CAM-01", json={"url": "file:///etc/passwd"}).status_code == 400
    assert admin_client.put("/api/cctv/cameras/CAM-99", json={"url": ""}).status_code == 404
    assert admin_client.get("/api/cctv/CAM-99/stream").status_code == 404


def test_stream_of_unconfigured_camera_is_conflict(viewer_client):
    assert viewer_client.get("/api/cctv/CAM-01/stream").status_code == 409
    assert viewer_client.get("/api/cctv/CAM-01/snapshot").status_code == 409
