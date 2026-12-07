import asyncio
import atexit
import os
import sys
from pathlib import Path
from typing import Optional, Dict, Any, List, Literal

# Ensure project root is in sys.path
root_dir = str(Path(__file__).resolve().parent.parent.parent)
if root_dir not in sys.path:
    sys.path.insert(0, root_dir)

from fastapi import FastAPI, HTTPException, Depends, Request
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, RedirectResponse, Response, StreamingResponse
from pydantic import BaseModel, Field, field_validator

from problem2.core.models import (
    ScrapBatch,
    MetalCategory,
    StorageType,
    PriorityLevel,
    FurnaceDemandLevel,
    PlacementResult,
    YardState,
)
from problem2.core.engine import ScrapPlacementEngine
from problem2.core.presets import SAMPLE_PRESET_BATCHES, get_empty_yard_state
from problem2.simulation.des_engine import DESEngine
from problem2.simulation.plant_day import build_plant_day, stock_opening
from problem2.simulation.gps import KNOTS_TO_MPS, CraneGps, GpsCalibration, GpsTracker, UnknownDevice
from problem2.core.furnace_specs import FURNACE_PROFILES, SCRAP_GRADES, ELEMENTS, PLAN_SAFETY_MARGIN
from problem2.core.recipe import Recipe, optimize_recipe, stock_overrides, yard_availability
from problem2.core.scheduler import DaySchedule, build_day_schedule
from problem2.core.auth import UserRecord
from problem2.vision.cctv import STREAM_FPS, CameraHub, CameraStatus, InvalidCameraUrl
from problem2.vision.audit import AuditReport, AuditStore, GateManifest, audit_image
from problem2.vision.features import ImageDecodeError, decode_base64_image
from problem2.vision.synthetic import KINDS as SAMPLE_IMAGE_KINDS, synthetic_jpeg
from problem2.web import auth

app = FastAPI(title="Scrap Metal Warehouse Placement API (Problem 2)")
app.include_router(auth.router)

# Role guards (viewer < operator < admin)
VIEWER = [Depends(auth.require_viewer)]
OPERATOR = [Depends(auth.require_operator)]
ADMIN = [Depends(auth.require_admin)]

# Shared in-memory placement engine and simulation engine
engine = ScrapPlacementEngine()
audit_store = AuditStore()
des_engine = DESEngine(placement_engine=engine, audit_store=audit_store)
cctv_hub = CameraHub()
gps_tracker = GpsTracker()
atexit.register(lambda: cctv_hub.stop_all())

static_dir = Path(__file__).resolve().parent / "static"


def _sim_status() -> dict:
    """DES status with live GPS positions replacing simulated ones for cranes switched to GPS."""
    return gps_tracker.apply(des_engine.get_status())


class RecommendRequest(BaseModel):
    batch: ScrapBatch
    custom_weights: Optional[Dict[str, float]] = None


class CommitRequest(BaseModel):
    batch: ScrapBatch
    bay_id: str


class DemandUpdateRequest(BaseModel):
    grade_or_cat: str
    furnace_id: str
    level: FurnaceDemandLevel


class SimStartRequest(BaseModel):
    truck_batches: Optional[List[Dict[str, Any]]] = None
    truck_interval_minutes: float = 15.0
    furnace_demands: Optional[List[Dict[str, Any]]] = None
    auto_run: bool = False
    max_time_seconds: Optional[float] = None
    # Problem 3: drive the furnaces from the heat scheduler instead of simple demands.
    use_heat_schedule: bool = False
    schedule_hours: float = Field(default=24.0, gt=0, le=72)
    heats_per_day: Optional[Dict[str, int]] = None
    recipe_mode: Literal["greedy", "day_optimal"] = "greedy"
    safety_margin: Optional[float] = Field(default=None, ge=0, le=0.2, description="Default: PLAN_SAFETY_MARGIN")
    # What feeds the simulation:
    #   "demo"      - 5 fixed trucks (or truck_batches), 15 min apart: a quick walk-through of the pipeline.
    #   "plant_day" - a seeded day of trucks in the plant's supply mix, plus opening stock: a realistic day.
    scenario: Literal["demo", "plant_day"] = "demo"
    seed: int = Field(default=1, ge=0, le=100000)
    start_yard: Literal["current", "empty"] = "current"
    opening_stock_days: float = Field(default=0.5, ge=0, le=2, description="plant_day: stock already in the yard")
    supply_ratio: float = Field(default=1.0, ge=0.2, le=2.0, description="plant_day: inbound t per furnace charge t")
    supply: Literal["planned", "market"] = Field(
        default="planned", description="plant_day: trucks follow the recipes (planned) or the open-market mix")
    # Run on a copy of the yard (default) so simulated placements and lifts never change the real
    # inventory. False = run on the live yard (old behaviour; demo scenario only).
    sandbox: bool = True


