"""
Scheduling decision evaluation (Problem 3).

For seeded days (opening yard stock + trucks arriving during the day) it builds
the day plan with different planner settings and measures:

- Plan quality:  heats planned / ready from yard stock, outside material needed and
                 when it is first needed, cost per liquid tonne and the gap to the
                 unlimited-stock ideal, delays vs nominal slots, furnace and crane use.
- Robustness:    chemistry headroom to each limit, and a Monte Carlo estimate of the
                 probability that each heat taps off spec when the real scrap chemistry
                 varies around the grade averages (CVs below are ASSUMPTIONS).
- Execution:     the plan run in the discrete event simulation with the day's trucks
                 arriving: heats tapped / cancelled and start/tap slip vs the plan.

Planner settings compared: greedy (current), day_optimal (one LP shares the day's
stock across furnaces), no stagger, and safety margins inside the chemistry limits.
Throwaway engines only (state_file=None).

    python3 -m problem2.evaluation.schedule_eval --seeds 10
"""

import argparse
import json
import math
import random
import statistics
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from pydantic import BaseModel

from problem2.core.engine import ScrapPlacementEngine
from problem2.core.furnace_specs import ELEMENTS, FURNACE_PROFILES, SCRAP_GRADES
from problem2.core.recipe import GradeProps, check_spec, compute_chemistry, optimize_recipe
from problem2.core.scheduler import DaySchedule, build_day_schedule
from problem2.evaluation.placement_eval import paired_diff
from problem2.evaluation.scenario import Scenario, generate_scenario
from problem2.simulation.des_engine import DESEngine

DEFAULT_REPORT_DIR = Path(__file__).resolve().parent / "reports"
HORIZON_H = 24.0

# Coefficient of variation of each element between piles of the same grade (ASSUMED:
# typical spread of spectrometer results for mixed scrap; DRI and pig iron are more uniform).
CV_SCRAP = {"C": 0.20, "Mn": 0.15, "S": 0.25, "P": 0.25, "Cu": 0.30, "Sn": 0.30, "Cr": 0.30, "Ni": 0.30}
CV_UNIFORM = {"C": 0.15, "Mn": 0.10, "S": 0.20, "P": 0.15, "Cu": 0.20, "Sn": 0.20, "Cr": 0.20, "Ni": 0.20}
UNIFORM_GRADES = {"SPONGE_IRON", "PIG_IRON"}
MC_SAMPLES = 300

STOCK_LEVELS = {"lean": 0.5, "normal": 1.0}  # opening stock in days of furnace consumption


class PlannerConfig(BaseModel):
    name: str
    description: str
    recipe_mode: str = "greedy"
    safety_margin: float = 0.0
    stagger: bool = True


CONFIGS: List[PlannerConfig] = [
    PlannerConfig(name="greedy", description="Current: each heat takes the cheapest in-spec charge left"),
    PlannerConfig(name="day_optimal", recipe_mode="day_optimal",
                  description="One LP shares the day's stock across furnaces; equal slices per heat"),
    PlannerConfig(name="no_stagger", stagger=False, description="Greedy, all furnaces start together"),
    PlannerConfig(name="margin_2.5", safety_margin=0.025, description="Greedy, aim 2.5% inside every limit"),
    PlannerConfig(name="margin_5", safety_margin=0.05, description="Greedy, aim 5% inside every limit"),
    PlannerConfig(name="margin_10", safety_margin=0.10, description="Greedy, aim 10% inside every limit"),
]


class PlanMetrics(BaseModel):
    config: str
    stock: str
    seed: int
    heats: int
    heats_ready: int
    outside_tons: float
    first_outside_need_h: float
    cost_per_liquid_t: float
    ideal_gap_pct: float
    delay_avg_min: float
    delay_max_min: float
    furnace_busy_pct: float
    crane_util_pct: float
    min_headroom_pct: float
    offspec_prob_avg_pct: float
    offspec_prob_max_pct: float
    expected_offspec_heats: float
    sim_tapped: int
    sim_cancelled: int
    sim_start_slip_avg_min: float
    sim_tap_slip_avg_min: float
    binding: Dict[str, int] = {}


def _stock_yard(scenario: Scenario) -> Tuple[ScrapPlacementEngine, List]:
    """Places the opening-stock trucks (t=0) into a fresh yard; returns engine and the day's other trucks."""
    engine = ScrapPlacementEngine(state_file=None)
    later = []
    for a in scenario.trucks:
        if a.time_h > 0:
            later.append(a)
            continue
        recs = engine.recommend(a.batch).recommendations
        if recs:
            engine.commit_placement(a.batch, recs[0].bay_id)
    return engine, later


