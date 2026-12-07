"""
Seeded, reproducible yard scenarios: inbound trucks and furnace heats over N days.

Inbound tonnage per day matches what the furnaces charge per day (times
`supply_ratio`), split by a supply mix of the local grades. Furnace heats
follow each furnace's heats_per_day, evenly spaced and staggered. Opening
stock arrives at t=0 so the first heats have material. Times are in hours
from the start of day 0.

The supply mix, truck sizes and pick-out rates are ASSUMPTIONS for a
sponge-iron + scrap induction melt shop; replace them with gate records
when available.
"""

import random
from typing import Dict, List, Optional, Tuple

from pydantic import BaseModel, Field

from problem2.core.furnace_specs import FURNACE_PROFILES, PLAN_SAFETY_MARGIN, SCRAP_GRADES, FurnaceProfile
from problem2.core.models import PriorityLevel, ScrapBatch
from problem2.core.recipe import optimize_recipe

# Share of inbound tonnage per grade (sums to 1.0).
DEFAULT_SUPPLY_MIX: Dict[str, float] = {
    "SPONGE_IRON": 0.46, "HMS-1": 0.12, "HMS-2": 0.12, "PUNCHING": 0.08, "MELTING": 0.06,
    "STRUCTURE": 0.04, "END_CUT": 0.03, "CAST_IRON": 0.03, "LIGHT_MIXED": 0.02,
    "TURNINGS_OILY": 0.02, "PIG_IRON": 0.02,
}

def planned_supply_mix(plan_weight: float = 0.7, safety_margin: float = PLAN_SAFETY_MARGIN,
                       profiles: Optional[Dict[str, FurnaceProfile]] = None) -> Dict[str, float]:
    """
    Supply mix of a plant that buys to its recipes: `plan_weight` of the tonnage follows what the
    furnaces' ideal charges use per day (at the planning safety margin); the rest follows the
    market mix above (variety, opportunistic lots).
    """
    profiles = profiles or FURNACE_PROFILES
    need: Dict[str, float] = {}
    for p in profiles.values():
        for c in optimize_recipe(p, None, safety_margin=safety_margin).components:
            need[c.grade] = need.get(c.grade, 0.0) + c.tons * p.heats_per_day
    total = sum(need.values())
    # Sorted: the generator draws trucks grade by grade, so the order must not depend on set hashing.
    grades = sorted(set(need) | set(DEFAULT_SUPPLY_MIX))
    return {g: plan_weight * need.get(g, 0.0) / total + (1 - plan_weight) * DEFAULT_SUPPLY_MIX.get(g, 0.0)
            for g in grades}


# Truck net weight range (t) per grade.
TRUCK_TONS: Dict[str, Tuple[float, float]] = {
    "SPONGE_IRON": (25.0, 35.0), "HMS-1": (15.0, 30.0), "HMS-2": (15.0, 28.0), "PUNCHING": (10.0, 20.0),
    "MELTING": (15.0, 25.0), "STRUCTURE": (15.0, 30.0), "END_CUT": (10.0, 20.0), "CAST_IRON": (10.0, 25.0),
    "LIGHT_MIXED": (8.0, 15.0), "TURNINGS_OILY": (8.0, 15.0), "PIG_IRON": (20.0, 30.0),
}

# Copper / stainless / aluminium picked out of steel loads: expected lots per day, tonnes per lot.
PICKOUTS_PER_DAY: Dict[str, float] = {"CU_BERRY": 1.0, "SS-304": 0.5, "AL_EXTRUSION": 0.5}
PICKOUT_TONS = (0.5, 2.0)

GATE_OPEN_H, GATE_CLOSE_H = 6.0, 22.0
PRIORITY_WEIGHTS = [(PriorityLevel.LOW, 0.15), (PriorityLevel.MEDIUM, 0.70),
                    (PriorityLevel.HIGH, 0.12), (PriorityLevel.URGENT, 0.03)]


class TruckArrival(BaseModel):
    time_h: float
    batch: ScrapBatch


