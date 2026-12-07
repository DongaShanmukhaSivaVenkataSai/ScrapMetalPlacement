"""GPS crane tracking: map live GPS fixes onto the yard grid and override the simulated crane position.

A GPS unit (or a phone running the Traccar Client app) on each crane reports its position over
HTTP in the OsmAnd format (`?id=CRANE-1&lat=..&lon=..&accuracy=..`). The device identifier names the
crane. A one-click calibration ties the device's current spot to a yard point; from then on each fix
is converted to yard metres (x right, y down, as on the dashboard map) with a flat-earth projection,
which is accurate to centimetres over a 100 m yard.

Positions are kept in memory only; the token, calibration and per-crane GPS switches persist in
data/gps.json. GPS needs open sky: under a melt-shop roof a real overhead crane would use laser
distance meters or rail encoders feeding the same interface.
"""

import json
import math
import os
import secrets
import threading
import time
from collections import deque
from pathlib import Path
from typing import Callable, Deque, Dict, List, Literal, Optional, Sequence, Tuple, Union

from pydantic import BaseModel, Field

DEFAULT_GPS_FILE = Path(__file__).resolve().parent.parent / "data" / "gps.json"

CRANE_IDS: Tuple[str, ...] = ("CRANE-1", "CRANE-2")
YARD_SIZE_M = 100.0
STALE_AFTER_S = 15.0        # no fix for this long: the crane is shown as signal lost
TRAIL_POINTS = 30           # recent yard positions kept per crane for the map trail
EARTH_RADIUS_M = 6_371_008.8
KNOTS_TO_MPS = 0.514444     # the OsmAnd protocol reports speed in knots

GpsState = Literal["off", "uncalibrated", "waiting", "live", "stale"]