class RecipeRequest(BaseModel):
    furnace_id: str
    tap_tons: Optional[float] = Field(default=None, gt=0, le=100, description="Liquid steel to make (default: furnace size)")


class AuditRequest(BaseModel):
    image_b64: str = Field(..., max_length=12_000_000, description="Base64 image or data: URL")
    extra_images_b64: List[str] = Field(default_factory=list, max_length=4,
                                        description="More photos of the same load (fused with the first)")
    manifest: GateManifest = Field(default_factory=GateManifest)

    @field_validator("extra_images_b64")
    @classmethod
    def _limit_extra_size(cls, v: List[str]) -> List[str]:
        if any(len(x) > 12_000_000 for x in v):
            raise ValueError("each image must be under ~8 MB")
        return v


class ScheduleRequest(BaseModel):
    horizon_hours: float = Field(default=24.0, gt=0, le=72)
    heats_per_day: Optional[Dict[str, int]] = None
    recipe_mode: Literal["greedy", "day_optimal"] = "greedy"
    safety_margin: Optional[float] = Field(default=None, ge=0, le=0.2, description="Default: PLAN_SAFETY_MARGIN")


@app.get("/api/yard-state", dependencies=VIEWER)
def get_yard():
    """Returns the current state of the scrap yard (bays, furnaces, slots, demands)."""
    return engine.yard_state.model_dump()


@app.get("/api/presets", dependencies=VIEWER)
def get_presets():
    """Returns realistic scrap batch presets for quick demo testing."""
    return SAMPLE_PRESET_BATCHES


@app.post("/api/recommend", response_model=PlacementResult, dependencies=VIEWER)
def recommend_placement(req: RecommendRequest):
    """Executes the two-stage placement algorithm for an incoming scrap batch."""
    try:
        result = engine.recommend(req.batch, custom_weights=req.custom_weights)
        return result
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/commit", dependencies=OPERATOR)
def commit_placement(req: CommitRequest):
    """Places the scrap batch into the selected bay and updates yard inventory."""
    success, message = engine.commit_placement(req.batch, req.bay_id)
    if not success:
        raise HTTPException(status_code=400, detail=message)
    return {
        "success": True,
        "message": message,
        "yard_state": engine.yard_state.model_dump(),
    }


@app.post("/api/commit-manual", dependencies=OPERATOR)
def commit_manual_placement(req: CommitRequest):
    """Operator manual override: places scrap batch directly into selected bay."""
    success, message = engine.commit_placement(req.batch, req.bay_id)
    if not success:
        raise HTTPException(status_code=400, detail=f"Manual placement rejected: {message}")
    return {
        "success": True,
        "manual_override": True,
        "message": f"Manual override: {message}",
        "yard_state": engine.yard_state.model_dump(),
    }


@app.post("/api/reset", dependencies=ADMIN)
def reset_yard(prepopulate: bool = False):
    """Resets the yard. Defaults to empty (prepopulate=False), or benchmark if prepopulate=True."""
    engine.reset_yard(prepopulate=prepopulate)
    des_engine.reset()
    msg = "Yard loaded with benchmark state." if prepopulate else "Yard reset to completely empty state."
    return {
        "success": True,
        "message": msg,
        "yard_state": engine.yard_state.model_dump(),
    }


