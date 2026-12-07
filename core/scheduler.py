"""
Furnace heat scheduler (Problem 3: "giving a schedule when should a scrap
metal batch move to furnace").

Builds a day plan for the 4 furnaces:
1. Nominal heat slots: each furnace's heats_per_day spread evenly over the
   horizon, furnaces staggered so their charging windows don't coincide.
2. For each heat (in time order) the recipe optimizer picks the cheapest
   in-spec blend from the stock that is *left after earlier heats*.
3. The blend becomes crane lifts (bay/slot/batch/tonnes), draining the
   fullest bay first. Lifts are list-scheduled on the 2 cranes, which
   gives the real charging window.
4. Charge -> melt -> refine -> tap -> turnaround timings follow; a furnace
   can't start its next heat before the previous one is tapped.

Shortfalls (grade tonnage the yard can't supply) are reported with the time
the material is needed by, and modelled as lifts from the inbound gate.
"""

import math
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

from pydantic import BaseModel, Field

from problem2.core.bay_selector import plan_withdrawals
from problem2.core.engine import ScrapPlacementEngine
from problem2.core.furnace_specs import FURNACE_PROFILES, PLAN_SAFETY_MARGIN, FurnaceProfile
from problem2.core.models import Furnace, YardState
from problem2.core.recipe import (
    GradeOverrides, Recipe, optimize_day, optimize_recipe, recipe_from_blend, stock_overrides, yard_availability,
)
from problem2.simulation.config import (
    CRANE_DEPOSIT_TIME_S,
    CRANE_LIFT_CAPACITY_TONS,
    CRANE_PICKUP_TIME_S,
    CRANE_TRAVEL_SPEED_MPS,
    FURNACE_CHARGE_TIME_S,
    INBOUND_GATE_POSITION,
    NUM_CRANES,
)

DEFAULT_START_ISO = "2026-09-05T06:00:00Z"
RECIPE_MODES = ("greedy", "day_optimal")
DEFAULT_SAFETY_MARGIN = PLAN_SAFETY_MARGIN  # see furnace_specs.py
INBOUND_SOURCE = "INBOUND"


class ScheduledLift(BaseModel):
    lift_id: str
    heat_id: str
    crane_id: str
    source_bay_id: str = Field(..., description="Bay id, or INBOUND for material still to be received")
    source_bay_name: str
    slot_index: Optional[int] = None
    batch_id: Optional[str] = None
    grade: str
    tons: float
    start_min: float
    end_min: float
    start_time: str
    end_time: str


class HeatPhase(BaseModel):
    name: str  # CHARGING, MELTING, REFINING, TAPPING
    start_min: float
    end_min: float


class PlannedHeat(BaseModel):
    heat_id: str
    furnace_id: str
    furnace_name: str
    steel_grade: str
    sequence: int
    status: str = Field(..., description="READY, SHORTFALL, or NO_VALID_RECIPE")
    nominal_start_min: float
    charge_start_min: float
    tap_end_min: float
    charge_start_time: str
    tap_time: str
    delay_min: float = Field(..., description="Minutes later than the nominal slot (crane or furnace contention)")
    phases: List[HeatPhase]
    recipe: Recipe
    lifts: List[ScheduledLift]


class ShortfallItem(BaseModel):
    grade: str
    tons: float
    needed_by: str
    needed_by_min: float
    heats: List[str]


class FurnaceSummary(BaseModel):
    furnace_id: str
    steel_grade: str
    target_heats: int
    planned_heats: int
    ready_heats: int
    scrap_tons: float
    liquid_tons: float
    scrap_cost: float


class DaySchedule(BaseModel):
    start_iso: str
    horizon_hours: float
    heats: List[PlannedHeat]
    furnaces: List[FurnaceSummary]
    shortfalls: List[ShortfallItem]
    crane_utilization: Dict[str, float]
    warnings: List[str] = Field(default_factory=list)
    assumptions: List[str] = Field(default_factory=list)
    recipe_mode: str = "greedy"
    safety_margin: float = 0.0


class _CraneTrack:
    """Minimal crane timeline for planning (position + time it becomes free)."""

    def __init__(self, crane_id: str, position: Tuple[float, float]):
        self.crane_id = crane_id
        self.position = position
        self.free_at = 0.0  # minutes
        self.busy_min = 0.0


