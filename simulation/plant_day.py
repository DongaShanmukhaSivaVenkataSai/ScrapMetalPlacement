"""
"Plant day" input for the discrete event simulation.

A realistic simulated day needs realistic material: the heats re-solve their
recipe on the stock in the yard at heat start, so a near-empty yard or a
handful of trucks makes most heats wait and then cancel. This builds the
day from the same seeded scenario generator the evaluations use:

- opening stock (days of furnace consumption) already in the yard at 06:00,
- the day's trucks arriving between 06:00 and 22:00, each with a synthetic gate
  photo so the gate audit runs. Supply "planned" (default) = a plant buying to its
  recipes (70% what the furnaces' charges need, 30% market variety); "market" = the
  assumed open-market mix, which brings too little low-phosphorus scrap and so
  stress-tests the plan (heats wait and some are cancelled).
"""

import math
import random
from typing import Dict, List, Tuple

from problem2.core.engine import ScrapPlacementEngine
from problem2.core.models import ScrapBatch
from problem2.evaluation.scenario import DEFAULT_SUPPLY_MIX, GATE_OPEN_H, generate_scenario, planned_supply_mix

# Synthetic gate photo per grade (vision/synthetic.py kinds). Steel grades without
# their own sample look like clean HMS, which is the right metal family.
GRADE_PHOTO: Dict[str, str] = {
    "HMS-1": "clean_hms", "HMS-2": "rusty_hms", "MELTING": "clean_hms", "PUNCHING": "clean_hms",
    "END_CUT": "clean_hms", "STRUCTURE": "clean_hms", "LIGHT_MIXED": "rusty_hms",
    "TURNINGS_OILY": "oily_turnings", "CAST_IRON": "cast_iron", "PIG_IRON": "cast_iron",
    "SPONGE_IRON": "sponge_iron", "SS-304": "stainless", "CU_BERRY": "copper_wire",
    "AL_EXTRUSION": "aluminium",
}


def build_plant_day(
    seed: int = 1,
    hours: float = 24.0,
    supply_ratio: float = 1.0,
    opening_stock_days: float = 0.5,
    gate_photos: bool = True,
    supply: str = "planned",
) -> Tuple[List[ScrapBatch], List[Tuple[float, dict]]]:
    """
    Returns (opening stock batches, [(arrival seconds from 06:00, batch dict)]).
    Arrival times are shifted so the gate opens at simulation time 0 (06:00).
    """
    if supply not in ("planned", "market"):
        raise ValueError("supply must be 'planned' or 'market'")
    mix = planned_supply_mix() if supply == "planned" else DEFAULT_SUPPLY_MIX
    sc = generate_scenario(seed=seed, days=max(1, math.ceil(hours / 24.0)), supply_ratio=supply_ratio,
                           opening_stock_days=opening_stock_days, supply_mix=mix)
    # Opening stock arrived over the previous days in no particular grade order: place it mixed
    # (seeded), not grade by grade, or the first grades fill the bays and later ones don't fit.
    opening = [t.batch for t in sc.trucks if t.time_h == 0]
    random.Random(seed * 31 + 5).shuffle(opening)
    arrivals = []
    for t in sc.trucks:
        if t.time_h == 0:
            continue
        sim_h = t.time_h - GATE_OPEN_H
        if 0 <= sim_h < hours:
            data = t.batch.model_dump(mode="json")
            if gate_photos and t.batch.grade in GRADE_PHOTO:
                data["sample_image"] = GRADE_PHOTO[t.batch.grade]
            arrivals.append((sim_h * 3600.0, data))
    arrivals.sort(key=lambda a: a[0])
    return opening, arrivals


def stock_opening(engine: ScrapPlacementEngine, opening: List[ScrapBatch]) -> Tuple[int, float, List[str]]:
    """Places opening stock with the engine's own recommendation. Returns (placed, tonnes, grades not placed)."""
    placed, tons, skipped = 0, 0.0, []
    for b in opening:
        recs = engine.recommend(b).recommendations
        if recs and engine.commit_placement(b, recs[0].bay_id)[0]:
            placed += 1
            tons += b.weight_tons
        else:
            skipped.append(b.grade)
    return placed, round(tons, 1), skipped