@app.post("/api/clear", dependencies=ADMIN)
def clear_yard():
    """Clears all inventory so all bays are completely empty."""
    engine.clear_yard()
    des_engine.reset()
    return {
        "success": True,
        "message": "All bays cleared. Yard is 100% empty.",
        "yard_state": engine.yard_state.model_dump(),
    }


@app.post("/api/update-demand", dependencies=OPERATOR)
def update_furnace_demand(req: DemandUpdateRequest):
    """Dynamically updates the expected demand of a furnace for a given scrap grade."""
    if req.grade_or_cat not in engine.yard_state.demand_profile.demands:
        engine.yard_state.demand_profile.demands[req.grade_or_cat] = {}
    engine.yard_state.demand_profile.demands[req.grade_or_cat][req.furnace_id] = req.level
    engine.save_state()
    return {
        "success": True,
        "demand_profile": engine.yard_state.demand_profile.model_dump(),
    }


# --- Discrete Event Simulation Endpoints ---

def _sim_yard():
    return des_engine.placement_engine.yard_state


def _sim_is_sandbox() -> bool:
    return des_engine.placement_engine is not engine


@app.post("/api/simulation/start", dependencies=OPERATOR)
def start_simulation(req: SimStartRequest):
    """Initializes and seeds the discrete event simulation."""
    global des_engine
    if req.scenario == "plant_day" and not req.sandbox:
        raise HTTPException(status_code=400, detail="The plant_day scenario adds stock, so it only runs on a copy of the yard.")
    if req.sandbox:
        base = engine.yard_state if req.start_yard == "current" else get_empty_yard_state()
        sim_engine = ScrapPlacementEngine(yard_state=base.model_copy(deep=True), state_file=None)
        # Simulated gate audits go to an in-memory log, not the plant's audit trail.
        des_engine = DESEngine(placement_engine=sim_engine, audit_store=AuditStore(path=None))
    else:
        sim_engine = engine
        if des_engine.placement_engine is not engine:
            des_engine = DESEngine(placement_engine=engine, audit_store=audit_store)
        des_engine.reset()

    notes = []
    if req.scenario == "plant_day":
        opening, arrivals = build_plant_day(req.seed, req.schedule_hours, req.supply_ratio, req.opening_stock_days,
                                            supply=req.supply)
        placed, tons, skipped = stock_opening(sim_engine, opening)
        for start_s, batch in arrivals:
            des_engine.schedule_truck_arrivals([batch], start_time=start_s)
        notes.append(f"Plant day (seed {req.seed}, {req.supply} supply): {tons:g} t opening stock placed ({placed} lots"
                     + (f"; {len(skipped)} did not fit" if skipped else "") + f"), "
                     f"{len(arrivals)} trucks arriving over {req.schedule_hours:g} h.")
    else:
        batches = req.truck_batches
        if not batches:
            # Default fleet, each truck with a synthetic gate photo so the Problem 1
            # audit runs in the simulation (the urgent HMS-1 load carries copper
            # contamination and is held at the gate).
            batches = [
                {**SAMPLE_PRESET_BATCHES["hms1_standard"], "sample_image": "clean_hms"},
                {**SAMPLE_PRESET_BATCHES["sponge_iron"], "sample_image": "sponge_iron"},
                {**SAMPLE_PRESET_BATCHES["copper_wire"], "sample_image": "copper_wire"},
                {**SAMPLE_PRESET_BATCHES["hms1_urgent"], "sample_image": "copper_in_hms"},
                {**SAMPLE_PRESET_BATCHES["cast_iron_heavy"], "sample_image": "cast_iron"},
            ]
        interval_s = max(60.0, req.truck_interval_minutes * 60.0)
        des_engine.schedule_truck_arrivals(batches, start_time=0.0, interval_s=interval_s)

    # 2. Furnace side: the Problem 3 heat scheduler, or simple periodic demands
    heats_scheduled = 0
    if req.use_heat_schedule:
        schedule = build_day_schedule(
            sim_engine.yard_state, horizon_hours=req.schedule_hours, heats_per_day=req.heats_per_day,
            recipe_mode=req.recipe_mode,
            safety_margin=PLAN_SAFETY_MARGIN if req.safety_margin is None else req.safety_margin,
        )
        heats_scheduled = des_engine.schedule_heats(schedule)
    elif req.furnace_demands:
        for fd in req.furnace_demands:
            furnace_id = fd.get("furnace_id", "F2")
            grade = fd.get("grade", "HMS-1")
            f_interval_s = float(fd.get("interval_minutes", 90.0)) * 60.0
            count = int(fd.get("count", 2))
            start_s = float(fd.get("start_minutes", 30.0)) * 60.0
            des_engine.schedule_furnace_demands(
                furnace_id=furnace_id,
                grade=grade,
                interval_s=f_interval_s,
                count=count,
                start_time=start_s,
            )
    else:
        # Default realistic furnace demand schedule
        des_engine.schedule_furnace_demands("F2", "HMS-1", interval_s=5400.0, count=2, start_time=1800.0)
        des_engine.schedule_furnace_demands("F1", "SPONGE_IRON", interval_s=7200.0, count=1, start_time=3600.0)

    des_engine.start()

    log_entries = []
    if req.auto_run:
        max_t = req.max_time_seconds if req.max_time_seconds else float('inf')
        log_entries = [e.to_dict() for e in des_engine.run(max_time=max_t)]

    if req.sandbox:
        notes.append("Running on a copy of the yard: the real inventory is not changed.")
    return {
        "success": True,
        "message": "Simulation initialized and started."
        + (f" {heats_scheduled} furnace heats scheduled." if req.use_heat_schedule else "")
        + (" " + " ".join(notes) if notes else ""),
        "status": _sim_status(),
        "log": log_entries if req.auto_run else des_engine.get_log(),
        "yard_state": _sim_yard().model_dump(),
        "sandbox": _sim_is_sandbox(),
    }


