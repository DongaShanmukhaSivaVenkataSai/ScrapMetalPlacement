"""Scheduling evaluation: planner options, safety margin, day allocation, Monte Carlo, report."""
import random

import pytest

from problem2.core.engine import ScrapPlacementEngine
from problem2.core.furnace_specs import FURNACE_PROFILES
from problem2.core.recipe import optimize_day, optimize_recipe
from problem2.core.scheduler import build_day_schedule
from problem2.evaluation.schedule_eval import CONFIGS, evaluate_plan, offspec_probability, run_evaluation, to_markdown

STOCK = {"SPONGE_IRON": 250.0, "HMS-1": 120.0, "HMS-2": 90.0, "PUNCHING": 40.0, "MELTING": 40.0,
         "CAST_IRON": 20.0, "PIG_IRON": 15.0, "END_CUT": 15.0}


def test_safety_margin_moves_recipe_inside_limits():
    plain = optimize_recipe(FURNACE_PROFILES["F3"], None)
    safe = optimize_recipe(FURNACE_PROFILES["F3"], None, safety_margin=0.05)
    p_plain = next(c.value for c in plain.spec_checks if c.element == "P")
    p_safe = next(c.value for c in safe.spec_checks if c.element == "P")
    assert p_safe <= 0.040 * 0.95 + 1e-4 < p_plain + 1e-9
    assert safe.cost_per_liquid_ton > plain.cost_per_liquid_ton


def test_day_allocation_never_costs_more_than_greedy_heats():
    """Greedy heat-by-heat totals are a feasible day allocation, so the day LP is at least as good."""
    heats = [(p, p.heats_per_day) for p in FURNACE_PROFILES.values()]
    alloc = optimize_day(heats, STOCK)
    assert alloc is not None
    used = {}
    for a in alloc:
        for g, t in a.yard_tons.items():
            used[g] = used.get(g, 0.0) + t
    assert all(used[g] <= STOCK[g] + 1e-6 for g in used)

    stock = dict(STOCK)
    greedy_cost = greedy_outside = 0.0
    for p, n in heats:
        for _ in range(n):
            r = optimize_recipe(p, stock)
            greedy_cost += r.cost_total
            greedy_outside += sum(r.shortfall.values())
            for c in r.components:
                stock[c.grade] = max(0.0, stock.get(c.grade, 0.0) - (c.tons - r.shortfall.get(c.grade, 0.0)))
    day_outside = sum(sum(a.outside_tons.values()) for a in alloc)
    assert day_outside <= greedy_outside + 1.0
    if abs(day_outside - greedy_outside) < 1.0:
        assert sum(a.cost_total for a in alloc) <= greedy_cost * 1.001


def test_day_optimal_schedule_and_api_options(viewer_client):
    engine = ScrapPlacementEngine(state_file=None)
    plan = build_day_schedule(engine.yard_state, recipe_mode="day_optimal", safety_margin=0.0)
    assert plan.recipe_mode == "day_optimal" and len(plan.heats) == 22
    with pytest.raises(ValueError):
        build_day_schedule(engine.yard_state, recipe_mode="nope")
    res = viewer_client.post("/api/schedule", json={"recipe_mode": "day_optimal", "safety_margin": 0.05})
    assert res.status_code == 200 and res.json()["safety_margin"] == 0.05
    assert viewer_client.post("/api/schedule", json={"recipe_mode": "bogus"}).status_code == 422


def test_offspec_probability_falls_with_margin():
    rng = random.Random(1)
    p = FURNACE_PROFILES["F1"]
    on_limit = offspec_probability(optimize_recipe(p, None), p, rng, samples=200)
    inside = offspec_probability(optimize_recipe(p, None, safety_margin=0.15), p, rng, samples=200)
    assert 0.3 < on_limit < 0.8  # solved on the P limit: roughly a coin flip
    assert inside < on_limit


def test_evaluate_plan_metrics_and_simulation():
    m = evaluate_plan(CONFIGS[0], "normal", seed=0)
    assert m.heats == 22
    assert m.sim_tapped + m.sim_cancelled <= m.heats
    assert 0 <= m.offspec_prob_avg_pct <= 100
    assert "P" in m.binding  # phosphorus is the binding limit for this plant


def test_report_renders():
    report = run_evaluation(seeds=[0], configs=["greedy", "margin_5"], stocks=["lean"], simulate=False)
    md = to_markdown(report)
    assert "## Stock: `lean`" in md and "Paired difference vs `greedy`" in md


def test_simulation_start_uses_planner_settings(operator_client):
    from problem2.web import app as web_app
    res = operator_client.post("/api/simulation/start", json={
        "use_heat_schedule": True, "schedule_hours": 4, "recipe_mode": "day_optimal", "safety_margin": 0.1})
    assert res.status_code == 200, res.text
    assert web_app.des_engine.recipe_safety_margin == 0.1
    bad = operator_client.post("/api/simulation/start", json={"use_heat_schedule": True, "safety_margin": 0.5})
    assert bad.status_code == 422


def test_furnace_specs_reports_planning_margin(viewer_client):
    from problem2.core.furnace_specs import PLAN_SAFETY_MARGIN
    assert viewer_client.get("/api/furnace-specs").json()["plan_safety_margin"] == PLAN_SAFETY_MARGIN
