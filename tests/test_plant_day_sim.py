"""Realistic simulation: plant-day scenario, sandboxed runs, gate waiting, stock ageing, short heats."""
import pytest

from problem2.core.engine import ScrapPlacementEngine
from problem2.core.models import MetalCategory, ScrapBatch, StorageType
from problem2.core.scheduler import build_day_schedule
from problem2.evaluation.scenario import DEFAULT_SUPPLY_MIX, planned_supply_mix
from problem2.simulation.config import GATE_MAX_WAIT_S
from problem2.simulation.des_engine import DESEngine
from problem2.simulation.plant_day import build_plant_day


def test_planned_supply_mix_follows_the_recipes():
    mix = planned_supply_mix()
    assert sum(mix.values()) == pytest.approx(1.0)
    # The P-limited recipes need far more low-phosphorus Punching than the open market brings.
    assert mix["PUNCHING"] > 2 * DEFAULT_SUPPLY_MIX["PUNCHING"]


def test_plant_day_is_reproducible_across_processes():
    """Same seed -> same trucks, even in a new Python process (string hashing differs per process)."""
    import json, os, subprocess, sys
    code = ("import json; from problem2.simulation.plant_day import build_plant_day; "
            "o, a = build_plant_day(seed=7); print(json.dumps([len(o), [(round(t), b['grade'], b['weight_tons']) for t, b in a]]))")
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    outs = {subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=root,
                           env={**os.environ, "PYTHONHASHSEED": str(h)}).stdout for h in (1, 2, 3)}
    assert len(outs) == 1 and json.loads(outs.pop())[0] > 0


def test_build_plant_day_has_opening_stock_and_timed_trucks_with_photos():
    opening, arrivals = build_plant_day(seed=2, hours=24, opening_stock_days=0.5)
    assert opening and arrivals
    assert all(0 <= t < 24 * 3600 for t, _ in arrivals)
    assert [t for t, _ in arrivals] == sorted(t for t, _ in arrivals)
    assert all("sample_image" in b for _, b in arrivals)
    with pytest.raises(ValueError):
        build_plant_day(supply="bogus")


def test_plant_day_simulation_taps_most_heats_on_a_copy_of_the_yard(operator_client):
    from problem2.web import app as web_app
    before = web_app.engine.yard_state.model_dump_json()
    res = operator_client.post("/api/simulation/start", json={
        "scenario": "plant_day", "seed": 1, "start_yard": "empty", "opening_stock_days": 1.0,
        "use_heat_schedule": True, "schedule_hours": 24, "auto_run": True})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["sandbox"] is True and "copy of the yard" in body["message"]
    heats = list(web_app.des_engine.heats.values())
    tapped = [h for h in heats if str(h["status"]).startswith("TAPPED")]
    assert len(heats) == 22 and len(tapped) >= 19
    assert all(h["spec_ok"] for h in tapped)
    # The real yard never changed, and simulated audits didn't go to the plant's audit log.
    assert web_app.engine.yard_state.model_dump_json() == before
    assert web_app.des_engine.audit_store is not web_app.audit_store
    step = operator_client.post("/api/simulation/step").json()
    assert step["sandbox"] is True


def test_plant_day_requires_sandbox_and_live_mode_still_works(operator_client):
    from problem2.web import app as web_app
    bad = operator_client.post("/api/simulation/start", json={"scenario": "plant_day", "sandbox": False})
    assert bad.status_code == 400
    res = operator_client.post("/api/simulation/start", json={"sandbox": False, "auto_run": True})
    assert res.status_code == 200 and res.json()["sandbox"] is False
    placed = sum(len(b.batches) for b in web_app.engine.yard_state.bays)
    assert placed > 0  # old behaviour: the demo fleet is placed into the live yard


def _dri(batch_id, tons=30.0, age=0.0):
    return ScrapBatch(batch_id=batch_id, metal_category=MetalCategory.DRI, grade="SPONGE_IRON", weight_tons=tons,
                      volume_m3=tons * 0.6, storage_required=StorageType.COVERED_SHED, storage_duration_hours=age)


def test_truck_waits_at_gate_then_is_turned_away_when_the_yard_stays_full():
    engine = ScrapPlacementEngine(state_file=None)
    for bay in ("BAY-B1", "BAY-B2"):
        for i in range(5):
            assert engine.commit_placement(_dri(f"{bay}-{i}"), bay)[0]  # 150 t: piles full
    des = DESEngine(placement_engine=engine)
    des.schedule_truck_arrivals([_dri("LATE").model_dump(mode="json")], start_time=0.0)
    log = des.run()
    truck = next(iter(des.trucks.values()))
    assert truck["status"] == "TURNED_AWAY"
    waits = [e for e in log if "waits at the gate" in e.description]
    assert len(waits) == GATE_MAX_WAIT_S // 900  # retried every 15 min for 12 h


def test_truck_that_fits_no_bay_is_rejected_without_waiting():
    des = DESEngine(placement_engine=ScrapPlacementEngine(state_file=None))
    des.schedule_truck_arrivals([_dri("HUGE", tons=400.0).model_dump(mode="json")], start_time=0.0)
    log = des.run()
    assert next(iter(des.trucks.values()))["status"] == "REJECTED"
    assert not any("waits at the gate" in e.description for e in log)


def test_stock_ages_with_the_simulation_clock():
    engine = ScrapPlacementEngine(state_file=None)
    engine.commit_placement(_dri("OLD", age=10.0), "BAY-B1")
    des = DESEngine(placement_engine=engine)
    des.schedule_truck_arrivals([_dri("NEW").model_dump(mode="json")], start_time=3 * 3600.0)
    des.run()
    ages = {b.batch_id: b.storage_duration_hours for bay in engine.yard_state.bays for b in bay.batches}
    assert ages["OLD"] >= 13.0  # 10 h old at the start + ~3 h simulated


def test_heat_melts_short_after_waiting_rather_than_cancelling():
    engine = ScrapPlacementEngine(state_file=None)
    engine.commit_placement(ScrapBatch(batch_id="H", metal_category=MetalCategory.FERROUS_CARBON, grade="HMS-1",
                                       weight_tons=21.0, volume_m3=18.0), "BAY-A1")
    plan = build_day_schedule(engine.yard_state, horizon_hours=4, heats_per_day={"F1": 1, "F2": 1, "F3": 1, "F4": 1})
    des = DESEngine(placement_engine=engine)
    des.schedule_heats(plan)
    des.run()
    short = [h for h in des.heats.values() if h.get("short_heat_fraction")]
    assert short and str(short[0]["status"]).startswith("TAPPED")
    assert short[0]["liquid_tons"] < 25.0 and short[0]["spec_ok"]
