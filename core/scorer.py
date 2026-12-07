import math
from typing import List, Tuple, Optional
from problem2.core.models import (
    Bay,
    ScrapBatch,
    Furnace,
    FurnaceDemandProfile,
    ScoreBreakdown,
    PriorityLevel,
)

# Default weights summing to 1.0
DEFAULT_WEIGHTS = {
    "furnace_demand": 0.25,
    "retrieval_access": 0.20,
    "fifo_priority": 0.15,
    "grade_consolidation": 0.25,
    "space_utilization": 0.15,
}


# Stock older than this counts as "aged" for FIFO protection. The yard turns over in
# roughly a shift, so a multi-day threshold never triggers (see evaluation/README.md).
FIFO_AGED_HOURS = 24.0


def calculate_distance(p1: Tuple[float, float], p2: Tuple[float, float]) -> float:
    """Euclidean distance in meters between two yard points."""
    return math.hypot(p1[0] - p2[0], p1[1] - p2[1])


def score_furnace_demand(
    bay: Bay,
    batch: ScrapBatch,
    furnaces: List[Furnace],
    demand_profile: FurnaceDemandProfile,
    max_yard_dist: float = 120.0
) -> Tuple[float, str]:
    """
    Score 1: Furnace Demand & Proximity (0 - 100).
    Uses expected demand for the batch's grade across Furnaces 1-4.
    Locations closer to furnaces with HIGH demand score highest.
    """
    if not furnaces:
        return 50.0, "No furnaces defined."

    total_weighted_prox = 0.0
    total_demand_weight = 0.0
    demand_details = []

    for f in furnaces:
        dist = calculate_distance(bay.coordinates, f.coordinates)
        # Normalized proximity: 100 at 0m, 0 at max_yard_dist
        prox = max(0.0, min(100.0, 100.0 - (dist / max_yard_dist) * 100.0))
        
        # Get expected demand weight (0.0 to 1.0)
        dem_weight = demand_profile.get_demand_weight(
            batch.grade, batch.metal_category.value, f.furnace_id
        )
        
        total_weighted_prox += dem_weight * prox
        total_demand_weight += dem_weight
        
        if dem_weight > 0.4:
            demand_details.append(f"{f.name} (Dist: {round(dist, 1)}m, Demand: {round(dem_weight, 2)})")

    if total_demand_weight > 0:
        final_score = round(total_weighted_prox / total_demand_weight, 1)
    else:
        # Fallback to average proximity if all demands are NONE
        avg_prox = sum(
            max(0.0, 100.0 - (calculate_distance(bay.coordinates, f.coordinates) / max_yard_dist) * 100.0)
            for f in furnaces
        ) / len(furnaces)
        final_score = round(avg_prox, 1)

    summary = f"Demand proximity {final_score}/100. Key targets: {', '.join(demand_details) if demand_details else 'Balanced'}"
    return final_score, summary


def determine_best_target_slot(bay: Bay) -> int:
    """
    Determine which slot the incoming batch would be placed into.
    Slots are filled 0 (Front) -> 1 (Middle) -> 2 (Rear) for accessible stacking.
    """
    for s in bay.slots:
        if s.is_empty:
            return s.slot_index
    # Fallback to next index if slots list is shorter than max_slots
    return len(bay.slots)


def score_retrieval_accessibility(bay: Bay, batch: ScrapBatch) -> Tuple[float, int, int, str]:
    """
    Score 2: Retrieval Accessibility (0 - 100).
    Evaluates how easily the batch can be retrieved when needed:
    - Slot 0 (Front): 0 blocking batches -> 100 pts.
    - Slot 1 (Middle): 1 blocking batch in front -> 70 pts.
    - Slot 2 (Rear): 2 blocking batches in front -> 40 pts.
    Also applies a penalty if the bay is far from the central yard transit corridor.
    """
    target_slot = determine_best_target_slot(bay)
    
    # Number of batches that would block retrieval of this batch
    # Batches in front of target_slot (i.e. slot_index < target_slot)
    blocking_count = bay.blocking_count(target_slot)

    # Base score based on blocking count
    if bay.bulk_pile:
        base_score = 100.0
        acc_text = "Bulk pile (any lot can be grabbed directly)"
    elif blocking_count == 0:
        base_score = 100.0
        acc_text = "Direct front-row access (0 blocking batches)"
    elif blocking_count == 1:
        base_score = 70.0
        acc_text = "Middle slot (1 batch must be shifted to retrieve)"
    else:
        base_score = 40.0
        acc_text = f"Rear slot ({blocking_count} batches must be shifted to retrieve)"

    # Bay aisle accessibility check (we know it passed hard check, but can reward wide lanes)
    # Distance to central transit line (x=40m is main spine)
    corridor_dist = abs(bay.coordinates[0] - 40.0)
    corridor_penalty = min(15.0, (corridor_dist / 60.0) * 15.0)
    final_score = round(max(10.0, base_score - corridor_penalty), 1)

    return final_score, target_slot, blocking_count, f"{acc_text}, corridor penalty: -{round(corridor_penalty, 1)} pts"


