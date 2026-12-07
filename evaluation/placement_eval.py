"""
Placement algorithm evaluation (Problem 2).

Replays the same seeded scenarios (trucks in, furnace heats out) through
different placement policies and measures what each policy does to the yard:

- Safety:       hard-constraint violations (must be 0 for every policy).
- Throughput:   trucks turned away / gate waiting time when no bay can take a load.
- Organisation: bays per grade (fragmentation), share of mixed-grade bays, fill of occupied bays.
- Retrieval:    rehandles (batches in front of the one a crane needs), FIFO violations
                (an older pile of the same grade left while a newer one is charged),
                age of material when charged.
- Crane work:   gate -> bay and bay -> furnace metres per tonne.

Every policy only chooses among bays that pass the Stage 1 hard constraints;
baselines differ only in how they rank them. Furnace pulls use the plant's own
withdrawal logic (bay_selector.plan_withdrawals) and recipes (recipe.py), so
differences come from placement alone. Runs on throwaway engines
(state_file=None): production yard_state.json is never read or written.

    python3 -m problem2.evaluation.placement_eval --days 3 --seeds 5
"""

import argparse
import json
import math
import random
import statistics
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from pydantic import BaseModel

from problem2.core import scorer
from problem2.core.bay_selector import DEFAULT_PULL_ORDER, calculate_distance, get_bay_fill_ratio, plan_withdrawals
from problem2.core.engine import ScrapPlacementEngine
from problem2.core.furnace_specs import FURNACE_PROFILES
from problem2.core.models import PlacementRecommendation, ScrapBatch, Slot
from problem2.core.recipe import optimize_recipe, yard_availability
from problem2.core.scorer import DEFAULT_WEIGHTS
from problem2.evaluation.layouts import LAYOUT_CHANGES, apply_layout
from problem2.evaluation.scenario import Scenario, generate_scenario
from problem2.simulation.config import CRANE_LIFT_CAPACITY_TONS

DEFAULT_REPORT_DIR = Path(__file__).resolve().parent / "reports"
STALE_AGE_H = 72.0

Ranker = Callable[[ScrapPlacementEngine, ScrapBatch, List[PlacementRecommendation], random.Random], List[str]]


# ------------------------------------------------------------------------------
# Policies
# ------------------------------------------------------------------------------

def _engine_order(engine, batch, recs, rng) -> List[str]:
    return [r.bay_id for r in recs]


def _nearest_gate(engine, batch, recs, rng) -> List[str]:
    gate = engine.yard_state.inbound_gate
    return [r.bay_id for r in sorted(recs, key=lambda r: calculate_distance(gate, engine.get_bay(r.bay_id).coordinates))]


def _first_fit(engine, batch, recs, rng) -> List[str]:
    order = [b.bay_id for b in engine.yard_state.bays]
    return sorted((r.bay_id for r in recs), key=order.index)


def _best_fit(engine, batch, recs, rng) -> List[str]:
    """Classic bin packing: the valid bay left fullest after this load."""
    def left(r):
        bay = engine.get_bay(r.bay_id)
        return (min(1 - (bay.current_weight_tons + batch.weight_tons) / bay.max_weight_tons,
                    1 - (bay.current_volume_m3 + batch.volume_m3) / bay.max_volume_m3), r.bay_id)
    return [r.bay_id for r in sorted(recs, key=left)]


def _nearest_demand_furnace(engine, batch, recs, rng) -> List[str]:
    """Closest valid bay to the furnace(s) with the highest demand for this grade."""
    ys = engine.yard_state
    weights = {f.furnace_id: ys.demand_profile.get_demand_weight(batch.grade, batch.metal_category.value, f.furnace_id)
               for f in ys.furnaces}
    top = max(weights.values())
    targets = [f.coordinates for f in ys.furnaces if weights[f.furnace_id] == top]
    return [r.bay_id for r in sorted(
        recs, key=lambda r: min(calculate_distance(engine.get_bay(r.bay_id).coordinates, t) for t in targets))]