def _travel_min(a: Tuple[float, float], b: Tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1]) / CRANE_TRAVEL_SPEED_MPS / 60.0


def _fmt(start: datetime, minutes: float) -> str:
    return (start + timedelta(minutes=minutes)).strftime("%H:%M")


def _nominal_slots(profiles: List[FurnaceProfile], horizon_min: float,
                   stagger: bool = True) -> List[Tuple[float, FurnaceProfile, int]]:
    slots = []
    for idx, p in enumerate(profiles):
        spacing = horizon_min / p.heats_per_day
        # Stagger furnaces across the first quarter of their spacing.
        offset = idx * min(spacing, horizon_min / 8) / max(1, len(profiles)) if stagger else 0.0
        for n in range(p.heats_per_day):
            slots.append((offset + n * spacing, p, n + 1))
    slots.sort(key=lambda s: (s[0], s[1].furnace_id))
    return slots


def build_day_schedule(
    yard_state: YardState,
    horizon_hours: float = 24.0,
    start_iso: str = DEFAULT_START_ISO,
    heats_per_day: Optional[Dict[str, int]] = None,
    profiles: Optional[Dict[str, FurnaceProfile]] = None,
    recipe_mode: str = "greedy",
    safety_margin: float = DEFAULT_SAFETY_MARGIN,
    stagger: bool = True,
    overrides: GradeOverrides = None,
) -> DaySchedule:
    """
    Plans every furnace heat for the horizon without modifying `yard_state`.

    recipe_mode:
      "greedy"      - each heat (in time order) takes the cheapest in-spec charge from what is left.
      "day_optimal" - one LP shares the day's stock across all furnaces (clean, low-residual
                      scrap goes where the spec needs it most); every heat of a furnace charges
                      an equal slice of that furnace's day blend. Minimizes the day's outside
                      material and cost, but spreads any outside material over all heats.
    safety_margin: aim this fraction inside every chemistry limit.
    stagger: offset furnace start times so charging windows don't coincide.
    overrides: per-grade chemistry/yield of the actual stock; default: from the gate-graded
        batches in the yard (recipe.stock_overrides), grade averages otherwise.
    """
    if overrides is None:
        overrides = stock_overrides(yard_state)
    if recipe_mode not in RECIPE_MODES:
        raise ValueError(f"recipe_mode must be one of {RECIPE_MODES}")
    start_dt = datetime.fromisoformat(start_iso.replace("Z", "+00:00"))
    if start_dt.tzinfo is None:
        start_dt = start_dt.replace(tzinfo=timezone.utc)
    horizon_min = horizon_hours * 60.0

    base_profiles = profiles or FURNACE_PROFILES
    furnaces: Dict[str, Furnace] = {f.furnace_id: f for f in yard_state.furnaces}
    active_profiles: List[FurnaceProfile] = []
    warnings: List[str] = []
    for fid, p in sorted(base_profiles.items()):
        if fid not in furnaces:
            continue
        if furnaces[fid].active_status == "MAINTENANCE":
            warnings.append(f"{fid} is under maintenance and was not scheduled.")
            continue
        if heats_per_day and fid in heats_per_day:
            p = p.model_copy(update={"heats_per_day": int(heats_per_day[fid])})
        active_profiles.append(p)

    # Work on a throwaway copy of the yard so the plan can consume stock.
    sandbox = ScrapPlacementEngine(yard_state=yard_state.model_copy(deep=True), state_file=None)

    cranes = [
        _CraneTrack(f"CRANE-{i + 1}", (40.0, 25.0 + i * 50.0)) for i in range(NUM_CRANES)
    ]
    furnace_ready_at: Dict[str, float] = {p.furnace_id: 0.0 for p in active_profiles}
    heats: List[PlannedHeat] = []
    shortfall_acc: Dict[str, ShortfallItem] = {}
    lift_counter = 0
    slots = _nominal_slots(active_profiles, horizon_min, stagger)

    # Per-heat slice of each furnace's day blend: grade -> (yard t, outside t), used by "day_optimal".
    day_blend: Optional[Dict[str, Dict[str, Tuple[float, float]]]] = None
    if recipe_mode == "day_optimal":
        counts = {p.furnace_id: sum(1 for _, sp, _ in slots if sp.furnace_id == p.furnace_id) for p in active_profiles}
        allocation = optimize_day([(p, counts[p.furnace_id]) for p in active_profiles],
                                  yard_availability(sandbox.yard_state), safety_margin, overrides)
        if allocation is None:
            warnings.append("No day-level allocation meets the specs; falling back to greedy recipes.")
        else:
            day_blend = {
                a.furnace_id: {
                    g: (a.yard_tons.get(g, 0.0) / a.heats, a.outside_tons.get(g, 0.0) / a.heats)
                    for g in set(a.yard_tons) | set(a.outside_tons)
                }
                for a in allocation
            }

    for nominal, profile, seq in slots:
        fid = profile.furnace_id
        furnace = furnaces[fid]
        heat_id = f"{fid}-H{seq:02d}"
        earliest = max(nominal, furnace_ready_at[fid])
        if earliest >= horizon_min:
            warnings.append(
                f"{heat_id} does not fit in the {horizon_hours:g}h horizon "
                f"(furnace busy until {_fmt(start_dt, furnace_ready_at[fid])})."
            )
            continue

        if day_blend is not None and fid in day_blend:
            blend = day_blend[fid]
            recipe = recipe_from_blend(profile, profile.tap_tons, blend,
                                       feasible=all(o <= 0.01 for _, o in blend.values()),
                                       notes=["Equal slice of the day-level allocation (recipe_mode=day_optimal)."],
                                       overrides=overrides)
        else:
            recipe = optimize_recipe(profile, yard_availability(sandbox.yard_state),
                                     safety_margin=safety_margin, overrides=overrides)
        if not recipe.components:
            heats.append(PlannedHeat(
                heat_id=heat_id, furnace_id=fid, furnace_name=furnace.name,
                steel_grade=profile.steel_grade, sequence=seq, status="NO_VALID_RECIPE",
                nominal_start_min=nominal, charge_start_min=earliest, tap_end_min=earliest,
                charge_start_time=_fmt(start_dt, earliest), tap_time=_fmt(start_dt, earliest),
                delay_min=round(earliest - nominal, 1), phases=[], recipe=recipe, lifts=[],
            ))
            continue

        # Turn the recipe into lifts: from yard bays first, remainder from the gate.
        planned: List[Tuple[str, str, Optional[int], Optional[str], str, float, Tuple[float, float]]] = []
        for comp in recipe.components:
            yard_lifts, missing = plan_withdrawals(
                sandbox.yard_state, comp.grade, comp.tons, furnace, CRANE_LIFT_CAPACITY_TONS
            )
            for pl in yard_lifts:
                bay = sandbox.get_bay(pl.bay_id)
                planned.append((pl.bay_id, pl.bay_name, pl.slot_index, pl.batch_id, pl.grade, pl.tons, bay.coordinates))
                sandbox.withdraw(pl.bay_id, pl.slot_index, pl.tons)
            while missing > 0.01:
                take = min(CRANE_LIFT_CAPACITY_TONS, missing)
                planned.append((INBOUND_SOURCE, "Inbound gate (to be received)", None, None,
                                comp.grade, round(take, 3), INBOUND_GATE_POSITION))
                missing -= take

        # List-schedule the lifts on the cranes (earliest-finishing crane first).
        lifts: List[ScheduledLift] = []
        for bay_id, bay_name, slot_idx, batch_id, grade, tons, src in planned:
            best = None
            for c in cranes:
                start = max(earliest, c.free_at)
                end = (start + _travel_min(c.position, src) + CRANE_PICKUP_TIME_S / 60.0
                       + _travel_min(src, furnace.coordinates) + CRANE_DEPOSIT_TIME_S / 60.0)
                if best is None or end < best[2]:
                    best = (c, start, end)
            crane, start, end = best
            crane.busy_min += end - start
            crane.free_at = end
            crane.position = furnace.coordinates
            lift_counter += 1
            lifts.append(ScheduledLift(
                lift_id=f"L{lift_counter:04d}", heat_id=heat_id, crane_id=crane.crane_id,
                source_bay_id=bay_id, source_bay_name=bay_name, slot_index=slot_idx, batch_id=batch_id,
                grade=grade, tons=tons, start_min=round(start, 1), end_min=round(end, 1),
                start_time=_fmt(start_dt, start), end_time=_fmt(start_dt, end),
            ))

        charge_start = min(l.start_min for l in lifts)
        charge_end = max(l.end_min for l in lifts) + FURNACE_CHARGE_TIME_S / 60.0
        melt_end = charge_end + profile.melt_minutes
        refine_end = melt_end + profile.refine_minutes
        tap_end = refine_end + profile.tap_minutes
        furnace_ready_at[fid] = tap_end + profile.turnaround_minutes

        status = "READY" if recipe.feasible else "SHORTFALL"
        for grade, tons in recipe.shortfall.items():
            item = shortfall_acc.get(grade)
            if item is None:
                shortfall_acc[grade] = ShortfallItem(
                    grade=grade, tons=tons, needed_by=_fmt(start_dt, charge_start),
                    needed_by_min=round(charge_start, 1), heats=[heat_id],
                )
            else:
                item.tons = round(item.tons + tons, 2)
                item.heats.append(heat_id)

        heats.append(PlannedHeat(
            heat_id=heat_id, furnace_id=fid, furnace_name=furnace.name,
            steel_grade=profile.steel_grade, sequence=seq, status=status,
            nominal_start_min=round(nominal, 1),
            charge_start_min=round(charge_start, 1), tap_end_min=round(tap_end, 1),
            charge_start_time=_fmt(start_dt, charge_start), tap_time=_fmt(start_dt, tap_end),
            delay_min=round(charge_start - nominal, 1),
            phases=[
                HeatPhase(name="CHARGING", start_min=round(charge_start, 1), end_min=round(charge_end, 1)),
                HeatPhase(name="MELTING", start_min=round(charge_end, 1), end_min=round(melt_end, 1)),
                HeatPhase(name="REFINING", start_min=round(melt_end, 1), end_min=round(refine_end, 1)),
                HeatPhase(name="TAPPING", start_min=round(refine_end, 1), end_min=round(tap_end, 1)),
            ],
            recipe=recipe,
            lifts=lifts,
        ))

    heats.sort(key=lambda h: (h.charge_start_min, h.furnace_id))

    summaries = []
    for p in active_profiles:
        fh = [h for h in heats if h.furnace_id == p.furnace_id]
        ready = [h for h in fh if h.status == "READY"]
        summaries.append(FurnaceSummary(
            furnace_id=p.furnace_id, steel_grade=p.steel_grade,
            target_heats=p.heats_per_day, planned_heats=len(fh), ready_heats=len(ready),
            scrap_tons=round(sum(h.recipe.charge_tons for h in fh if h.recipe.components), 1),
            liquid_tons=round(sum(h.recipe.liquid_tons for h in fh), 1),
            scrap_cost=round(sum(h.recipe.cost_total for h in fh), 2),
        ))
        if len(fh) < p.heats_per_day:
            warnings.append(f"{p.furnace_id}: only {len(fh)} of {p.heats_per_day} target heats fit in the horizon.")

    span = max(horizon_min, max((h.tap_end_min for h in heats), default=0.0))
    return DaySchedule(
        start_iso=start_dt.isoformat(),
        horizon_hours=horizon_hours,
        heats=heats,
        furnaces=summaries,
        shortfalls=sorted(shortfall_acc.values(), key=lambda s: s.needed_by_min),
        crane_utilization={c.crane_id: round(100.0 * c.busy_min / span, 1) for c in cranes},
        warnings=warnings,
        recipe_mode=recipe_mode,
        safety_margin=safety_margin,
        assumptions=[
            "Material chemistry, share limits and cycle times are placeholder values; prices and "
            "steel limits are indicative public data (sources in problem2/core/furnace_specs.py).",
            "Induction furnaces are modelled as charge-then-melt; in practice charging continues in "
            "portions while the first charge melts.",
            f"Each crane lift carries up to {CRANE_LIFT_CAPACITY_TONS:g} t; cranes are shared by all furnaces.",
            "Crane time for inbound trucks arriving during the day is not reserved in this plan.",
            "Shortfall material is assumed to be craned from the inbound gate when it arrives.",
        ],
    )
