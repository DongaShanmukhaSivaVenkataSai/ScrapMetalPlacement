"""Problem 3: chemistry recipes, strict fill-first, bay draining, heat scheduling, DES heat cycle."""
import pytest

from problem2.core.bay_selector import plan_withdrawals
from problem2.core.engine import ScrapPlacementEngine
from problem2.core.furnace_specs import FURNACE_PROFILES, SCRAP_GRADES
from problem2.core.models import MetalCategory, ScrapBatch, StorageType
from problem2.core.recipe import compute_chemistry, optimize_recipe, yard_availability
from problem2.core.scheduler import INBOUND_SOURCE, build_day_schedule
from problem2.simulation.des_engine import DESEngine

UNLIMITED = None


def make_batch(batch_id, grade="HMS-1", tons=25.0, category=MetalCategory.FERROUS_CARBON,
               storage=StorageType.OPEN_YARD, volume=None):
    return ScrapBatch(
        batch_id=batch_id, metal_category=category, grade=grade, weight_tons=tons,
        volume_m3=volume or tons * 0.7, storage_required=storage,
    )


def stocked_engine(**grade_tons):
    """Empty yard stocked with whole batches placed by the engine itself."""
    engine = ScrapPlacementEngine(state_file=None)
    n = 0
    for grade, tons in grade_tons.items():
        grade = grade.replace("_", "-") if grade.startswith(("HMS", "SS")) else grade
        cat, storage = SCRAP_GRADES[grade].category, SCRAP_GRADES[grade].storage
        remaining = tons
        while remaining > 0:
            n += 1
            b = make_batch(f"STK-{n}", grade, min(25.0, remaining), cat, storage, volume=min(25.0, remaining) * 0.5)
            rec = engine.recommend(b).recommendations[0]
            ok, msg = engine.commit_placement(b, rec.bay_id)
            assert ok, msg
            remaining -= b.weight_tons
    return engine


# ------------------------------------------------------------------------------
# Recipes & chemistry
# ------------------------------------------------------------------------------

def test_chemistry_is_yield_weighted_with_recovery():
    chem, liquid = compute_chemistry({"HMS-1": 50.0, "SPONGE_IRON": 50.0})
    g1, g2 = SCRAP_GRADES["HMS-1"], SCRAP_GRADES["SPONGE_IRON"]
    assert liquid == pytest.approx(50 * g1.metallic_yield + 50 * g2.metallic_yield)
    expected_cu = (50 * g1.metallic_yield * g1.chemistry["Cu"]
                   + 50 * g2.metallic_yield * g2.chemistry["Cu"]) / liquid  # Cu recovery = 1.0
    assert chem["Cu"] == pytest.approx(expected_cu)
    assert chem["S+P"] == pytest.approx(chem["S"] + chem["P"])
    # Sponge iron dilutes copper (tramp element) but adds phosphorus.
    hms_only, _ = compute_chemistry({"HMS-1": 100.0})
    assert chem["Cu"] < hms_only["Cu"] and chem["P"] > hms_only["P"]


@pytest.mark.parametrize("furnace_id", ["F1", "F2", "F3", "F4"])
def test_ideal_recipe_meets_every_spec_limit(furnace_id):
    profile = FURNACE_PROFILES[furnace_id]
    recipe = optimize_recipe(profile, UNLIMITED)
    assert recipe.feasible
    assert recipe.liquid_tons == pytest.approx(profile.tap_tons, abs=0.05)
    assert sum(c.tons for c in recipe.components) == pytest.approx(recipe.charge_tons, abs=0.05)
    assert recipe.charge_tons > profile.tap_tons  # yield losses
    assert all(check.ok for check in recipe.spec_checks)
    assert {"S", "P", "S+P"} <= {check.element for check in recipe.spec_checks}
    for c in recipe.components:
        assert c.grade in profile.allowed_grades
        assert c.fraction <= profile.allowed_grades[c.grade] + 1e-9


def test_copper_contaminated_blend_is_diluted_to_meet_rebar_limit():
    """HMS-2 alone breaks F2's Cu <= 0.30% limit, so the optimizer must dilute it."""
    chem_hms2_only, _ = compute_chemistry({"HMS-2": 80.0})
    assert chem_hms2_only["Cu"] > 0.30
    recipe = optimize_recipe(FURNACE_PROFILES["F2"], {"HMS-1": 200.0, "HMS-2": 200.0})
    assert recipe.feasible
    assert recipe.chemistry["Cu"] <= 0.30
    assert {c.grade for c in recipe.components} == {"HMS-1", "HMS-2"}