@app.post("/api/simulation/step", dependencies=OPERATOR)
def step_simulation():
    """Executes the next scheduled discrete event in the queue."""
    entry = des_engine.step()
    return {
        "success": True,
        "event": entry.to_dict() if entry else None,
        "status": _sim_status(),
        "yard_state": _sim_yard().model_dump(),
        "sandbox": _sim_is_sandbox(),
    }


@app.get("/api/simulation/status", dependencies=VIEWER)
def get_simulation_status():
    """Returns the live simulation clock, queue size, and crane statuses."""
    return _sim_status()


@app.get("/api/simulation/log", dependencies=VIEWER)
def get_simulation_log():
    """Returns the full chronological audit trail of simulated events."""
    return {"log": des_engine.get_log()}


@app.post("/api/simulation/stop", dependencies=OPERATOR)
def stop_simulation():
    """Stops the active simulation."""
    des_engine.stop()
    return {
        "success": True,
        "message": "Simulation stopped.",
        "status": _sim_status(),
    }


# --- Problem 3: Chemistry, Recipes & Heat Scheduling ---

@app.get("/api/furnace-specs", dependencies=VIEWER)
def get_furnace_specs():
    """Charge material chemistry/prices and per-furnace steel specifications (see furnace_specs.py for sources)."""
    return {
        "elements": list(ELEMENTS),
        "scrap_grades": {g: spec.model_dump() for g, spec in SCRAP_GRADES.items()},
        "furnaces": {fid: p.model_dump() for fid, p in FURNACE_PROFILES.items()},
        "plan_safety_margin": PLAN_SAFETY_MARGIN,
        "stock": yard_availability(engine.yard_state),
    }


@app.post("/api/recipe", response_model=Recipe, dependencies=VIEWER)
def get_recipe(req: RecipeRequest):
    """Cheapest in-spec charge (sponge iron + scrap + carbon units) for one heat, using current yard stock."""
    profile = FURNACE_PROFILES.get(req.furnace_id)
    if profile is None:
        raise HTTPException(status_code=404, detail=f"No furnace profile for '{req.furnace_id}'.")
    return optimize_recipe(profile, yard_availability(engine.yard_state), tap_tons=req.tap_tons,
                           safety_margin=PLAN_SAFETY_MARGIN, overrides=stock_overrides(engine.yard_state))


