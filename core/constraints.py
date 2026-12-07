from typing import List, Tuple
from problem2.core.models import ScrapBatch, Bay, MetalCategory, StorageType, ConstraintResult


# Compatibility rules between metal categories
# Key: (Category A, Category B) -> True if allowed to share the same storage bay
COMPATIBILITY_RULES = {
    # Ferrous Carbon only shares with Ferrous Carbon
    (MetalCategory.FERROUS_CARBON, MetalCategory.FERROUS_CARBON): True,
    (MetalCategory.FERROUS_CARBON, MetalCategory.FERROUS_ALLOY): True,
    (MetalCategory.FERROUS_ALLOY, MetalCategory.FERROUS_CARBON): True,
    (MetalCategory.FERROUS_ALLOY, MetalCategory.FERROUS_ALLOY): True,

    # Stainless steel must be segregated from carbon steel (its Cr/Ni would put MS billets off spec)
    (MetalCategory.STAINLESS_STEEL, MetalCategory.STAINLESS_STEEL): True,

    # Sponge iron / DRI only with DRI (kept dry, consumed in bulk)
    (MetalCategory.DRI, MetalCategory.DRI): True,

    # Cast iron is segregated
    (MetalCategory.CAST_IRON, MetalCategory.CAST_IRON): True,

    # Non-ferrous metals must NEVER mix with ferrous or each other
    (MetalCategory.NON_FERROUS_ALUMINUM, MetalCategory.NON_FERROUS_ALUMINUM): True,
    (MetalCategory.NON_FERROUS_COPPER, MetalCategory.NON_FERROUS_COPPER): True,
}


def check_compatibility(bay: Bay, batch: ScrapBatch) -> Tuple[bool, str]:
    """Check if the incoming batch is chemically and categorically compatible with bay's existing scrap and zone."""
    # Check bay zone restriction first
    if bay.allowed_categories and batch.metal_category not in bay.allowed_categories:
        allowed_names = [c.value for c in bay.allowed_categories]
        return False, f"Zone segregation: {bay.name} in {bay.zone} only permits {allowed_names}, rejected incoming {batch.metal_category.value}"

    if bay.allowed_grades and batch.grade not in bay.allowed_grades:
        return False, f"Dedicated bay: {bay.name} only takes {bay.allowed_grades}, rejected incoming {batch.grade}"

    if bay.is_empty:
        return True, ""

    existing_cat = bay.dominant_category
    if not existing_cat:
        return True, ""

    is_compat = COMPATIBILITY_RULES.get((existing_cat, batch.metal_category), False)
    if not is_compat:
        return False, f"Incompatible metal: Bay contains {existing_cat.value}, batch is {batch.metal_category.value} (Cross-contamination hazard)"

    return True, ""


def check_capacity(bay: Bay, batch: ScrapBatch) -> Tuple[bool, str]:
    """Check if bay has enough weight, volume, and slot depth for the batch."""
    # Check weight
    projected_weight = bay.current_weight_tons + batch.weight_tons
    if projected_weight > bay.max_weight_tons:
        excess = round(projected_weight - bay.max_weight_tons, 2)
        return False, f"Weight capacity exceeded: Needs {batch.weight_tons}t, only {round(bay.max_weight_tons - bay.current_weight_tons, 2)}t available (exceeds by {excess}t)"

    # Check volume
    projected_volume = bay.current_volume_m3 + batch.volume_m3
    if projected_volume > bay.max_volume_m3:
        excess = round(projected_volume - bay.max_volume_m3, 2)
        return False, f"Volume capacity exceeded: Needs {batch.volume_m3}m³, only {round(bay.max_volume_m3 - bay.current_volume_m3, 2)}m³ available (exceeds by {excess}m³)"

    # Check slot depth
    if len(bay.available_slots) == 0:
        return False, f"Stack depth full: All {bay.max_slots} slots in this bay are occupied"

    return True, ""


def check_storage_requirement(bay: Bay, batch: ScrapBatch) -> Tuple[bool, str]:
    """Check if bay satisfies special environmental storage requirements (e.g., covered shed)."""
    if batch.storage_required == StorageType.COVERED_SHED and bay.storage_type != StorageType.COVERED_SHED:
        return False, "Storage mismatch: Batch requires COVERED_SHED (moisture/oxidation/oil protection), but bay is OPEN_YARD"

    return True, ""


def check_accessibility(bay: Bay) -> Tuple[bool, str]:
    """Check if bay is physically accessible to cranes, forklifts, and transport trucks."""
    if not bay.is_aisle_accessible:
        return False, "Bay physically inaccessible: Aisle or bay entrance is blocked/under maintenance"

    return True, ""


def evaluate_hard_constraints(bay: Bay, batch: ScrapBatch) -> ConstraintResult:
    """
    Evaluates all 4 Hard Constraints:
    1. Compatible?
    2. Capacity?
    3. Storage requirement?
    4. Accessibility?
    
    Returns ConstraintResult with pass/fail and specific rejection reasons.
    """
    reasons: List[str] = []

    compat_ok, compat_msg = check_compatibility(bay, batch)
    if not compat_ok:
        reasons.append(compat_msg)

    cap_ok, cap_msg = check_capacity(bay, batch)
    if not cap_ok:
        reasons.append(cap_msg)

    storage_ok, storage_msg = check_storage_requirement(bay, batch)
    if not storage_ok:
        reasons.append(storage_msg)

    access_ok, access_msg = check_accessibility(bay)
    if not access_ok:
        reasons.append(access_msg)

    is_all_valid = compat_ok and cap_ok and storage_ok and access_ok

    return ConstraintResult(
        is_valid=is_all_valid,
        compatible=compat_ok,
        capacity_ok=cap_ok,
        storage_req_ok=storage_ok,
        accessibility_ok=access_ok,
        rejection_reasons=reasons,
    )