def test_ideal_charge_uses_sponge_iron_up_to_its_limit():
    """Sponge iron is the cheapest iron unit, so the optimizer takes the maximum share allowed."""
    for profile in FURNACE_PROFILES.values():
        recipe = optimize_recipe(profile, UNLIMITED)
        dri = next(c for c in recipe.components if c.grade == "SPONGE_IRON")
        assert dri.fraction == pytest.approx(profile.allowed_grades["SPONGE_IRON"], abs=1e-3)


def test_phosphorus_limits_cast_iron_share():
    """Cast iron is cheap carbon but high in P; IS 1786 P/S+P limits cap how much can be charged."""
    recipe = optimize_recipe(FURNACE_PROFILES["F3"], {"CAST_IRON": 500.0, "SPONGE_IRON": 500.0, "PUNCHING": 500.0})
    assert recipe.feasible
    p = next(c for c in recipe.spec_checks if c.element == "P")
    assert p.ok and p.value <= 0.040
    ci = next((c.fraction for c in recipe.components if c.grade == "CAST_IRON"), 0.0)
    assert ci <= FURNACE_PROFILES["F3"].allowed_grades["CAST_IRON"] + 1e-6


def test_recipe_respects_stock_and_reports_shortfall():
    recipe = optimize_recipe(FURNACE_PROFILES["F1"], {"HMS-1": 10.0})
    assert not recipe.feasible
    hms = next(c for c in recipe.components if c.grade == "HMS-1")
    assert hms.tons == pytest.approx(10.0)  # all yard stock used before sourcing outside
    assert sum(recipe.shortfall.values()) == pytest.approx(recipe.charge_tons - 10.0, abs=0.05)
    assert all(check.ok for check in recipe.spec_checks)  # the reported blend is still in spec


def test_non_ferrous_is_never_in_a_recipe():
    for profile in FURNACE_PROFILES.values():
        recipe = optimize_recipe(profile, {"CU_BERRY": 500.0, "AL_EXTRUSION": 500.0, "HMS-1": 500.0,
                                           "CAST_IRON": 500.0, "SS-304": 500.0})
        assert not {"CU_BERRY", "AL_EXTRUSION", "SS-304"} & {c.grade for c in recipe.components}
    # Even if a furnace profile listed them, quarantine grades are filtered out.
    rogue = FURNACE_PROFILES["F1"].model_copy(update={"allowed_grades": {"HMS-1": 1.0, "CU_BERRY": 1.0, "SS-304": 1.0}})
    recipe = optimize_recipe(rogue, UNLIMITED)
    assert {c.grade for c in recipe.components} == {"HMS-1"}


# ------------------------------------------------------------------------------
# Strict fill-first & draining (CLAUDE.md items A and B)
# ------------------------------------------------------------------------------

def test_fill_first_locks_active_bay_until_full():
    engine = ScrapPlacementEngine(state_file=None)
    first = make_batch("FF-1", tons=30.0, volume=20.0)
    bay_id = engine.recommend(first).recommendations[0].bay_id
    engine.commit_placement(first, bay_id)

    # Every following HMS-1 truck goes to the same bay while it has room.
    for i in range(2, 4):
        rec = engine.recommend(make_batch(f"FF-{i}", tons=30.0, volume=20.0)).recommendations[0]
        assert rec.bay_id == bay_id
        assert rec.fill_first_lock is True
        assert "Fill-first lock" in rec.tier_reason
        engine.commit_placement(make_batch(f"FF-{i}", tons=30.0, volume=20.0), bay_id)

    # Bay is now full (3 slots): the next truck must open a different bay.
    rec = engine.recommend(make_batch("FF-4", tons=30.0, volume=20.0)).recommendations[0]
    assert rec.bay_id != bay_id
    assert rec.fill_first_lock is False


def test_fill_first_lock_can_be_disabled():
    engine = ScrapPlacementEngine(state_file=None, strict_fill_first=False)
    engine.commit_placement(make_batch("X-1"), "BAY-A3")
    rec = engine.recommend(make_batch("X-2")).recommendations
    assert all(not r.fill_first_lock for r in rec)