def _ideal_cost_per_t(schedule: DaySchedule) -> float:
    ideal = {fid: optimize_recipe(p, None).cost_per_liquid_ton for fid, p in FURNACE_PROFILES.items()}
    liquid = sum(h.recipe.liquid_tons for h in schedule.heats)
    return sum(ideal[h.furnace_id] * h.recipe.liquid_tons for h in schedule.heats) / liquid if liquid else 0.0


def offspec_probability(recipe, profile, rng: random.Random, samples: int = MC_SAMPLES) -> float:
    """Share of draws where the heat taps off spec when each charged pile's chemistry varies (lognormal)."""
    blend = {c.grade: c.tons for c in recipe.components}
    if not blend:
        return 0.0
    bad = 0
    for _ in range(samples):
        overrides = {}
        for g in blend:
            cv = CV_UNIFORM if g in UNIFORM_GRADES else CV_SCRAP
            base = SCRAP_GRADES[g].chemistry
            chem = {}
            for el in ELEMENTS:
                v = base.get(el, 0.0)
                if v > 0:
                    sigma = math.sqrt(math.log(1 + cv[el] ** 2))
                    chem[el] = v * math.exp(rng.gauss(-sigma * sigma / 2, sigma))  # mean-preserving
            overrides[g] = GradeProps(chemistry=chem)
        chem, _ = compute_chemistry(blend, overrides)
        if not all(c.ok for c in check_spec(chem, profile)):
            bad += 1
    return bad / samples


def _headroom(recipe) -> Tuple[float, Dict[str, float]]:
    """Smallest relative distance to a max limit (%), and per-element headroom."""
    per = {}
    for c in recipe.spec_checks:
        if c.max:
            per[c.element] = 100.0 * (c.max - c.value) / c.max
    return (min(per.values()) if per else 100.0), per


def _simulate(engine_yard, later_trucks, schedule: DaySchedule) -> Tuple[int, int, float, float]:
    engine = ScrapPlacementEngine(yard_state=engine_yard.model_copy(deep=True), state_file=None)
    des = DESEngine(placement_engine=engine)
    for a in later_trucks:
        des.schedule_truck_arrivals([a.batch.model_dump(mode="json")], start_time=a.time_h * 3600.0)
    des.schedule_heats(schedule)
    des.run(max_time=(HORIZON_H + 12) * 3600.0)
    planned = {h.heat_id: h for h in schedule.heats}
    tapped = [h for h in des.heats.values() if str(h["status"]).startswith("TAPPED")]
    cancelled = sum(1 for h in des.heats.values() if h["status"] == "CANCELLED")
    start_slip = [(h["actual_start_s"] - h["planned_start"]) / 60.0 for h in tapped if h.get("actual_start_s") is not None]
    tap_slip = [h["tap_s"] / 60.0 - planned[h["heat_id"]].tap_end_min for h in tapped if h.get("tap_s") is not None]
    return (len(tapped), cancelled, statistics.mean(start_slip) if start_slip else 0.0,
            statistics.mean(tap_slip) if tap_slip else 0.0)