@app.post("/api/schedule", response_model=DaySchedule, dependencies=VIEWER)
def plan_schedule(req: ScheduleRequest):
    """Plans every furnace heat for the horizon (does not modify the yard)."""
    if req.heats_per_day:
        for fid, n in req.heats_per_day.items():
            if fid not in FURNACE_PROFILES or not 1 <= int(n) <= 16:
                raise HTTPException(status_code=400, detail=f"Invalid heats_per_day entry: {fid}={n}")
    return build_day_schedule(engine.yard_state, horizon_hours=req.horizon_hours, heats_per_day=req.heats_per_day,
                              recipe_mode=req.recipe_mode,
                              safety_margin=PLAN_SAFETY_MARGIN if req.safety_margin is None else req.safety_margin)


# --- Problem 1: Gate Image Audit ---

@app.post("/api/vision/audit", response_model=AuditReport)
def run_gate_audit(req: AuditRequest, user: UserRecord = Depends(auth.require_operator)):
    """Classifies the truck photo(s), checks them against the manifest/sensors, grades the load and logs the audit."""
    try:
        _, image_bytes = decode_base64_image(req.image_b64)
        extra = [decode_base64_image(x)[1] for x in req.extra_images_b64]
        report = audit_image(image_bytes, req.manifest, auditor=user.username, extra_images=extra)
    except ImageDecodeError as e:
        raise HTTPException(status_code=400, detail=str(e))
    audit_store.append(report)
    return report


@app.get("/api/vision/audits", response_model=List[AuditReport], dependencies=VIEWER)
def list_gate_audits(limit: int = 20):
    """Most recent gate audits (newest first)."""
    return audit_store.recent(max(1, min(limit, 200)))


@app.get("/api/vision/samples", dependencies=VIEWER)
def list_sample_images():
    """Synthetic demo images (procedurally generated, not real photos)."""
    return {"kinds": list(SAMPLE_IMAGE_KINDS)}


@app.get("/api/vision/samples/{kind}", dependencies=VIEWER)
def get_sample_image(kind: str):
    if kind not in SAMPLE_IMAGE_KINDS:
        raise HTTPException(status_code=404, detail=f"Unknown sample '{kind}'.")
    return Response(content=synthetic_jpeg(kind), media_type="image/jpeg")


# --- CCTV feeds ---

class CameraUrlRequest(BaseModel):
    url: str = Field(default="", max_length=1000, description="rtsp://, rtsps://, http:// or https://; empty disconnects")


def _camera_or_404(camera_id: str) -> None:
    if not cctv_hub.has(camera_id):
        raise HTTPException(status_code=404, detail=f"Unknown camera '{camera_id}'.")


@app.get("/api/cctv/cameras", response_model=List[CameraStatus], dependencies=VIEWER)
def list_cameras():
    """Camera slots with their (password-masked) URL and live state."""
    return cctv_hub.statuses()


@app.put("/api/cctv/cameras/{camera_id}", response_model=CameraStatus, dependencies=ADMIN)
def set_camera_url(camera_id: str, req: CameraUrlRequest):
    _camera_or_404(camera_id)
    try:
        return cctv_hub.set_url(camera_id, req.url)
    except InvalidCameraUrl as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/cctv/{camera_id}/stream", dependencies=VIEWER)