def _random(engine, batch, recs, rng) -> List[str]:
    ids = [r.bay_id for r in recs]
    rng.shuffle(ids)
    return ids


class Policy(BaseModel):
    name: str
    description: str
    strict_fill_first: bool = False
    weights: Optional[Dict[str, float]] = None


RANKERS: Dict[str, Ranker] = {}
POLICIES: Dict[str, Policy] = {}


def _register(policy: Policy, ranker: Ranker) -> None:
    POLICIES[policy.name] = policy
    RANKERS[policy.name] = ranker


_register(Policy(name="engine", strict_fill_first=True,
                 description="Current engine: fill-first tiers + 5-factor score"), _engine_order)
_register(Policy(name="engine_no_fill_first",
                 description="5-factor score only (strict fill-first off)"), _engine_order)
_register(Policy(name="nearest_gate", description="Closest valid bay to the inbound gate"), _nearest_gate)
_register(Policy(name="first_fit", description="First valid bay in layout order"), _first_fit)
_register(Policy(name="best_fit", description="Valid bay left fullest after the load"), _best_fit)
_register(Policy(name="nearest_demand", description="Closest valid bay to the highest-demand furnace"),
          _nearest_demand_furnace)
_register(Policy(name="random", description="Random valid bay"), _random)


# ------------------------------------------------------------------------------
# Replay
# ------------------------------------------------------------------------------

class RunMetrics(BaseModel):
    policy: str
    seed: int
    trucks: int
    trucks_placed: int
    trucks_turned_away: int
    tons_turned_away: float
    gate_wait_avg_h: float
    gate_wait_max_h: float
    hard_constraint_violations: int
    heats: int
    heats_short: int
    lifts: int
    bays_per_grade: float
    mixed_bay_share_pct: float
    fill_occupied_pct: float
    rehandles_per_100_lifts: float
    fifo_violation_pct: float
    age_at_charge_avg_h: float
    stale_tons_end: float
    gate_m_per_t: float
    furnace_m_per_t: float
    decision_ms: float
    turned_away_by_grade: Dict[str, int] = {}
    blocked_by: Dict[str, int] = {}


class _TimeAverage:
    """Time-weighted average of yard snapshots (values hold until the next event)."""

    def __init__(self):
        self.t = 0.0
        self.last: Optional[Dict[str, float]] = None
        self.sums: Dict[str, float] = {}
        self.span = 0.0

    def record(self, t: float, values: Dict[str, Optional[float]]) -> None:
        if self.last is not None and t > self.t:
            dt = t - self.t
            for k, v in self.last.items():
                if v is not None:
                    self.sums[k] = self.sums.get(k, 0.0) + v * dt
                    self.sums[k + "#t"] = self.sums.get(k + "#t", 0.0) + dt
        self.t, self.last = t, values

    def mean(self, key: str) -> float:
        dt = self.sums.get(key + "#t", 0.0)
        return self.sums.get(key, 0.0) / dt if dt else 0.0


def _snapshot(engine: ScrapPlacementEngine) -> Dict[str, Optional[float]]:
    occupied = [b for b in engine.yard_state.bays if not b.is_empty]
    grade_bays: Dict[str, int] = {}
    for b in occupied:
        for g in b.grades:
            grade_bays[g] = grade_bays.get(g, 0) + 1
    return {
        "bays_per_grade": statistics.mean(grade_bays.values()) if grade_bays else None,
        "mixed": 100.0 * sum(1 for b in occupied if len(b.grades) > 1) / len(occupied) if occupied else None,
        "fill": 100.0 * statistics.mean(get_bay_fill_ratio(b) for b in occupied) if occupied else None,
    }


