"""Placement evaluation harness: seeded scenarios, policy replay, report (never touches production state)."""
import hashlib

import pytest

from problem2.core.engine import DEFAULT_STATE_FILE
from problem2.evaluation.placement_eval import (
    POLICIES,
    paired_diff,
    replay,
    run_evaluation,
    to_markdown,
    weight_variants,
)
from problem2.evaluation.scenario import DEFAULT_SUPPLY_MIX, generate_scenario


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


def test_scenario_is_reproducible_per_seed():
    a, b, c = generate_scenario(seed=1, days=1), generate_scenario(seed=1, days=1), generate_scenario(seed=2, days=1)
    assert a.model_dump() == b.model_dump()
    assert a.model_dump() != c.model_dump()
    assert a.trucks == sorted(a.trucks, key=lambda t: (t.time_h, t.batch.batch_id))


def test_scenario_supply_matches_furnace_demand():
    sc = generate_scenario(seed=0, days=2, supply_ratio=1.0, opening_stock_days=0.0)
    chargeable = sum(t.batch.weight_tons for t in sc.trucks if t.batch.grade in DEFAULT_SUPPLY_MIX)
    assert chargeable == pytest.approx(2 * sc.daily_charge_tons, rel=0.2)
    assert {h.furnace_id for h in sc.heats} == {"F1", "F2", "F3", "F4"}
    assert len([h for h in sc.heats if h.furnace_id == "F1"]) == 12  # 6 heats/day x 2 days


@pytest.mark.parametrize("policy", list(POLICIES))
def test_every_policy_respects_hard_constraints(policy):
    m = replay(generate_scenario(seed=0, days=1), policy)
    assert m.hard_constraint_violations == 0
    assert m.trucks_placed + m.trucks_turned_away == m.trucks
    assert m.lifts > 0


def test_replay_never_touches_production_yard_state():
    before = _digest(DEFAULT_STATE_FILE)
    replay(generate_scenario(seed=0, days=1), "engine")
    assert _digest(DEFAULT_STATE_FILE) == before


def test_deeper_bays_turn_away_fewer_trucks():
    scenarios = [generate_scenario(seed=s, days=2) for s in range(4)]
    deep = sum(replay(sc, "engine", slots_per_bay=6).trucks_turned_away for sc in scenarios)
    assert deep <= sum(replay(sc, "engine").trucks_turned_away for sc in scenarios)


def test_weight_variants_sum_to_one():
    for name, w in weight_variants().items():
        assert sum(w.values()) == pytest.approx(1.0), name


def test_paired_diff():
    d, half = paired_diff([3.0, 5.0, 4.0], [1.0, 2.0, 3.0])
    assert d == pytest.approx(2.0)
    assert half > 0


def test_report_has_all_sections():
    report = run_evaluation(days=1, seeds=[0, 1], policies=["engine", "random"], what_if_slots=[4],
                            fifo_thresholds=[24.0])
    md = to_markdown(report)
    for heading in ("## Policies", "## Why trucks are turned away", "## Paired differences",
                    "## Before / after", "## FIFO placement threshold", "## What-if: deeper bays",
                    "## Weight sensitivity"):
        assert heading in md
    assert {s.name for s in report.policies} == {"engine", "random"}


def test_layout_variants_rebuild_original_and_single_changes():
    from problem2.core.engine import ScrapPlacementEngine
    from problem2.evaluation.layouts import apply_layout

    original = apply_layout(ScrapPlacementEngine(state_file=None).yard_state, [])
    ids = {b.bay_id for b in original.bays}
    assert "BAY-C3" not in ids and len(ids) == 10
    assert not any(b.bulk_pile for b in original.bays)
    only_bulk = apply_layout(ScrapPlacementEngine(state_file=None).yard_state, ["bulk_dri"])
    assert {b.bay_id for b in only_bulk.bays if b.bulk_pile} == {"BAY-B1", "BAY-B2"}
    rejected = apply_layout(ScrapPlacementEngine(state_file=None).yard_state, ["dedicated_d_zone"])
    assert next(b for b in rejected.bays if b.bay_id == "BAY-D2").allowed_grades == ["TURNINGS_OILY"]
    with pytest.raises(ValueError):
        apply_layout(ScrapPlacementEngine(state_file=None).yard_state, ["nope"])