async def camera_stream(camera_id: str, request: Request):
    """MJPEG (multipart/x-mixed-replace) stream; an <img> tag plays it directly."""
    _camera_or_404(camera_id)
    stream = cctv_hub.stream(camera_id)
    if stream is None:
        raise HTTPException(status_code=409, detail="No URL is set for this camera.")

    async def frames():
        last_seq, waited = -1, 0.0
        while not await request.is_disconnected():
            stream.touch()
            seq, jpeg = stream.latest()
            if jpeg is not None and seq != last_seq:
                last_seq, waited = seq, 0.0
                yield (b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                       + str(len(jpeg)).encode() + b"\r\n\r\n" + jpeg + b"\r\n")
            else:
                waited += 1 / STREAM_FPS
                if waited > 20:  # no new frame for 20 s: end it; the dashboard reconnects
                    return
            await asyncio.sleep(1 / STREAM_FPS)

    return StreamingResponse(frames(), media_type="multipart/x-mixed-replace; boundary=frame",
                             headers={"Cache-Control": "no-store"})


@app.get("/api/cctv/{camera_id}/snapshot", dependencies=VIEWER)
async def camera_snapshot(camera_id: str):
    """Latest frame as a JPEG (waits up to 10 s for the first frame)."""
    _camera_or_404(camera_id)
    stream = cctv_hub.stream(camera_id)
    if stream is None:
        raise HTTPException(status_code=409, detail="No URL is set for this camera.")
    jpeg = await asyncio.to_thread(stream.wait_frame, 10.0)
    if jpeg is None:
        _, _, err = stream.state()
        raise HTTPException(status_code=503, detail=err or "Camera is not sending video.")
    return Response(content=jpeg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


# --- GPS crane tracking ---

def _require_gps_token(token: str) -> None:
    """Devices can't sign in, so the ingest URL carries a secret token instead of a session."""
    if not gps_tracker.check_token(token):
        raise HTTPException(status_code=404, detail="Not found")


def _num(value: Optional[str]) -> Optional[float]:
    try:
        return float(value) if value not in (None, "") else None
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Not a number: '{value}'.")


@app.api_route("/api/gps/ingest/{token}", methods=["GET", "POST"], dependencies=[Depends(_require_gps_token)])
async def gps_ingest(request: Request):
    """Position report from a tracker. Accepts the OsmAnd query/form format (?id=CRANE-1&lat=..&lon=..,
    older Traccar Client) and the JSON body sent by Traccar Client 9+ ({"device_id", "location": {"coords"}})."""
    if "json" in request.headers.get("content-type", ""):
        fix = _json_fix(await _json_body(request))
    else:
        params = dict(request.query_params)
        if request.method == "POST" and "lat" not in params:
            params.update({k: str(v) for k, v in (await request.form()).items()})
        speed_kn = _num(params.get("speed"))
        fix = {"device_id": params.get("id") or params.get("deviceid") or "",
               "lat": _num(params.get("lat")), "lon": _num(params.get("lon")),
               "accuracy_m": _num(params.get("accuracy")),
               "speed_mps": None if speed_kn is None else speed_kn * KNOTS_TO_MPS,
               "bearing_deg": _num(params.get("bearing"))}
    if fix["lat"] is None or fix["lon"] is None:
        raise HTTPException(status_code=400, detail="lat and lon are required.")
    try:
        crane_id = gps_tracker.ingest(fix["device_id"], fix["lat"], fix["lon"], accuracy_m=fix["accuracy_m"],
                                      speed_mps=fix["speed_mps"], bearing_deg=fix["bearing_deg"])
    except UnknownDevice as e:
        raise HTTPException(status_code=400, detail=str(e))
    except ValueError as e:  # lat/lon out of range
        raise HTTPException(status_code=400, detail=str(e).splitlines()[0])
    return {"ok": True, "crane_id": crane_id}


async def _json_body(request: Request) -> dict:
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="Body is not valid JSON.")
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Expected a JSON object.")
    return body


def _json_fix(body: dict) -> dict:
    """Traccar Client 9+ JSON: speed is m/s here (the query format uses knots); a batch sends a list."""
    loc = body.get("location") or {}
    if isinstance(loc, list):
        loc = loc[-1] if loc else {}
    coords = (loc.get("coords") or {}) if isinstance(loc, dict) else {}
    num = lambda v: _num(None if v is None else str(v))
    speed = num(coords.get("speed"))
    return {"device_id": str(body.get("device_id") or body.get("id") or ""),
            "lat": num(coords.get("latitude")), "lon": num(coords.get("longitude")),
            "accuracy_m": num(coords.get("accuracy")),
            "speed_mps": speed if speed is not None and speed >= 0 else None,  # -1 = unknown
            "bearing_deg": num(coords.get("heading"))}