def replay(
    scenario: Scenario,
    policy_name: str = "engine",
    weights: Optional[Dict[str, float]] = None,
    max_wait_h: float = 12.0,
    slots_per_bay: Optional[int] = None,
    layout_changes: Optional[List[str]] = None,
    pull_order: str = DEFAULT_PULL_ORDER,
    fifo_aged_hours: Optional[float] = None,
) -> RunMetrics:
    """layout_changes=None: current layout; [] = original layout (see evaluation/layouts.py)."""
    saved_fifo = scorer.FIFO_AGED_HOURS
    if fifo_aged_hours is not None:
        scorer.FIFO_AGED_HOURS = fifo_aged_hours
    try:
        return _replay(scenario, policy_name, weights, max_wait_h, slots_per_bay, layout_changes, pull_order)
    finally:
        scorer.FIFO_AGED_HOURS = saved_fifo


def _replay(scenario, policy_name, weights, max_wait_h, slots_per_bay, layout_changes, pull_order) -> RunMetrics:
    policy = POLICIES[policy_name]
    ranker = RANKERS[policy_name]
    rng = random.Random(scenario.seed * 7919 + 17)
    engine = ScrapPlacementEngine(state_file=None, strict_fill_first=policy.strict_fill_first)
    ys = apply_layout(engine.yard_state, layout_changes)
    if slots_per_bay:  # what-if: deeper slotted bays (bulk piles and weight/volume limits unchanged)
        for bay in ys.bays:
            if bay.bulk_pile:
                continue
            bay.max_slots = slots_per_bay
            bay.slots = [Slot(slot_index=i) for i in range(slots_per_bay)]
    furnaces = {f.furnace_id: f for f in ys.furnaces}
    weights = weights or policy.weights

    arrival: Dict[str, float] = {}
    queue: List[Tuple[float, ScrapBatch]] = []
    tav = _TimeAverage()
    m = dict(placed=0, turned_away=0, tons_away=0.0, waits=[], violations=0, heats_short=0, lifts=0,
             rehandles=0, fifo_lifts=0, age_t=0.0, charged_t=0.0, gate_tm=0.0, placed_t=0.0, furnace_tm=0.0,
             decision_s=0.0, decisions=0, away_by_grade={}, blocked_by={})

    def update_ages(now: float) -> None:
        for bay in ys.bays:
            for b in bay.batches:
                b.storage_duration_hours = max(0.0, now - arrival[b.batch_id])

    def try_place(batch: ScrapBatch, arrived: float, now: float) -> bool:
        update_ages(now)
        t0 = time.perf_counter()
        recs = engine.recommend(batch, custom_weights=weights).recommendations
        order = ranker(engine, batch, recs, rng) if recs else []
        m["decision_s"] += time.perf_counter() - t0
        m["decisions"] += 1
        if not order:
            # Why no bay could take it: count each bay's first failing hard constraint
            # among bays this load could otherwise use (right zone).
            res = engine.recommend(batch)
            for rj in res.rejected_bays:
                reason = rj["reasons"].split(":")[0]
                if reason != "Zone segregation":
                    m["blocked_by"][reason] = m["blocked_by"].get(reason, 0) + 1
            return False
        bay_id = order[0]
        ok, _ = engine.commit_placement(batch, bay_id)
        if not ok:
            m["violations"] += 1
            return False
        arrival[batch.batch_id] = arrived
        m["placed"] += 1
        m["waits"].append(now - arrived)
        m["placed_t"] += batch.weight_tons
        m["gate_tm"] += batch.weight_tons * calculate_distance(ys.inbound_gate, engine.get_bay(bay_id).coordinates)
        return True

    def process_queue(now: float) -> None:
        still = []
        for arrived, batch in queue:
            if try_place(batch, arrived, now):
                continue
            if now - arrived >= max_wait_h:
                m["turned_away"] += 1
                m["away_by_grade"][batch.grade] = m["away_by_grade"].get(batch.grade, 0) + 1
                m["tons_away"] += batch.weight_tons
                m["waits"].append(now - arrived)
            else:
                still.append((arrived, batch))
        queue[:] = still

    def run_heat(now: float, furnace_id: str) -> None:
        update_ages(now)
        profile = FURNACE_PROFILES[furnace_id]
        furnace = furnaces[furnace_id]
        recipe = optimize_recipe(profile, yard_availability(ys))
        if not recipe.feasible:
            m["heats_short"] += 1
            return
        for comp in recipe.components:
            lifts, _ = plan_withdrawals(ys, comp.grade, comp.tons, furnace, CRANE_LIFT_CAPACITY_TONS,
                                        order=pull_order)
            for pl in lifts:
                bay = engine.get_bay(pl.bay_id)
                m["lifts"] += 1
                m["rehandles"] += bay.blocking_count(pl.slot_index)
                mine = arrival[pl.batch_id]
                older = any(b.grade == pl.grade and b.batch_id != pl.batch_id and arrival[b.batch_id] < mine - 1e-9
                            for other in ys.bays if other.is_aisle_accessible for b in other.batches)
                if older:
                    m["fifo_lifts"] += 1
                m["age_t"] += pl.tons * (now - mine)
                m["charged_t"] += pl.tons
                m["furnace_tm"] += pl.tons * calculate_distance(bay.coordinates, furnace.coordinates)
                engine.withdraw(pl.bay_id, pl.slot_index, pl.tons)

    events = [(a.time_h, 0, a) for a in scenario.trucks] + [(h.time_h, 1, h) for h in scenario.heats]
    events.sort(key=lambda e: (e[0], e[1]))
    now = 0.0
    for now, kind, ev in events:
        tav.record(now, _snapshot(engine))
        if kind == 0:
            queue.append((now, ev.batch))
        else:
            run_heat(now, ev.furnace_id)
        process_queue(now)
    end = max(scenario.days * 24.0, now)
    tav.record(end, _snapshot(engine))
    tav.record(end + 1e-9, _snapshot(engine))
    for arrived, batch in queue:  # still waiting at the end counts as turned away
        m["turned_away"] += 1
        m["away_by_grade"][batch.grade] = m["away_by_grade"].get(batch.grade, 0) + 1
        m["tons_away"] += batch.weight_tons
        m["waits"].append(end - arrived)

    stale = sum(b.weight_tons for bay in ys.bays for b in bay.batches if end - arrival[b.batch_id] > STALE_AGE_H)
    waits = m["waits"] or [0.0]
    lifts = m["lifts"] or 1
    return RunMetrics(
        policy=policy_name, seed=scenario.seed, trucks=len(scenario.trucks),
        trucks_placed=m["placed"], trucks_turned_away=m["turned_away"], tons_turned_away=round(m["tons_away"], 1),
        gate_wait_avg_h=round(statistics.mean(waits), 2), gate_wait_max_h=round(max(waits), 2),
        hard_constraint_violations=m["violations"],
        heats=len(scenario.heats), heats_short=m["heats_short"], lifts=m["lifts"],
        bays_per_grade=round(tav.mean("bays_per_grade"), 2),
        mixed_bay_share_pct=round(tav.mean("mixed"), 1),
        fill_occupied_pct=round(tav.mean("fill"), 1),
        rehandles_per_100_lifts=round(100.0 * m["rehandles"] / lifts, 1),
        fifo_violation_pct=round(100.0 * m["fifo_lifts"] / lifts, 1),
        age_at_charge_avg_h=round(m["age_t"] / m["charged_t"], 1) if m["charged_t"] else 0.0,
        stale_tons_end=round(stale, 1),
        gate_m_per_t=round(m["gate_tm"] / m["placed_t"], 1) if m["placed_t"] else 0.0,
        furnace_m_per_t=round(m["furnace_tm"] / m["charged_t"], 1) if m["charged_t"] else 0.0,
        decision_ms=round(1000.0 * m["decision_s"] / max(1, m["decisions"]), 3),
        turned_away_by_grade=dict(sorted(m["away_by_grade"].items(), key=lambda kv: -kv[1])),
        blocked_by=dict(sorted(m["blocked_by"].items(), key=lambda kv: -kv[1])),
    )


