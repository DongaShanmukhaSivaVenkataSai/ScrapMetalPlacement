import math

import pytest

from problem2.simulation.gps import (
    EARTH_RADIUS_M,
    STALE_AFTER_S,
    GpsCalibration,
    GpsTracker,
    UnknownDevice,
    to_yard,
)

LAT0, LON0 = 19.8410, 75.8860
M_PER_DEG_LAT = math.pi * EARTH_RADIUS_M / 180


def north(m):
    return LAT0 + m / M_PER_DEG_LAT


def east(m):
    return LON0 + m / (M_PER_DEG_LAT * math.cos(math.radians(LAT0)))


def cal(**kw):
    return GpsCalibration(origin_lat=LAT0, origin_lon=LON0, **kw)


def test_default_orientation_east_is_right_north_is_up():
    x, y = to_yard(LAT0, east(10), cal())
    assert x == pytest.approx(60, abs=0.01) and y == pytest.approx(50, abs=0.01)
    x, y = to_yard(north(10), LON0, cal())
    assert x == pytest.approx(50, abs=0.01) and y == pytest.approx(40, abs=0.01)


def test_rotation_and_scale():
    # Yard x-axis pointing north: walking north moves +x; walking east moves +y (down the map).
    x, y = to_yard(north(10), LON0, cal(rotation_deg=0))
    assert (x, y) == (pytest.approx(60, abs=0.01), pytest.approx(50, abs=0.01))
    x, y = to_yard(LAT0, east(10), cal(rotation_deg=0))
    assert (x, y) == (pytest.approx(50, abs=0.01), pytest.approx(60, abs=0.01))
    x, _ = to_yard(LAT0, east(4), cal(scale=5))
    assert x == pytest.approx(70, abs=0.01)


class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_states_go_waiting_uncalibrated_live_stale():
    clock = FakeClock()
    gps = GpsTracker(path=None, clock=clock)
    assert gps.states()[0].state == "off"
    gps.set_enabled("CRANE-1", True)
    assert gps.states()[0].state == "waiting"
    gps.ingest("crane-1", LAT0, LON0, accuracy_m=4)
    assert gps.states()[0].state == "uncalibrated"
    gps.calibrate_here("CRANE-1", (50, 50))
    gps.ingest("CRANE-1", LAT0, east(20), accuracy_m=4)
    st = gps.states()[0]
    assert st.state == "live" and st.position[0] == pytest.approx(70, abs=0.01) and st.inside_yard
    clock.t += STALE_AFTER_S + 1
    assert gps.states()[0].state == "stale"


def test_unknown_device_rejected():
    with pytest.raises(UnknownDevice):
        GpsTracker(path=None).ingest("PHONE-7", LAT0, LON0)


def test_calibrate_needs_a_fix():
    with pytest.raises(LookupError):
        GpsTracker(path=None).calibrate_here("CRANE-1", (50, 50))


def test_apply_overrides_only_live_gps_cranes():
    gps = GpsTracker(path=None)
    gps.ingest("CRANE-1", LAT0, LON0)
    gps.calibrate_here("CRANE-1", (30, 70))
    gps.set_enabled("CRANE-1", True)
    status = {"cranes": [{"crane_id": "CRANE-1", "live_position": [40, 25], "phase": "IDLE"},
                         {"crane_id": "CRANE-2", "live_position": [40, 75], "phase": "TRAVELING"}]}
    gps.apply(status)
    c1, c2 = status["cranes"]
    assert c1["position_source"] == "gps" and c1["phase"] == "GPS" and c1["live_position"] == [30, 70]
    assert c2["position_source"] == "sim" and c2["live_position"] == [40, 75]


def test_settings_persist_with_owner_only_file(tmp_path):
    path = tmp_path / "gps.json"
    gps = GpsTracker(path=path)
    gps.set_enabled("CRANE-2", True)
    gps.update_calibration(rotation_deg=45, scale=2)
    assert (path.stat().st_mode & 0o777) == 0o600
    again = GpsTracker(path=path)
    assert again.token == gps.token and again.enabled["CRANE-2"]
    assert again.calibration.rotation_deg == 45 and again.calibration.scale == 2


# --- API ---

def ingest_url(token, **params):
    q = "&".join(f"{k}={v}" for k, v in params.items())
    return f"/api/gps/ingest/{token}?{q}"