class HeatEvent(BaseModel):
    time_h: float
    furnace_id: str
    heat_id: str


class Scenario(BaseModel):
    seed: int
    days: int
    supply_ratio: float
    daily_charge_tons: float = Field(..., description="Charge the furnaces need per day (ideal recipes)")
    trucks: List[TruckArrival]
    heats: List[HeatEvent]


def daily_charge_tons(profiles: Dict[str, FurnaceProfile]) -> float:
    return sum(p.heats_per_day * optimize_recipe(p, None).charge_tons for p in profiles.values())


def _make_batch(rng: random.Random, grade: str, tons: float, n: int, time_h: float) -> ScrapBatch:
    spec = SCRAP_GRADES[grade]
    priority = rng.choices([p for p, _ in PRIORITY_WEIGHTS], [w for _, w in PRIORITY_WEIGHTS])[0]
    if not spec.chargeable:
        priority = PriorityLevel.LOW
    return ScrapBatch(
        batch_id=f"T{n:04d}-{grade}",
        metal_category=spec.category,
        grade=grade,
        weight_tons=round(tons, 2),
        volume_m3=round(tons / spec.bulk_density_t_m3 * rng.uniform(0.9, 1.15), 2),
        storage_required=spec.storage,
        production_priority=priority,
        arrival_timestamp=f"T+{time_h:.2f}h",
    )


def generate_scenario(
    seed: int = 0,
    days: int = 3,
    supply_ratio: float = 1.0,
    opening_stock_days: float = 0.5,
    first_heat_h: float = 6.0,
    supply_mix: Optional[Dict[str, float]] = None,
    profiles: Optional[Dict[str, FurnaceProfile]] = None,
) -> Scenario:
    rng = random.Random(seed)
    profiles = profiles or FURNACE_PROFILES
    mix = supply_mix or DEFAULT_SUPPLY_MIX
    per_day = daily_charge_tons(profiles)
    trucks: List[TruckArrival] = []
    n = 0

    def deliver(grade: str, target: float, t0: float, t1: float) -> None:
        nonlocal n
        lo, hi = TRUCK_TONS.get(grade, (10.0, 25.0))
        delivered = 0.0
        while delivered < target - lo / 2:
            tons = min(rng.uniform(lo, hi), max(lo, target - delivered))
            t = rng.uniform(t0, t1)
            n += 1
            trucks.append(TruckArrival(time_h=round(t, 3), batch=_make_batch(rng, grade, tons, n, t)))
            delivered += tons

    for grade, share in mix.items():
        deliver(grade, per_day * share * opening_stock_days, 0.0, 0.0)
    for day in range(days):
        t0, t1 = day * 24 + GATE_OPEN_H, day * 24 + GATE_CLOSE_H
        for grade, share in mix.items():
            deliver(grade, per_day * share * supply_ratio * rng.uniform(0.85, 1.15), t0, t1)
        for grade, rate in PICKOUTS_PER_DAY.items():
            lots = sum(1 for _ in range(4) if rng.random() < rate / 4)
            for _ in range(lots):
                n += 1
                t = rng.uniform(t0, t1)
                trucks.append(TruckArrival(time_h=round(t, 3),
                                           batch=_make_batch(rng, grade, rng.uniform(*PICKOUT_TONS), n, t)))

    heats: List[HeatEvent] = []
    for idx, (fid, p) in enumerate(sorted(profiles.items())):
        spacing = 24.0 / p.heats_per_day
        offset = first_heat_h + idx * 0.5
        for k in range(p.heats_per_day * days):
            heats.append(HeatEvent(time_h=round(offset + k * spacing, 3), furnace_id=fid,
                                   heat_id=f"{fid}-H{k + 1:02d}"))

    trucks.sort(key=lambda a: (a.time_h, a.batch.batch_id))
    heats.sort(key=lambda h: (h.time_h, h.furnace_id))
    return Scenario(seed=seed, days=days, supply_ratio=supply_ratio, daily_charge_tons=round(per_day, 1),
                    trucks=trucks, heats=heats)