# ------------------------------------------------------------------------------
# Experiments & report
# ------------------------------------------------------------------------------

# metric -> (label, lower_is_better); None = informational (not ranked)
METRICS: Dict[str, Tuple[str, Optional[bool]]] = {
    "hard_constraint_violations": ("Hard-constraint violations", True),
    "trucks_turned_away": ("Trucks turned away", True),
    "gate_wait_avg_h": ("Avg gate wait (h)", True),
    "heats_short": ("Heats short of stock", True),
    "bays_per_grade": ("Bays per grade", True),
    "mixed_bay_share_pct": ("Mixed-grade bays (%)", True),
    "fill_occupied_pct": ("Fill of occupied bays (%)", False),
    "rehandles_per_100_lifts": ("Rehandles / 100 lifts", True),
    "fifo_violation_pct": ("FIFO-violating lifts (%)", True),
    "age_at_charge_avg_h": ("Avg age when charged (h)", None),  # rises when old stock is used first
    "stale_tons_end": (f"Stock older than {STALE_AGE_H:g} h at end (t)", True),
    "gate_m_per_t": ("Gate→bay m per t", True),
    "furnace_m_per_t": ("Bay→furnace m per t", True),
}


KEY_METRICS = ["trucks_turned_away", "heats_short", "mixed_bay_share_pct", "rehandles_per_100_lifts",
               "fifo_violation_pct", "age_at_charge_avg_h"]