def evaluate_plan(config: PlannerConfig, stock: str, seed: int, simulate: bool = True) -> PlanMetrics:
    scenario = generate_scenario(seed=seed, days=1, opening_stock_days=STOCK_LEVELS[stock])
    engine, later = _stock_yard(scenario)
    schedule = build_day_schedule(engine.yard_state, horizon_hours=HORIZON_H, recipe_mode=config.recipe_mode,
                                  safety_margin=config.safety_margin, stagger=config.stagger)
    heats = schedule.heats
    liquid = sum(h.recipe.liquid_tons for h in heats) or 1.0
    cost = sum(h.recipe.cost_total for h in heats)
    rng = random.Random(seed * 104729 + 7)
    probs, headrooms, binding = [], [], {}
    for h in heats:
        profile = FURNACE_PROFILES[h.furnace_id]
        probs.append(offspec_probability(h.recipe, profile, rng))
        low, per = _headroom(h.recipe)
        headrooms.append(low)
        for el, hr in per.items():
            if hr < 2.0:
                binding[el] = binding.get(el, 0) + 1
    busy = {}
    for h in heats:
        p = FURNACE_PROFILES[h.furnace_id]
        busy[h.furnace_id] = busy.get(h.furnace_id, 0.0) + (h.tap_end_min - h.charge_start_min) + p.turnaround_minutes
    sim = _simulate(engine.yard_state, later, schedule) if simulate else (0, 0, 0.0, 0.0)
    ideal = _ideal_cost_per_t(schedule)
    return PlanMetrics(
        config=config.name, stock=stock, seed=seed,
        heats=len(heats), heats_ready=sum(1 for h in heats if h.status == "READY"),
        outside_tons=round(sum(s.tons for s in schedule.shortfalls), 1),
        first_outside_need_h=round(min((s.needed_by_min for s in schedule.shortfalls), default=HORIZON_H * 60) / 60, 2),
        cost_per_liquid_t=round(cost / liquid, 1),
        ideal_gap_pct=round(100.0 * (cost / liquid - ideal) / ideal, 2) if ideal else 0.0,
        delay_avg_min=round(statistics.mean(h.delay_min for h in heats), 1) if heats else 0.0,
        delay_max_min=round(max((h.delay_min for h in heats), default=0.0), 1),
        furnace_busy_pct=round(100.0 * statistics.mean(busy.values()) / (HORIZON_H * 60), 1) if busy else 0.0,
        crane_util_pct=round(statistics.mean(schedule.crane_utilization.values()), 1),
        min_headroom_pct=round(min(headrooms, default=100.0), 2),
        offspec_prob_avg_pct=round(100.0 * statistics.mean(probs), 1) if probs else 0.0,
        offspec_prob_max_pct=round(100.0 * max(probs, default=0.0), 1),
        expected_offspec_heats=round(sum(probs), 2),
        sim_tapped=sim[0], sim_cancelled=sim[1],
        sim_start_slip_avg_min=round(sim[2], 1), sim_tap_slip_avg_min=round(sim[3], 1),
        binding=dict(sorted(binding.items(), key=lambda kv: -kv[1])),
    )


# metric -> (label, lower_is_better); None = informational
METRICS: Dict[str, Tuple[str, Optional[bool]]] = {
    "heats": ("Heats planned", False),
    "heats_ready": ("Heats ready from yard stock", False),
    "outside_tons": ("Outside material needed (t)", True),
    "first_outside_need_h": ("First outside material needed (h)", False),
    "cost_per_liquid_t": ("Charge cost (Rs / liquid t)", True),
    "ideal_gap_pct": ("Gap to unlimited-stock ideal (%)", True),
    "delay_avg_min": ("Avg delay vs nominal (min)", True),
    "furnace_busy_pct": ("Furnace busy (%)", None),
    "crane_util_pct": ("Crane utilisation (%)", None),
    "min_headroom_pct": ("Min chemistry headroom (%)", False),
    "offspec_prob_avg_pct": ("Avg P(off spec) per heat (%)", True),
    "expected_offspec_heats": ("Expected off-spec heats / day", True),
    "sim_tapped": ("Simulation: heats tapped", False),
    "sim_cancelled": ("Simulation: heats cancelled", True),
    "sim_start_slip_avg_min": ("Simulation: start slip (min)", True),
}


class Group(BaseModel):
    config: str
    description: str
    stock: str
    mean: Dict[str, float]
    std: Dict[str, float]
    per_seed: Dict[str, List[float]]
    binding: Dict[str, int]


class ScheduleReport(BaseModel):
    seeds: List[int]
    stock_levels: Dict[str, float]
    groups: List[Group]
    cv_scrap: Dict[str, float] = CV_SCRAP
    cv_uniform: Dict[str, float] = CV_UNIFORM


def run_evaluation(seeds: Optional[List[int]] = None, configs: Optional[List[str]] = None,
                   stocks: Optional[List[str]] = None, simulate: bool = True) -> ScheduleReport:
    seeds = seeds if seeds is not None else list(range(10))
    chosen = [c for c in CONFIGS if not configs or c.name in configs]
    groups = []
    for stock in (stocks or list(STOCK_LEVELS)):
        for cfg in chosen:
            runs = [evaluate_plan(cfg, stock, s, simulate) for s in seeds]
            data = [r.model_dump() for r in runs]
            binding: Dict[str, int] = {}
            for r in runs:
                for el, n in r.binding.items():
                    binding[el] = binding.get(el, 0) + n
            groups.append(Group(
                config=cfg.name, description=cfg.description, stock=stock,
                mean={k: round(statistics.mean(d[k] for d in data), 3) for k in METRICS},
                std={k: round(statistics.pstdev(d[k] for d in data), 3) if len(data) > 1 else 0.0 for k in METRICS},
                per_seed={k: [d[k] for d in data] for k in METRICS},
                binding=dict(sorted(binding.items(), key=lambda kv: -kv[1])),
            ))
    return ScheduleReport(seeds=seeds, stock_levels={k: STOCK_LEVELS[k] for k in (stocks or STOCK_LEVELS)},
                          groups=groups)