class GpsFix(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    accuracy_m: Optional[float] = Field(default=None, ge=0)
    speed_mps: Optional[float] = Field(default=None, ge=0)
    bearing_deg: Optional[float] = None
    received_at: float  # server wall-clock (epoch s); the device clock is not trusted for staleness


class GpsCalibration(BaseModel):
    origin_lat: Optional[float] = Field(default=None, ge=-90, le=90)
    origin_lon: Optional[float] = Field(default=None, ge=-180, le=180)
    origin_yard: Tuple[float, float] = (50.0, 50.0)
    rotation_deg: float = Field(default=90.0, description="Compass bearing of the yard's +x axis (90 = east)")
    scale: float = Field(default=1.0, gt=0, le=1000, description="Yard metres per real metre (>1 shrinks a demo area)")

    @property
    def calibrated(self) -> bool:
        return self.origin_lat is not None and self.origin_lon is not None


class CraneGps(BaseModel):
    crane_id: str
    enabled: bool
    state: GpsState
    position: Optional[Tuple[float, float]] = None
    inside_yard: Optional[bool] = None
    accuracy_m: Optional[float] = Field(default=None, description="Accuracy in yard metres (scaled)")
    speed_mps: Optional[float] = None
    age_s: Optional[float] = None
    lat: Optional[float] = None
    lon: Optional[float] = None
    trail: List[Tuple[float, float]] = Field(default_factory=list)


class UnknownDevice(ValueError):
    pass


def to_yard(lat: float, lon: float, cal: GpsCalibration) -> Tuple[float, float]:
    """GPS degrees -> yard metres (x right, y down). Flat-earth projection around the origin."""
    lat0, lon0 = math.radians(cal.origin_lat), math.radians(cal.origin_lon)
    east = (math.radians(lon) - lon0) * math.cos(lat0) * EARTH_RADIUS_M
    north = (math.radians(lat) - lat0) * EARTH_RADIUS_M
    th = math.radians(cal.rotation_deg)
    # Yard +x points along bearing th; yard +y (down on the map) is 90 degrees clockwise from it.
    along_x = east * math.sin(th) + north * math.cos(th)
    along_y = east * math.cos(th) - north * math.sin(th)
    return (cal.origin_yard[0] + cal.scale * along_x, cal.origin_yard[1] + cal.scale * along_y)


class GpsTracker:
    """Latest fix per crane, calibration and per-crane GPS switches. path=None keeps it in memory (tests)."""

    def __init__(self, path: Optional[Union[Path, str]] = DEFAULT_GPS_FILE,
                 crane_ids: Sequence[str] = CRANE_IDS, clock: Callable[[], float] = time.time):
        self.path = Path(path) if path else None
        self.crane_ids = tuple(crane_ids)
        self.clock = clock
        self.token = secrets.token_urlsafe(16)
        self.calibration = GpsCalibration()
        self.enabled: Dict[str, bool] = {cid: False for cid in self.crane_ids}
        self._fixes: Dict[str, GpsFix] = {}
        self._trails: Dict[str, Deque[Tuple[float, float]]] = {cid: deque(maxlen=TRAIL_POINTS) for cid in self.crane_ids}
        self._lock = threading.Lock()
        self._saved = False
        self._load()

    # --- persistence -----------------------------------------------------------

    def _load(self) -> None:
        if not self.path or not self.path.exists():
            return
        self._saved = True
        data = json.loads(self.path.read_text())
        self.token = data.get("token") or self.token
        self.calibration = GpsCalibration.model_validate(data.get("calibration", {}))
        for cid, on in data.get("enabled", {}).items():
            if cid in self.enabled:
                self.enabled[cid] = bool(on)

    def _save(self) -> None:
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"token": self.token, "calibration": self.calibration.model_dump(), "enabled": self.enabled}
        tmp = self.path.with_suffix(".tmp")
        # Owner-only permissions: the token lets a device move a crane on the dashboard.
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(payload, f, indent=2)
        os.replace(tmp, self.path)
        self._saved = True

    def device_token(self) -> str:
        """The token for device URLs, saved first so the URL survives a server restart."""
        with self._lock:
            if not self._saved:
                self._save()
            return self.token

    # --- device side -----------------------------------------------------------

    def crane_for_device(self, device_id: str) -> str:
        cid = device_id.strip().upper()
        if cid not in self.crane_ids:
            raise UnknownDevice(f"Device id must be one of {', '.join(self.crane_ids)} (got '{device_id}').")
        return cid

    def check_token(self, token: str) -> bool:
        return secrets.compare_digest(token.encode(), self.token.encode())

    def ingest(self, device_id: str, lat: float, lon: float, accuracy_m: Optional[float] = None,
               speed_mps: Optional[float] = None, bearing_deg: Optional[float] = None) -> str:
        cid = self.crane_for_device(device_id)
        fix = GpsFix(lat=lat, lon=lon, accuracy_m=accuracy_m, speed_mps=speed_mps,
                     bearing_deg=bearing_deg, received_at=self.clock())
        with self._lock:
            self._fixes[cid] = fix
            if self.calibration.calibrated:
                self._trails[cid].append(to_yard(lat, lon, self.calibration))
        return cid

    # --- admin / operator side -------------------------------------------------

    def regenerate_token(self) -> str:
        with self._lock:
            self.token = secrets.token_urlsafe(16)
            self._save()
            return self.token

    def set_enabled(self, crane_id: str, enabled: bool) -> None:
        with self._lock:
            self.enabled[crane_id] = enabled
            self._save()

    def update_calibration(self, rotation_deg: Optional[float] = None, scale: Optional[float] = None) -> GpsCalibration:
        with self._lock:
            data = self.calibration.model_dump()
            if rotation_deg is not None:
                data["rotation_deg"] = rotation_deg % 360
            if scale is not None:
                data["scale"] = scale
            self.calibration = GpsCalibration.model_validate(data)
            self._reset_trails()
            self._save()
            return self.calibration

    def calibrate_here(self, crane_id: str, yard_point: Tuple[float, float]) -> GpsCalibration:
        """The crane's latest fix becomes `yard_point`; rotation and scale are kept."""
        with self._lock:
            fix = self._fixes.get(crane_id)
            if fix is None:
                raise LookupError(f"No GPS fix received from {crane_id} yet.")
            self.calibration = self.calibration.model_copy(update={
                "origin_lat": fix.lat, "origin_lon": fix.lon, "origin_yard": tuple(yard_point)})
            self._reset_trails()
            self._save()
            return self.calibration

    def _reset_trails(self) -> None:
        for trail in self._trails.values():
            trail.clear()

    # --- dashboard side --------------------------------------------------------

    def states(self) -> List[CraneGps]:
        now = self.clock()
        with self._lock:
            cal = self.calibration
            out = []
            for cid in self.crane_ids:
                fix = self._fixes.get(cid)
                st = CraneGps(crane_id=cid, enabled=self.enabled[cid], state="off")
                if fix is not None:
                    st.age_s = round(now - fix.received_at, 1)
                    st.lat, st.lon = fix.lat, fix.lon
                    st.speed_mps = fix.speed_mps
                    if cal.calibrated:
                        x, y = to_yard(fix.lat, fix.lon, cal)
                        st.position = (round(x, 2), round(y, 2))
                        st.inside_yard = 0 <= x <= YARD_SIZE_M and 0 <= y <= YARD_SIZE_M
                        st.trail = [(round(px, 2), round(py, 2)) for px, py in self._trails[cid]]
                        if fix.accuracy_m is not None:
                            st.accuracy_m = round(fix.accuracy_m * cal.scale, 1)
                if st.enabled:
                    if fix is None:
                        st.state = "waiting"
                    elif not cal.calibrated:
                        st.state = "uncalibrated"
                    elif st.age_s > STALE_AFTER_S:
                        st.state = "stale"
                    else:
                        st.state = "live"
                out.append(st)
            return out

    def apply(self, status: dict) -> dict:
        """Overrides simulated crane positions in a DES status dict with live GPS ones."""
        by_id = {s.crane_id: s for s in self.states()}
        for crane in status.get("cranes", []):
            st = by_id.get(crane.get("crane_id"))
            if st is None or not st.enabled:
                crane["position_source"] = "sim"
                continue
            crane["position_source"] = "gps"
            crane["gps"] = st.model_dump(exclude={"trail", "lat", "lon"})
            if st.state == "live":
                crane["live_position"] = list(st.position)
                crane["phase"] = "GPS"
        return status