def paired_diff(a: List[float], b: List[float]) -> Tuple[float, float]:
    """Mean of (a - b) per seed and its 95% half-interval (normal approximation)."""
    diffs = [x - y for x, y in zip(a, b)]
    if len(diffs) < 2:
        return (diffs[0] if diffs else 0.0), 0.0
    return statistics.mean(diffs), 1.96 * statistics.stdev(diffs) / math.sqrt(len(diffs))


class Summary(BaseModel):
    name: str
    description: str
    runs: int
    mean: Dict[str, float]
    std: Dict[str, float]
    turned_away_by_grade: Dict[str, int] = {}
    blocked_by: Dict[str, int] = {}
    per_seed: Dict[str, List[float]] = {}


def summarize(name: str, description: str, runs: List[RunMetrics]) -> Summary:
    data = [r.model_dump() for r in runs]
    keys = list(METRICS) + ["decision_ms"]
    mean = {k: round(statistics.mean(d[k] for d in data), 3) for k in keys}
    std = {k: round(statistics.pstdev(d[k] for d in data), 3) if len(data) > 1 else 0.0 for k in keys}
    away: Dict[str, int] = {}
    blocked: Dict[str, int] = {}
    for r in runs:
        for g, n in r.turned_away_by_grade.items():
            away[g] = away.get(g, 0) + n
        for k, n in r.blocked_by.items():
            blocked[k] = blocked.get(k, 0) + n
    per_seed = {k: [d[k] for d in data] for k in keys}
    return Summary(name=name, description=description, runs=len(runs), mean=mean, std=std, per_seed=per_seed,
                   turned_away_by_grade=dict(sorted(away.items(), key=lambda kv: -kv[1])),
                   blocked_by=dict(sorted(blocked.items(), key=lambda kv: -kv[1])))


ORIGINAL = dict(layout_changes=[], pull_order="fill_first", fifo_aged_hours=72.0)