def test_withdraw_partial_lifts_and_draining_flag():
    engine = ScrapPlacementEngine(state_file=None)
    engine.commit_placement(make_batch("W-1", tons=28.0, volume=20.0), "BAY-A1")
    bay = engine.get_bay("BAY-A1")

    taken, before = engine.withdraw("BAY-A1", 0, 15.0)
    assert taken == 15.0 and before.weight_tons == 28.0
    assert bay.slots[0].batch.weight_tons == pytest.approx(13.0)
    assert bay.slots[0].batch.volume_m3 == pytest.approx(20.0 * 13 / 28, abs=1e-3)
    assert bay.is_draining

    taken, _ = engine.withdraw("BAY-A1", 0, 15.0)
    assert taken == pytest.approx(13.0)
    assert bay.is_empty and not bay.is_draining


def test_draining_bay_does_not_receive_new_scrap():
    engine = ScrapPlacementEngine(state_file=None)
    engine.commit_placement(make_batch("D-1", tons=30.0, volume=20.0), "BAY-A1")
    engine.withdraw("BAY-A1", 0, 10.0)  # furnace starts consuming it

    recs = engine.recommend(make_batch("D-2")).recommendations
    assert recs[0].bay_id != "BAY-A1"
    assert recs[-1].bay_id == "BAY-A1"  # still valid, but last resort
    assert "drained" in recs[-1].tier_reason


def test_plan_withdrawals_drains_fullest_bay_first_in_crane_lifts():
    engine = ScrapPlacementEngine(state_file=None)
    engine.commit_placement(make_batch("P-1", tons=10.0, volume=8.0), "BAY-A3")
    for i in range(3):
        engine.commit_placement(make_batch(f"P-A1-{i}", tons=25.0, volume=15.0), "BAY-A1")
    furnace = next(f for f in engine.yard_state.furnaces if f.furnace_id == "F2")

    lifts, missing = plan_withdrawals(engine.yard_state, "HMS-1", 80.0, furnace, lift_capacity_tons=15.0)
    assert missing == 0.0
    assert sum(l.tons for l in lifts) == pytest.approx(80.0)
    assert all(l.tons <= 15.0 for l in lifts)
    # Fullest bay (A1, 75t) is emptied completely before touching A3.
    a1_lifts = [i for i, l in enumerate(lifts) if l.bay_id == "BAY-A1"]
    a3_lifts = [i for i, l in enumerate(lifts) if l.bay_id == "BAY-A3"]
    assert sum(lifts[i].tons for i in a1_lifts) == pytest.approx(75.0)
    assert max(a1_lifts) < min(a3_lifts)
    # Front slot first within the bay.
    assert [l.slot_index for l in lifts if l.bay_id == "BAY-A1"] == sorted(
        l.slot_index for l in lifts if l.bay_id == "BAY-A1")


def test_plan_withdrawals_reports_missing_tons():
    engine = ScrapPlacementEngine(state_file=None)
    engine.commit_placement(make_batch("M-1", tons=20.0), "BAY-A1")
    furnace = engine.yard_state.furnaces[1]
    lifts, missing = plan_withdrawals(engine.yard_state, "HMS-1", 50.0, furnace, 15.0)
    assert sum(l.tons for l in lifts) == pytest.approx(20.0)
    assert missing == pytest.approx(30.0)


# ------------------------------------------------------------------------------
# Day scheduler
# ------------------------------------------------------------------------------

def test_day_schedule_meets_heats_per_day_and_respects_furnace_cycle():
    engine = ScrapPlacementEngine(state_file=None)
    schedule = build_day_schedule(engine.yard_state, horizon_hours=24)

    for summary in schedule.furnaces:
        assert 5 <= summary.target_heats <= 8
        assert summary.planned_heats == summary.target_heats

    for fid in FURNACE_PROFILES:
        heats = sorted((h for h in schedule.heats if h.furnace_id == fid), key=lambda h: h.charge_start_min)
        for prev, nxt in zip(heats, heats[1:]):
            assert nxt.charge_start_min >= prev.tap_end_min  # one heat at a time per furnace
        for h in heats:
            names = [p.name for p in h.phases]
            assert names == ["CHARGING", "MELTING", "REFINING", "TAPPING"]
            assert all(a.end_min == pytest.approx(b.start_min) for a, b in zip(h.phases, h.phases[1:]))