class GpsStatusResponse(BaseModel):
    calibration: GpsCalibration
    cranes: List[CraneGps]


@app.get("/api/gps/status", response_model=GpsStatusResponse, dependencies=VIEWER)
def gps_status():
    return GpsStatusResponse(calibration=gps_tracker.calibration, cranes=gps_tracker.states())


class GpsToggleRequest(BaseModel):
    enabled: bool


@app.put("/api/gps/cranes/{crane_id}", dependencies=OPERATOR)
def gps_toggle(crane_id: str, req: GpsToggleRequest):
    """Switch a crane between simulated motion and live GPS position."""
    if crane_id not in gps_tracker.crane_ids:
        raise HTTPException(status_code=404, detail=f"Unknown crane '{crane_id}'.")
    gps_tracker.set_enabled(crane_id, req.enabled)
    return {"crane_id": crane_id, "enabled": req.enabled}


def _lan_ips() -> List[str]:
    """This machine's LAN addresses, for the device URL shown to the admin."""
    import socket
    ips = set()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))  # no packet is sent; picks the outgoing interface
            ips.add(s.getsockname()[0])
    except OSError:
        pass
    return sorted(ip for ip in ips if not ip.startswith("127."))


@app.get("/api/gps/config", dependencies=ADMIN)
def gps_config():
    """Device setup for admins: ingest path (with the secret token) and LAN addresses."""
    return {"ingest_path": f"/api/gps/ingest/{gps_tracker.device_token()}", "lan_ips": _lan_ips(),
            "crane_ids": list(gps_tracker.crane_ids), "calibration": gps_tracker.calibration}


class GpsCalibrationRequest(BaseModel):
    rotation_deg: Optional[float] = Field(default=None, ge=-360, le=360)
    scale: Optional[float] = Field(default=None, gt=0, le=1000)


@app.put("/api/gps/calibration", response_model=GpsCalibration, dependencies=ADMIN)
def gps_set_calibration(req: GpsCalibrationRequest):
    return gps_tracker.update_calibration(rotation_deg=req.rotation_deg, scale=req.scale)


class GpsAnchorRequest(BaseModel):
    crane_id: str
    yard_x: float = Field(default=50.0, ge=0, le=100)
    yard_y: float = Field(default=50.0, ge=0, le=100)


@app.post("/api/gps/calibrate", response_model=GpsCalibration, dependencies=ADMIN)
def gps_calibrate(req: GpsAnchorRequest):
    """The crane's current GPS spot becomes (yard_x, yard_y)."""
    if req.crane_id not in gps_tracker.crane_ids:
        raise HTTPException(status_code=404, detail=f"Unknown crane '{req.crane_id}'.")
    try:
        return gps_tracker.calibrate_here(req.crane_id, (req.yard_x, req.yard_y))
    except LookupError as e:
        raise HTTPException(status_code=409, detail=str(e))


@app.post("/api/gps/token", dependencies=ADMIN)
def gps_new_token():
    """Issue a new device token (old device URLs stop working)."""
    gps_tracker.regenerate_token()
    return {"ingest_path": f"/api/gps/ingest/{gps_tracker.token}"}


class RevalidatedStaticFiles(StaticFiles):
    """Browsers must revalidate (cheap 304 via ETag), so a code update is never hidden by a stale cached script."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


# Mount static files
app.mount("/static", RevalidatedStaticFiles(directory=str(static_dir)), name="static")


@app.get("/")
def index(request: Request):
    if auth.get_optional_user(request) is None:
        return RedirectResponse("/login", status_code=303)
    return FileResponse(static_dir / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/login")
def login_page(request: Request):
    if auth.get_optional_user(request) is not None:
        return RedirectResponse("/", status_code=303)
    return FileResponse(static_dir / "login.html", headers={"Cache-Control": "no-cache"})


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