def ablation_configs() -> List[Tuple[str, str, dict]]:
    """Original setup, each change alone on top of it, and the current setup (all changes)."""
    configs = [("original", "Layout, pull order and FIFO threshold before the changes", ORIGINAL)]
    for change, desc in LAYOUT_CHANGES.items():
        configs.append((f"+{change}", desc, {**ORIGINAL, "layout_changes": [change]}))
    configs.append(("+fifo_pulls", "Furnace pulls take the oldest pile first", {**ORIGINAL, "pull_order": "fifo"}))
    configs.append(("+fifo_24h", "FIFO placement factor triggers at 24 h instead of 72 h",
                    {**ORIGINAL, "fifo_aged_hours": 24.0}))
    configs.append(("current", "All changes (current defaults)", {}))
    return configs


def weight_variants() -> Dict[str, Dict[str, float]]:
    """Each factor removed in turn (others renormalized), plus equal weights."""
    variants = {"default": dict(DEFAULT_WEIGHTS)}
    for f in DEFAULT_WEIGHTS:
        rest = {k: v for k, v in DEFAULT_WEIGHTS.items() if k != f}
        total = sum(rest.values())
        variants[f"no_{f}"] = {**{k: v / total for k, v in rest.items()}, f: 0.0}
    variants["equal"] = {k: 1.0 / len(DEFAULT_WEIGHTS) for k in DEFAULT_WEIGHTS}
    return variants


class Report(BaseModel):
    days: int
    seeds: List[int]
    supply_ratio: float
    daily_charge_tons: float
    trucks_per_run: float
    policies: List[Summary]
    sensitivity: List[Summary]
    what_if: List[Summary] = []
    ablation: List[Summary] = []
    fifo_thresholds: List[Summary] = []


def run_evaluation(
    days: int = 3,
    seeds: Optional[List[int]] = None,
    supply_ratio: float = 1.0,
    policies: Optional[List[str]] = None,
    sensitivity: bool = True,
    sensitivity_policy: str = "engine_no_fill_first",
    what_if_slots: Optional[List[int]] = None,
    ablate: bool = True,
    fifo_thresholds: Optional[List[float]] = None,
) -> Report:
    seeds = seeds if seeds is not None else list(range(5))
    scenarios = [generate_scenario(seed=s, days=days, supply_ratio=supply_ratio) for s in seeds]
    names = policies or list(POLICIES)
    summaries = [summarize(n, POLICIES[n].description, [replay(sc, n) for sc in scenarios]) for n in names]
    sens = []
    if sensitivity:
        for vname, w in weight_variants().items():
            sens.append(summarize(vname, f"{sensitivity_policy} with weights {vname}",
                                  [replay(sc, sensitivity_policy, weights=w) for sc in scenarios]))
    ablation = []
    if ablate:
        for name, desc, kwargs in ablation_configs():
            ablation.append(summarize(name, desc, [replay(sc, "engine", **kwargs) for sc in scenarios]))
    fifo_thr = []
    for hours in (fifo_thresholds if fifo_thresholds is not None else [12.0, 24.0, 48.0, 72.0]):
        fifo_thr.append(summarize(f"fifo_{hours:g}h", f"engine with FIFO aged threshold {hours:g} h",
                                  [replay(sc, "engine", fifo_aged_hours=hours) for sc in scenarios]))
    what_if = []
    for n_slots in (what_if_slots if what_if_slots is not None else [4, 5]):
        what_if.append(summarize(f"engine_{n_slots}_slots", f"engine with {n_slots} slots per bay",
                                 [replay(sc, "engine", slots_per_bay=n_slots) for sc in scenarios]))
    return Report(
        days=days, seeds=seeds, supply_ratio=supply_ratio,
        daily_charge_tons=scenarios[0].daily_charge_tons if scenarios else 0.0,
        trucks_per_run=round(statistics.mean(len(sc.trucks) for sc in scenarios), 1) if scenarios else 0.0,
        policies=summaries, sensitivity=sens, what_if=what_if, ablation=ablation, fifo_thresholds=fifo_thr,
    )


def _fmt(s: Summary, key: str) -> str:
    v, sd = s.mean[key], s.std[key]
    digits = 0 if key in ("hard_constraint_violations",) else 1
    text = f"{v:.{digits}f}" if not float(v).is_integer() or digits else f"{int(v)}"
    return f"{text} ± {sd:.1f}" if sd >= 0.05 else text


