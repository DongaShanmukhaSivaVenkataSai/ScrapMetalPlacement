"""Bay selection logic for furnace pull operations.

When a furnace needs scrap of a specific grade, this module determines
which bay to pull from. Default order ("fifo"):
1. Age of that grade in the bay (oldest material first, in AGE_BUCKET_H buckets)
2. A bay already being drained (finish it so it can take new loads)
3. Fill level (fullest first)
4. Distance to furnace (minimize crane travel time)
The previous order ("fill_first": draining, fullest, oldest, nearest) left an
older pile waiting in ~43% of lifts (evaluation/README.md); it is kept as an option.
Within a bay the front slot is taken first; on a bulk pile, the oldest lot.
"""
import math
from typing import Dict, Optional, Tuple, List

from pydantic import BaseModel

from problem2.core.models import Bay, Slot, Furnace, YardState

PULL_ORDERS = ("fifo", "drain_then_fifo", "fill_first")
DEFAULT_PULL_ORDER = "fifo"
AGE_BUCKET_H = 4.0  # ages within the same bucket count as equally old


class PlannedLift(BaseModel):
    """One crane trip taking part of a pile from a bay slot to a furnace."""
    bay_id: str
    bay_name: str
    slot_index: int
    batch_id: str
    grade: str
    tons: float


def calculate_distance(p1: Tuple[float, float], p2: Tuple[float, float]) -> float:
    """Euclidean distance in meters between two yard points."""
    return math.hypot(p1[0] - p2[0], p1[1] - p2[1])


def get_bay_fill_ratio(bay: Bay) -> float:
    """Returns the fill ratio (0.0 to 1.0) as the max of weight, volume, and slot ratios."""
    wt_ratio = (bay.current_weight_tons / bay.max_weight_tons) if bay.max_weight_tons > 0 else 0.0
    vol_ratio = (bay.current_volume_m3 / bay.max_volume_m3) if bay.max_volume_m3 > 0 else 0.0
    slot_ratio = (len(bay.batches) / bay.max_slots) if bay.max_slots > 0 else 0.0
    return max(wt_ratio, vol_ratio, slot_ratio)


def source_bay_key(bay: Bay, grade: str, furnace: Furnace, order: str = DEFAULT_PULL_ORDER) -> tuple:
    """Sort key for bays holding `grade` (smallest first = pulled first)."""
    fill = get_bay_fill_ratio(bay)
    dist = calculate_distance(bay.coordinates, furnace.coordinates)
    if order == "fill_first":
        return (not bay.is_draining, -fill, -bay.oldest_batch_age_hours, dist)
    age_bucket = -math.floor(bay.oldest_age_of_grade(grade) / AGE_BUCKET_H)
    if order == "drain_then_fifo":
        return (not bay.is_draining, age_bucket, -fill, dist)
    if order != "fifo":
        raise ValueError(f"unknown pull order {order!r}; expected one of {PULL_ORDERS}")
    return (age_bucket, not bay.is_draining, -fill, dist)


def _slots_in_pull_order(bay: Bay, grade: str) -> List[Slot]:
    slots = [s for s in bay.slots if s.batch is not None and s.batch.grade == grade]
    if bay.bulk_pile:
        return sorted(slots, key=lambda s: (-s.batch.storage_duration_hours, s.slot_index))
    return sorted(slots, key=lambda s: s.slot_index)


def select_best_source_bay(
    yard_state: YardState,
    grade: str,
    furnace: Furnace,
    order: str = DEFAULT_PULL_ORDER,
) -> Optional[Tuple[Bay, Slot]]:
    """Selects the best bay and slot to pull scrap from for a furnace charge.
    
    Selection priority:
    1. Filter bays containing the requested grade
    2. Sort by fill level descending (consume fully-loaded bays first)
    3. Tiebreaker: oldest batch age descending (FIFO)
    4. Tiebreaker: distance to furnace ascending (minimize crane travel)
    5. Within selected bay, pick front-most occupied slot with matching grade
    
    Args:
        yard_state: Current state of the yard
        grade: The scrap grade the furnace needs
        furnace: The furnace requesting the scrap
    
    Returns:
        Tuple of (Bay, Slot) to pull from, or None if no matching scrap found
    """
    candidates = [
        bay for bay in yard_state.bays
        if bay.is_aisle_accessible and any(b.grade == grade for b in bay.batches)
    ]
    if not candidates:
        return None
    best_bay = min(candidates, key=lambda b: source_bay_key(b, grade, furnace, order))
    return (best_bay, _slots_in_pull_order(best_bay, grade)[0])


def plan_withdrawals(
    yard_state: YardState,
    grade: str,
    tons: float,
    furnace: Furnace,
    lift_capacity_tons: float,
    order: str = DEFAULT_PULL_ORDER,
) -> Tuple[List[PlannedLift], float]:
    """Plans the crane lifts needed to deliver `tons` of `grade` to a furnace.

    Drains one bay completely before moving to the next, in the same priority
    order as select_best_source_bay. Within a bay, the front-most slot is emptied
    first (oldest lot first on a bulk pile). Does not modify the yard.

    Returns (lifts, tonnes that could not be sourced).
    """
    bays = []
    for bay in yard_state.bays:
        if not bay.is_aisle_accessible:
            continue
        slots = _slots_in_pull_order(bay, grade)
        if slots:
            bays.append((bay, slots))
    bays.sort(key=lambda bs: source_bay_key(bs[0], grade, furnace, order))

    lifts: List[PlannedLift] = []
    needed = tons
    for bay, slots in bays:
        for slot in slots:
            left_in_slot = slot.batch.weight_tons
            while needed > 0.01 and left_in_slot > 0.01:
                take = min(lift_capacity_tons, left_in_slot, needed)
                lifts.append(PlannedLift(
                    bay_id=bay.bay_id, bay_name=bay.name, slot_index=slot.slot_index,
                    batch_id=slot.batch.batch_id, grade=grade, tons=round(take, 3),
                ))
                left_in_slot -= take
                needed -= take
            if needed <= 0.01:
                return lifts, 0.0
    return lifts, round(max(0.0, needed), 3)