def score_fifo_priority(bay: Bay, batch: ScrapBatch, target_slot: int) -> Tuple[float, str]:
    """
    Score 3: Aging & FIFO Priority Protection (0 - 100).
    - Prevents older (aged) scrap or high-priority material from becoming buried.
    - If bay already has an aged batch (>= FIFO_AGED_HOURS) or a HIGH/URGENT batch, placing a new
      batch in front of it (blocking it) or crowding its bay is penalized.
    - If incoming batch is URGENT / HIGH priority, it requires front-row (Slot 0) access.
    """
    score = 100.0
    notes = []

    # Check incoming batch urgency
    is_incoming_urgent = batch.production_priority in (PriorityLevel.HIGH, PriorityLevel.URGENT)
    
    if is_incoming_urgent:
        if target_slot == 0:
            score = 100.0
            notes.append("Urgent batch allocated to unobstructed front slot (+100)")
        else:
            # Urgent batch should NOT be buried behind other batches
            score -= (target_slot * 35.0)
            notes.append(f"Penalty: High-priority batch placed in Slot {target_slot} behind existing scrap")

    # Check impact on existing batches in the bay
    if not bay.is_empty:
        oldest_age = bay.oldest_batch_age_hours
        highest_priority = bay.max_priority_level
        
        traps = not bay.bulk_pile and any(s.slot_index > target_slot and not s.is_empty for s in bay.slots)
        if oldest_age >= FIFO_AGED_HOURS:
            # We must be careful not to trap old scrap
            # If target_slot is in front of older scrap (FIFO inversion):
            # In our model, slot 0 is retrieved first. If existing scrap is at slot 1 or 2,
            # placing in slot 0 would seal it in!
            if traps:
                score -= 45.0
                notes.append(f"FIFO Risk: Placing here traps older scrap ({round(oldest_age, 1)}h old) behind new batch")
            else:
                score -= 10.0
                notes.append(f"Bay holds aged scrap ({round(oldest_age, 1)}h old); monitored")
        
        # If existing scrap is higher priority than incoming batch
        if highest_priority > batch.production_priority.weight_rank:
            if traps:
                score -= 40.0
                notes.append("Priority Inversion: Placing low-priority scrap in front of higher-priority scrap")

    final_score = round(max(0.0, min(100.0, score)), 1)
    summary = "; ".join(notes) if notes else "No FIFO conflicts; clean access"
    return final_score, summary


def score_grade_consolidation(bay: Bay, batch: ScrapBatch) -> Tuple[float, str]:
    """
    Score 4: Grade Consolidation (0 - 100).
    - Same grade AND bay >60% full (by weight or volume) -> 100 (fill this bay first)
    - Same grade AND bay <=60% full -> 90 (same grade but less urgent)
    - Empty bay -> 45 (strongly discouraged while same-grade space exists)
    - Compatible but different grade -> 30 (even more discouraged)
    """
    if bay.is_empty:
        return 45.0, "Empty bay: Fresh pile initiation"

    existing_grade = bay.dominant_grade
    if existing_grade == batch.grade:
        wt_ratio = bay.current_weight_tons / bay.max_weight_tons if bay.max_weight_tons > 0 else 0
        vol_ratio = bay.current_volume_m3 / bay.max_volume_m3 if bay.max_volume_m3 > 0 else 0
        slot_ratio = len(bay.batches) / bay.max_slots if bay.max_slots > 0 else 0
        fill_pct = max(wt_ratio, vol_ratio, slot_ratio) * 100.0
        if fill_pct > 60.0:
            return 100.0, f"Exact grade match: Consolidates with highly filled {batch.grade} pile (>60%)"
        else:
            return 90.0, f"Exact grade match: Consolidates with {batch.grade} pile (<=60% filled)"
    else:
        return 30.0, f"Grade variation: Bay holds {existing_grade}, incoming is {batch.grade}"