def to_markdown(report: Report) -> str:
    lines = [
        "# Placement policy evaluation",
        "",
        f"- Scenario: {report.days} days, seeds {report.seeds}, supply ratio {report.supply_ratio:g} "
        f"(inbound tonnes / furnace charge tonnes), ~{report.trucks_per_run:g} trucks per run, "
        f"furnaces charge ~{report.daily_charge_tons:g} t/day.",
        "- Values are mean ± std over seeds. **Bold** = best policy for that metric.",
        "- Every policy chooses only among bays that pass the Stage 1 hard constraints; furnace pulls and "
        "recipes are identical for all policies.",
        "- Synthetic scenario (assumed supply mix and truck sizes, see `evaluation/scenario.py`).",
        "",
    ]

    def table(rows: List[Summary], first_col: str) -> List[str]:
        keys = list(METRICS)
        out = ["| Metric | " + " | ".join(f"`{s.name}`" for s in rows) + " |",
               "|---|" + "---|" * len(rows)]
        for k in keys:
            label, lower = METRICS[k]
            vals = [s.mean[k] for s in rows]
            best = None if lower is None else (min(vals) if lower else max(vals))
            cells = [f"**{_fmt(s, k)}**" if best is not None and math.isclose(s.mean[k], best, abs_tol=1e-9)
                     and len(set(vals)) > 1 else _fmt(s, k) for s in rows]
            out.append(f"| {label} | " + " | ".join(cells) + " |")
        out.append("| Decision time (ms) | " + " | ".join(f"{s.mean['decision_ms']:.2f}" for s in rows) + " |")
        return out

    lines += ["## Policies", ""]
    lines += [f"- `{s.name}`: {s.description}" for s in report.policies]
    lines += [""] + table(report.policies, "Policy") + [""]
    lines += ["## Why trucks are turned away", "",
              "Totals over all seeds. *Blocked by* counts, at each failed placement attempt, the hard "
              "constraint that rejected each bay of an otherwise allowed zone.", "",
              "| Policy | Turned away by grade | Blocked by |", "|---|---|---|"]
    for s in report.policies:
        away = ", ".join(f"{g} {n}" for g, n in s.turned_away_by_grade.items()) or "none"
        blocked = ", ".join(f"{k} {n}" for k, n in s.blocked_by.items()) or "none"
        lines.append(f"| `{s.name}` | {away} | {blocked} |")
    lines.append("")
    base = next((s for s in report.policies if s.name == "engine"), None)
    if base and len(report.seeds) > 1:
        lines += ["## Paired differences vs `engine`", "",
                  "Same scenarios for every policy, so differences are paired per seed: mean difference "
                  "(policy − engine) with a 95% interval (normal approximation). Weight variants (`no_*`, `equal`) are "
                  "compared with the same scoring at default weights instead. An interval that excludes 0 is a real "
                  "difference at this sample size; ✓ / ✗ = better / worse.", ""]
        keys = [k for k in KEY_METRICS]
        lines += ["| Policy | " + " | ".join(METRICS[k][0] for k in keys) + " |", "|---|" + "---|" * len(keys)]
        sens_base = next((s for s in report.sensitivity if s.name == "default"), None)
        rows = [(s, base) for s in report.policies if s is not base]
        rows += [(s, sens_base) for s in report.sensitivity if sens_base and s is not sens_base]
        for s, ref in rows:
            cells = []
            for k in keys:
                d, half = paired_diff(s.per_seed[k], ref.per_seed[k])
                lower = METRICS[k][1]
                sig = abs(d) > half and lower is not None
                mark = (" ✓" if (d < 0) == lower else " ✗") if sig and d != 0 else ""
                cells.append(f"{d:+.1f} ± {half:.1f}{mark}")
            label = f"`{s.name}`" if ref is base else f"`{s.name}` (vs default weights)"
            lines.append(f"| {label} | " + " | ".join(cells) + " |")
        lines.append("")
    if report.ablation:
        orig = report.ablation[0]
        lines += ["## Before / after the layout and pull-rule changes", "",
                  "`original` = layout, furnace-pull order and FIFO threshold before the changes; each `+change` "
                  "row adds one change to it; `current` = all changes. Paired difference vs `original` "
                  "(95% interval; ✓ / ✗ = better / worse).", ""]
        lines += [f"- `{s.name}`: {s.description}" for s in report.ablation] + [""]
        keys = KEY_METRICS + ["gate_wait_avg_h", "stale_tons_end"]
        lines += ["| Config | " + " | ".join(METRICS[k][0] for k in keys) + " |", "|---|" + "---|" * len(keys)]
        lines.append("| `original` (absolute) | " + " | ".join(_fmt(orig, k) for k in keys) + " |")
        for s in report.ablation[1:]:
            cells = []
            for k in keys:
                d, half = paired_diff(s.per_seed[k], orig.per_seed[k])
                sig = abs(d) > half and d != 0 and METRICS[k][1] is not None
                mark = (" ✓" if (d < 0) == METRICS[k][1] else " ✗") if sig else ""
                cells.append(f"{d:+.1f} ± {half:.1f}{mark}")
            lines.append(f"| `{s.name}` | " + " | ".join(cells) + " |")
        cur = report.ablation[-1]
        lines += ["", "| `current` (absolute) | " + " | ".join(_fmt(cur, k) for k in keys) + " |",
                  "|---|" + "---|" * len(keys), ""]
    if report.fifo_thresholds:
        lines += ["## FIFO placement threshold", "",
                  "Current engine with the FIFO factor's aged-stock threshold varied.", ""]
        lines += table(report.fifo_thresholds, "Threshold") + [""]
    if report.what_if:
        lines += ["## What-if: deeper bays", "",
                  "Same scenarios with the current engine, but every slotted bay holds more batches (bulk piles, "
                  "tonnage and volume limits unchanged). Shows whether trucks are turned away because of slot depth "
                  "or because of tonnage.", ""]
        lines += table(([base] if base else []) + report.what_if, "Layout") + [""]
    if report.sensitivity:
        lines += ["## Weight sensitivity", "",
                  "Scoring without the strict fill-first tiers, removing one factor at a time "
                  "(remaining weights renormalized). A factor whose removal changes nothing is not "
                  "influencing decisions in this scenario.", ""]
        lines += table(report.sensitivity, "Weights") + [""]
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> None:
    ap = argparse.ArgumentParser(description="Evaluate yard placement policies on seeded scenarios.")
    ap.add_argument("--days", type=int, default=3)
    ap.add_argument("--seeds", type=int, default=5, help="number of seeds (0..n-1)")
    ap.add_argument("--supply", type=float, default=1.0, help="inbound tonnes per furnace charge tonne")
    ap.add_argument("--policies", nargs="*", choices=list(POLICIES), help="default: all")
    ap.add_argument("--no-sensitivity", action="store_true")
    ap.add_argument("--out", type=Path, default=DEFAULT_REPORT_DIR / "placement_eval.md",
                    help="markdown report path (a .json is written next to it)")
    args = ap.parse_args(argv)

    t0 = time.perf_counter()
    report = run_evaluation(days=args.days, seeds=list(range(args.seeds)), supply_ratio=args.supply,
                            policies=args.policies, sensitivity=not args.no_sensitivity)
    md = to_markdown(report)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(md + "\n")
    args.out.with_suffix(".json").write_text(json.dumps(report.model_dump(), indent=2) + "\n")
    print(md)
    print(f"\nWrote {args.out} and {args.out.with_suffix('.json')} in {time.perf_counter() - t0:.1f}s")


if __name__ == "__main__":
    main()