def test_day_schedule_never_double_books_a_crane():
    engine = stocked_engine(HMS_1=150, SPONGE_IRON=150, PUNCHING=75)
    schedule = build_day_schedule(engine.yard_state, horizon_hours=12)
    by_crane = {}
    for h in schedule.heats:
        for lift in h.lifts:
            by_crane.setdefault(lift.crane_id, []).append((lift.start_min, lift.end_min))
    assert set(by_crane) <= {"CRANE-1", "CRANE-2"}
    for intervals in by_crane.values():
        intervals.sort()
        for (s1, e1), (s2, e2) in zip(intervals, intervals[1:]):
            assert s2 >= e1 - 1e-6


def test_day_schedule_consumes_stock_and_reports_shortfalls():
    engine = stocked_engine(HMS_1=60)
    before = yard_availability(engine.yard_state)
    schedule = build_day_schedule(engine.yard_state, horizon_hours=24)

    # The plan doesn't touch the real yard.
    assert yard_availability(engine.yard_state) == before

    heats = sorted(schedule.heats, key=lambda h: h.charge_start_min)
    assert heats[0].status == "READY"  # HMS-1 alone meets both rebar specs; 60 t covers ~2 heats
    assert heats[-1].status == "SHORTFALL"
    first_short = next(h for h in heats if h.status == "SHORTFALL")
    assert schedule.shortfalls[0].needed_by == first_short.charge_start_time
    # Every yard tonne is used; everything else is sourced from outside.
    charged = sum(h.recipe.charge_tons for h in heats)
    assert sum(s.tons for s in schedule.shortfalls) == pytest.approx(charged - 60.0, abs=1.0)
    # Shortfall tonnage is craned from the inbound gate.
    assert any(l.source_bay_id == INBOUND_SOURCE for l in first_short.lifts)


def test_day_schedule_skips_furnace_in_maintenance():
    engine = ScrapPlacementEngine(state_file=None)
    engine.yard_state.furnaces[3].active_status = "MAINTENANCE"
    schedule = build_day_schedule(engine.yard_state)
    assert "F4" not in {h.furnace_id for h in schedule.heats}
    assert any("F4" in w for w in schedule.warnings)


def test_heats_per_day_override():
    engine = ScrapPlacementEngine(state_file=None)
    schedule = build_day_schedule(engine.yard_state, heats_per_day={"F2": 5})
    assert len([h for h in schedule.heats if h.furnace_id == "F2"]) == 5


# ------------------------------------------------------------------------------
# DES heat cycle
# ------------------------------------------------------------------------------

def test_des_runs_heat_cycle_and_taps_in_spec():
    engine = stocked_engine(HMS_1=150, SPONGE_IRON=150, PUNCHING=75)
    des = DESEngine(placement_engine=engine)
    schedule = build_day_schedule(engine.yard_state, horizon_hours=3)
    assert des.schedule_heats(schedule) > 0
    before = sum(yard_availability(engine.yard_state).values())

    entries = des.run()
    types = [e.event_type for e in entries]
    for t in ("HEAT_START", "CRANE_DISPATCH_FURNACE", "FURNACE_LOADED",
              "HEAT_MELT_START", "HEAT_REFINE_START", "HEAT_TAPPED"):
        assert t in types

    tapped = [h for h in des.heats.values() if h["status"].startswith("TAPPED")]
    assert tapped
    for h in tapped:
        assert h["spec_ok"] is True
        charged = sum(h["charged"].values())
        assert charged == pytest.approx(h["recipe"]["charge_tons"], abs=0.05)
        assert h["liquid_tons"] == pytest.approx(FURNACE_PROFILES[h["furnace_id"]].tap_tons, abs=0.1)
        assert h["lifts_done"] == h["lifts_total"] >= 2  # multi-lift charge

    consumed = before - sum(yard_availability(engine.yard_state).values())
    assert consumed == pytest.approx(sum(sum(h["charged"].values()) for h in des.heats.values()))


def test_des_heat_waits_then_cancels_without_scrap():
    engine = ScrapPlacementEngine(state_file=None)  # empty yard
    des = DESEngine(placement_engine=engine)
    schedule = build_day_schedule(engine.yard_state, horizon_hours=1)
    des.schedule_heats(schedule)
    entries = des.run()
    assert any("delayed" in e.description for e in entries)
    assert all(h["status"] == "CANCELLED" for h in des.heats.values())
    status = des.get_status()
    assert all(s["status"] == "IDLE" for s in status["furnace_states"].values())