def _cell(g: Group, k: str) -> str:
    v, sd = g.mean[k], g.std[k]
    return f"{v:.1f} ± {sd:.1f}" if sd >= 0.05 else f"{v:.1f}"


def to_markdown(report: ScheduleReport) -> str:
    lines = [
        "# Scheduling decision evaluation",
        "",
        f"- Seeds {report.seeds}; one {HORIZON_H:g} h day per seed. Opening yard stock = "
        + ", ".join(f"`{k}` {v:g} day" for k, v in report.stock_levels.items())
        + " of furnace consumption (placed by the engine); the rest of the day's trucks arrive during "
          "the simulation run.",
        "- Plans are built at 06:00 from the opening stock only (trucks still to arrive show up as outside "
        "material needed). Values are mean ± std over seeds; **bold** = best for that stock level.",
        f"- Off-spec risk: {MC_SAMPLES} Monte Carlo draws per heat; each charged pile's element content is "
        "lognormal around its grade average with CV "
        + ", ".join(f"{el} {v:.0%}" for el, v in report.cv_scrap.items())
        + " (sponge/pig iron: " + ", ".join(f"{el} {v:.0%}" for el, v in report.cv_uniform.items())
        + "). These CVs are assumptions; replace them with spectrometer spread.",
        "- Simulation: the plan's heat start times run in the DES with the day's trucks arriving; the DES "
        "re-solves each recipe greedily on live stock at heat start (with the plan's safety margin).",
        "",
    ]
    for stock in report.stock_levels:
        rows = [g for g in report.groups if g.stock == stock]
        lines += [f"## Stock: `{stock}`", "", "| Metric | " + " | ".join(f"`{g.config}`" for g in rows) + " |",
                  "|---|" + "---|" * len(rows)]
        for k, (label, lower) in METRICS.items():
            vals = [g.mean[k] for g in rows]
            best = None if lower is None or len(set(vals)) < 2 else (min(vals) if lower else max(vals))
            cells = [f"**{_cell(g, k)}**" if best is not None and math.isclose(g.mean[k], best, abs_tol=1e-9)
                     else _cell(g, k) for g in rows]
            lines.append(f"| {label} | " + " | ".join(cells) + " |")
        lines.append("| Limits within 2% (heats) | " + " | ".join(
            ", ".join(f"{el} {n}" for el, n in g.binding.items()) or "-" for g in rows) + " |")
        base = next(g for g in rows if g.config == "greedy")
        lines += ["", f"Paired difference vs `greedy` ({stock} stock, 95% interval; ✓ / ✗ = better / worse):", "",
                  "| Config | " + " | ".join(METRICS[k][0] for k in KEY) + " |", "|---|" + "---|" * len(KEY)]
        for g in rows:
            if g is base:
                continue
            cells = []
            for k in KEY:
                d, half = paired_diff(g.per_seed[k], base.per_seed[k])
                lower = METRICS[k][1]
                sig = lower is not None and abs(d) > half and d != 0
                cells.append(f"{d:+.1f} ± {half:.1f}" + ((" ✓" if (d < 0) == lower else " ✗") if sig else ""))
            lines.append(f"| `{g.config}` | " + " | ".join(cells) + " |")
        lines.append("")
    lines += ["## Configurations", ""] + [f"- `{c.name}`: {c.description}" for c in CONFIGS] + [""]
    return "\n".join(lines)


KEY = ["outside_tons", "first_outside_need_h", "cost_per_liquid_t", "expected_offspec_heats", "delay_avg_min",
       "sim_cancelled"]


def main(argv: Optional[List[str]] = None) -> None:
    ap = argparse.ArgumentParser(description="Evaluate furnace scheduling decisions on seeded days.")
    ap.add_argument("--seeds", type=int, default=10)
    ap.add_argument("--configs", nargs="*", choices=[c.name for c in CONFIGS])
    ap.add_argument("--stocks", nargs="*", choices=list(STOCK_LEVELS))
    ap.add_argument("--no-sim", action="store_true", help="skip the DES execution check (faster)")
    ap.add_argument("--out", type=Path, default=DEFAULT_REPORT_DIR / "schedule_eval.md")
    args = ap.parse_args(argv)
    t0 = time.perf_counter()
    report = run_evaluation(list(range(args.seeds)), args.configs, args.stocks, simulate=not args.no_sim)
    md = to_markdown(report)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(md + "\n")
    args.out.with_suffix(".json").write_text(json.dumps(report.model_dump(), indent=2) + "\n")
    print(md)
    print(f"\nWrote {args.out} and {args.out.with_suffix('.json')} in {time.perf_counter() - t0:.1f}s")


if __name__ == "__main__":
    main()