def test_ingest_requires_valid_token(anon_client):
    from problem2.web import app as web_app
    tok = web_app.gps_tracker.token
    assert anon_client.get(ingest_url("wrong-token", id="CRANE-1", lat=LAT0, lon=LON0)).status_code == 404
    res = anon_client.post(ingest_url(tok, id="CRANE-1", lat=LAT0, lon=LON0, speed=2, accuracy=5))
    assert res.status_code == 200 and res.json()["crane_id"] == "CRANE-1"
    assert anon_client.get(ingest_url(tok, id="CRANE-9", lat=LAT0, lon=LON0)).status_code == 400
    assert anon_client.get(ingest_url(tok, id="CRANE-1", lat=95, lon=LON0)).status_code == 400
    assert anon_client.get(ingest_url(tok, id="CRANE-1", lat="x", lon=LON0)).status_code == 400


def test_status_is_viewer_and_hides_token(anon_client, viewer_client):
    assert anon_client.get("/api/gps/status").status_code == 401
    res = viewer_client.get("/api/gps/status")
    from problem2.web import app as web_app
    assert res.status_code == 200 and web_app.gps_tracker.token not in res.text
    assert [c["crane_id"] for c in res.json()["cranes"]] == ["CRANE-1", "CRANE-2"]


def test_toggle_needs_operator_and_config_needs_admin(viewer_client, operator_client, admin_client):
    assert viewer_client.put("/api/gps/cranes/CRANE-1", json={"enabled": True}).status_code == 403
    assert operator_client.put("/api/gps/cranes/CRANE-1", json={"enabled": True}).status_code == 200
    assert operator_client.put("/api/gps/cranes/CRANE-9", json={"enabled": True}).status_code == 404
    assert operator_client.get("/api/gps/config").status_code == 403
    cfg = admin_client.get("/api/gps/config").json()
    assert cfg["ingest_path"].startswith("/api/gps/ingest/")


def test_calibrate_api_and_simulation_status_uses_gps(admin_client):
    from problem2.web import app as web_app
    assert admin_client.post("/api/gps/calibrate", json={"crane_id": "CRANE-1"}).status_code == 409
    tok = web_app.gps_tracker.token
    admin_client.get(ingest_url(tok, id="CRANE-1", lat=LAT0, lon=LON0))
    assert admin_client.post("/api/gps/calibrate", json={"crane_id": "CRANE-1", "yard_x": 20, "yard_y": 80}).status_code == 200
    admin_client.put("/api/gps/cranes/CRANE-1", json={"enabled": True})
    cranes = admin_client.get("/api/simulation/status").json()["cranes"]
    assert cranes[0]["position_source"] == "gps" and cranes[0]["live_position"] == [20, 80]
    assert admin_client.put("/api/gps/calibration", json={"rotation_deg": 30, "scale": 3}).json()["scale"] == 3


def test_file_written_only_when_token_is_handed_out(tmp_path):
    path = tmp_path / "gps.json"
    gps = GpsTracker(path=path)
    assert not path.exists()
    token = gps.device_token()
    assert path.exists() and GpsTracker(path=path).token == token


def test_ingest_accepts_traccar_client_9_json(anon_client):
    from problem2.web import app as web_app
    tok = web_app.gps_tracker.token
    body = {"device_id": "CRANE-2", "location": {"timestamp": "2026-11-22T10:00:00Z", "is_moving": True,
            "coords": {"latitude": LAT0, "longitude": LON0, "accuracy": 3.5, "speed": -1, "heading": 90}}}
    res = anon_client.post(f"/api/gps/ingest/{tok}", json=body)
    assert res.status_code == 200 and res.json()["crane_id"] == "CRANE-2"
    batch = {"device_id": "CRANE-1", "location": [body["location"], body["location"]]}
    assert anon_client.post(f"/api/gps/ingest/{tok}", json=batch).json()["crane_id"] == "CRANE-1"
    assert anon_client.post(f"/api/gps/ingest/{tok}", json={"device_id": "CRANE-1"}).status_code == 400
    assert anon_client.post(f"/api/gps/ingest/{tok}", content=b"not json",
                            headers={"content-type": "application/json"}).status_code == 400