def score_space_utilization(bay: Bay, batch: ScrapBatch) -> Tuple[float, str]:
    """
    Score 5: Space Utilization (0 - 100).
    Evaluates projected packing efficiency:
    - 80% to 95% full -> 100 pts (Ideal compact utilization).
    - 65% to 80% full -> 85 pts.
    - 45% to 65% full -> 70 pts.
    - < 45% full -> 55 pts.
    - > 95% full -> 75 pts (Near saturation buffer margin).
    Consolidation bonus: +15 points (capped at 100) if bay has same grade and this placement pushes utilization above 80%.
    """
    proj_weight = bay.current_weight_tons + batch.weight_tons
    proj_volume = bay.current_volume_m3 + batch.volume_m3

    weight_ratio = (proj_weight / bay.max_weight_tons) * 100.0
    vol_ratio = (proj_volume / bay.max_volume_m3) * 100.0
    util = max(weight_ratio, vol_ratio)

    if 80.0 <= util <= 95.0:
        score = 100.0
        label = f"Optimal packing ({round(util, 1)}% projected capacity)"
    elif 65.0 <= util < 80.0:
        score = 85.0
        label = f"Good packing ({round(util, 1)}% projected capacity)"
    elif 45.0 <= util < 65.0:
        score = 70.0
        label = f"Moderate packing ({round(util, 1)}% projected capacity)"
    elif util > 95.0:
        score = 75.0
        label = f"High density / Near full ({round(util, 1)}% projected capacity)"
    else:
        score = 55.0
        label = f"Lightly loaded ({round(util, 1)}% projected capacity)"

    if not bay.is_empty and bay.dominant_grade == batch.grade and util > 80.0:
        score = min(100.0, score + 15.0)
        label += " [Consolidation bonus +15]"

    return score, label


def evaluate_bay_score(
    bay: Bay,
    batch: ScrapBatch,
    furnaces: List[Furnace],
    demand_profile: FurnaceDemandProfile,
    weights: Optional[dict] = None
) -> ScoreBreakdown:
    """
    Calculates the 5-factor scoring for an eligible bay and returns full breakdown and explanation.
    """
    w = weights or DEFAULT_WEIGHTS

    # 1. Furnace demand proximity
    s_furnace, exp_furnace = score_furnace_demand(bay, batch, furnaces, demand_profile)

    # 2. Retrieval accessibility
    s_retrieval, target_slot, blocking_count, exp_retrieval = score_retrieval_accessibility(bay, batch)

    # 3. FIFO & Aging priority
    s_fifo, exp_fifo = score_fifo_priority(bay, batch, target_slot)

    # 4. Grade consolidation
    s_consol, exp_consol = score_grade_consolidation(bay, batch)

    # 5. Space utilization
    s_util, exp_util = score_space_utilization(bay, batch)

    # Weighted composite total
    total = (
        w["furnace_demand"] * s_furnace +
        w["retrieval_access"] * s_retrieval +
        w["fifo_priority"] * s_fifo +
        w["grade_consolidation"] * s_consol +
        w["space_utilization"] * s_util
    )
    total_score = round(total, 1)

    # Human-readable explanation
    explanation = (
        f"Score {total_score}/100. "
        f"Retrieval: Slot {target_slot} ({blocking_count} blocking batches; {exp_retrieval}). "
        f"Demand: {exp_furnace}. "
        f"FIFO: {exp_fifo}. "
        f"Consolidation: {exp_consol}. "
        f"Capacity: {exp_util}."
    )

    return ScoreBreakdown(
        furnace_demand_score=s_furnace,
        retrieval_access_score=s_retrieval,
        fifo_priority_score=s_fifo,
        grade_consolidation_score=s_consol,
        space_utilization_score=s_util,
        total_score=total_score,
        target_slot_index=target_slot,
        blocking_batches_count=blocking_count,
        explanation=explanation,
    )
