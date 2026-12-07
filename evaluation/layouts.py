"""
Yard layout variants for before/after evaluation.

`apply_layout(yard, changes)` turns the current layout (core/presets.py) into
the original layout plus only the named changes, so each change can be
measured alone (ablation):

- Adopted (in the current layout): `bulk_dri`, `split_quarantine`.
- Evaluated and rejected (not in the current layout): `dedicated_d_zone`.

Only for throwaway evaluation engines.
"""

from typing import Iterable, Optional

from problem2.core.models import MetalCategory, Slot, YardState

LAYOUT_CHANGES = {
    "bulk_dri": "Sponge iron stored as bulk piles (10 lots, no blocking, oldest lot first) instead of 3 slots",
    "split_quarantine": "Copper and stainless in separate quarantine bays (new BAY-C3)",
    "dedicated_d_zone": "D-1 only cast/pig iron, D-2 only turnings (steel scrap no longer uses Zone D)",
}
CURRENT_CHANGES = ("bulk_dri", "split_quarantine")


def apply_layout(yard: YardState, changes: Optional[Iterable[str]] = None) -> YardState:
    """changes=None keeps the current layout; an empty list gives the original layout."""
    if changes is None:
        return yard
    keep = set(changes)
    unknown = keep - set(LAYOUT_CHANGES)
    if unknown:
        raise ValueError(f"unknown layout changes: {sorted(unknown)}")
    bays = {b.bay_id: b for b in yard.bays}

    if "bulk_dri" not in keep:
        for bid in ("BAY-B1", "BAY-B2"):
            bay = bays[bid]
            bay.bulk_pile = False
            bay.max_slots = 3
            bay.slots = [Slot(slot_index=i) for i in range(3)]
    if "split_quarantine" not in keep:
        yard.bays = [b for b in yard.bays if b.bay_id != "BAY-C3"]
        bays["BAY-C1"].allowed_categories = [MetalCategory.NON_FERROUS_COPPER, MetalCategory.STAINLESS_STEEL]
    if "dedicated_d_zone" in keep:
        bays["BAY-D1"].allowed_categories = [MetalCategory.CAST_IRON]
        bays["BAY-D2"].allowed_categories = [MetalCategory.FERROUS_CARBON]
        bays["BAY-D2"].allowed_grades = ["TURNINGS_OILY"]
    return yard
