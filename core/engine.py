from pathlib import Path
from typing import List, Dict, Optional, Tuple, Union
from problem2.core.models import (
    Bay,
    ScrapBatch,
    YardState,
    PlacementRecommendation,
    PlacementResult,
    ScoreBreakdown,
)
from problem2.core.constraints import evaluate_hard_constraints
from problem2.core.scorer import evaluate_bay_score
from problem2.core.presets import get_default_yard_state
from problem2.core.bay_selector import get_bay_fill_ratio

DEFAULT_STATE_FILE = Path(__file__).resolve().parent.parent / "data" / "yard_state.json"


class ScrapPlacementEngine:
    """
    Main Placement Optimization Engine for Problem 2.
    Implements:
    Stage 1: Hard Constraints Filter (Compatible, Capacity, Storage Req, Accessibility)
    Stage 2: 5-Factor Scoring (Furnace Demand/Proximity, Retrieval Access, FIFO/Priority, Grade Consolidation, Space Utilization)
    Persistent: Auto-saves yard state to JSON so placements are remembered across restarts.
    """

    def __init__(
        self,
        yard_state: Optional[YardState] = None,
        prepopulate: bool = False,
        state_file: Optional[Union[Path, str]] = DEFAULT_STATE_FILE,
        strict_fill_first: bool = True,
    ):
        # Strict fill-first: an active bay already holding exactly this grade (and not
        # being drained by the furnaces) is always recommended before any other bay.
        self.strict_fill_first = strict_fill_first
        self.state_file: Optional[Path] = Path(state_file) if state_file else None

        if yard_state:
            self.yard_state = yard_state
        elif self.state_file and self.state_file.exists():
            try:
                self.load_state()
            except Exception:
                self.yard_state = get_default_yard_state(prepopulate=prepopulate)
                self.save_state()
        else:
            self.yard_state = get_default_yard_state(prepopulate=prepopulate)
            if self.state_file:
                self.save_state()

    def save_state(self):
        """Persists current yard state to disk."""
        if self.state_file:
            try:
                self.state_file.parent.mkdir(parents=True, exist_ok=True)
                self.state_file.write_text(self.yard_state.model_dump_json(indent=2))
            except Exception as e:
                print(f"[Warning] Could not persist yard state to {self.state_file}: {e}")

    def load_state(self):
        """Loads yard state from disk."""
        if self.state_file and self.state_file.exists():
            data = self.state_file.read_text()
            self.yard_state = YardState.model_validate_json(data)

    def get_bay(self, bay_id: str) -> Optional[Bay]:
        for b in self.yard_state.bays:
            if b.bay_id == bay_id:
                return b
        return None

    def recommend(self, batch: ScrapBatch, custom_weights: Optional[dict] = None) -> PlacementResult:
        """
        Executes the two-stage placement recommendation for an incoming scrap batch.
        """
        valid_recs: List[PlacementRecommendation] = []
        rejected: List[Dict[str, str]] = []

        # Stage 1: Hard Constraints Filter
        for bay in self.yard_state.bays:
            constraint_res = evaluate_hard_constraints(bay, batch)
            
            if not constraint_res.is_valid:
                rejected.append({
                    "bay_id": bay.bay_id,
                    "name": bay.name,
                    "reasons": "; ".join(constraint_res.rejection_reasons),
                })
                continue

            # Stage 2: 5-Factor Scoring on all valid bays
            breakdown: ScoreBreakdown = evaluate_bay_score(
                bay=bay,
                batch=batch,
                furnaces=self.yard_state.furnaces,
                demand_profile=self.yard_state.demand_profile,
                weights=custom_weights,
            )

            rec = PlacementRecommendation(
                rank=0,  # assigned after sort
                bay_id=bay.bay_id,
                bay_name=bay.name,
                zone=bay.zone,
                total_score=breakdown.total_score,
                breakdown=breakdown,
                constraint_status=constraint_res,
            )
            valid_recs.append(rec)

        if self.strict_fill_first:
            self._apply_fill_first_tiers(batch, valid_recs)
        else:
            valid_recs.sort(key=lambda x: x.total_score, reverse=True)

        # Assign ranks
        for idx, rec in enumerate(valid_recs):
            rec.rank = idx + 1

        return PlacementResult(
            batch=batch,
            valid_bays_count=len(valid_recs),
            total_bays_count=len(self.yard_state.bays),
            recommendations=valid_recs,
            rejected_bays=rejected,
        )

    def _apply_fill_first_tiers(self, batch: ScrapBatch, recs: List[PlacementRecommendation]) -> None:
        """
        Orders recommendations in three tiers, then by score within a tier:
          0. Active pile of exactly this grade (not draining): fill it completely first,
             fullest bay first.
          1. Empty bays and other compatible bays.
          2. Bays the furnaces are draining: they are emptied before taking new scrap,
             so they are only used when nothing else is valid.
        """
        def tier(rec: PlacementRecommendation) -> Tuple[int, float]:
            bay = self.get_bay(rec.bay_id)
            if bay.is_draining and not bay.is_empty:
                rec.tier_reason = "Being drained by furnace pulls: new scrap goes elsewhere unless no other bay is valid"
                return 2, 0.0
            if not bay.is_empty and bay.grades == {batch.grade}:
                rec.fill_first_lock = True
                rec.tier_reason = (
                    f"Fill-first lock: active {batch.grade} pile at "
                    f"{round(get_bay_fill_ratio(bay) * 100)}% must be filled before opening another bay"
                )
                return 0, -get_bay_fill_ratio(bay)
            return 1, 0.0

        tiers = {rec.bay_id: tier(rec) for rec in recs}
        recs.sort(key=lambda r: (tiers[r.bay_id][0], tiers[r.bay_id][1], -r.total_score))

    def withdraw(self, bay_id: str, slot_index: int, tons: float) -> Tuple[float, Optional[ScrapBatch]]:
        """
        Removes up to `tons` from the batch in a slot (one crane lift from the pile).
        Volume is reduced proportionally; the slot empties when the batch is used up.
        Marks the bay as draining until it is empty.
        Returns (tonnes actually taken, snapshot of the batch before the lift).
        """
        bay = self.get_bay(bay_id)
        if not bay:
            return 0.0, None
        slot = next((s for s in bay.slots if s.slot_index == slot_index), None)
        if slot is None or slot.batch is None:
            return 0.0, None

        batch = slot.batch
        before = batch.model_copy()
        taken = min(tons, batch.weight_tons)
        remaining = batch.weight_tons - taken
        if remaining <= 0.01:
            slot.batch = None
            taken = before.weight_tons
        else:
            ratio = remaining / batch.weight_tons
            slot.batch = batch.model_copy(update={
                "weight_tons": round(remaining, 3),
                "volume_m3": round(batch.volume_m3 * ratio, 3),
            })

        bay.is_draining = not bay.is_empty
        self.save_state()
        return round(taken, 3), before

    def commit_placement(self, batch: ScrapBatch, bay_id: str) -> Tuple[bool, str]:
        """
        Commits placing the scrap batch into the specified bay.
        Finds the first available slot and updates the bay.
        """
        bay = self.get_bay(bay_id)
        if not bay:
            return False, f"Bay {bay_id} not found."

        # Verify hard constraints one final time before commit
        c_res = evaluate_hard_constraints(bay, batch)
        if not c_res.is_valid:
            return False, f"Placement rejected by hard constraints: {'; '.join(c_res.rejection_reasons)}"

        # Find best available slot
        for slot in bay.slots:
            if slot.is_empty:
                slot.batch = batch
                self.save_state()
                return True, f"Successfully placed {batch.grade} ({batch.weight_tons}t) into {bay.name} at Slot {slot.slot_index}"

        return False, f"Bay {bay.name} has no available slots."

    def clear_yard(self):
        """Clears all batches from all slots in all bays so every bay is 100% empty."""
        for bay in self.yard_state.bays:
            for slot in bay.slots:
                slot.batch = None
            bay.is_draining = False
        self.save_state()

    def reset_yard(self, prepopulate: bool = False):
        """Resets yard to initial state. By default (prepopulate=False), all bays are empty."""
        self.yard_state = get_default_yard_state(prepopulate=prepopulate)
        self.save_state()
