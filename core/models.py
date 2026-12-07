from __future__ import annotations
from enum import Enum
from typing import List, Optional, Dict, Tuple
from pydantic import BaseModel, Field


class MetalCategory(str, Enum):
    FERROUS_CARBON = "FERROUS_CARBON"          # MS scrap: HMS-1/2, Melting, Punching, End Cut, Structure, Turnings
    FERROUS_ALLOY = "FERROUS_ALLOY"            # e.g., Chrome-Moly, High Manganese Steel
    DRI = "DRI"                                # Sponge iron / direct reduced iron (must be kept dry)
    STAINLESS_STEEL = "STAINLESS_STEEL"        # Picked out of incoming loads; quarantined, never charged
    CAST_IRON = "CAST_IRON"                    # Cast iron scrap and pig iron (carbon units)
    NON_FERROUS_ALUMINUM = "NON_FERROUS_ALU"   # Quarantined, never charged
    NON_FERROUS_COPPER = "NON_FERROUS_COPPER"  # Quarantined, never charged


class StorageType(str, Enum):
    OPEN_YARD = "OPEN_YARD"
    COVERED_SHED = "COVERED_SHED"


class PriorityLevel(str, Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    URGENT = "URGENT"

    @property
    def weight_rank(self) -> int:
        ranks = {"LOW": 1, "MEDIUM": 2, "HIGH": 3, "URGENT": 4}
        return ranks.get(self.value, 1)


class ScrapBatch(BaseModel):
    batch_id: str = Field(..., description="Unique batch identifier (e.g., BATCH-101)")
    metal_category: MetalCategory = Field(..., description="High-level metal classification")
    grade: str = Field(..., description="Specific commercial grade (e.g., HMS-1, PUNCHING, SPONGE_IRON)")
    weight_tons: float = Field(..., gt=0, description="Weight in metric tonnes")
    volume_m3: float = Field(..., gt=0, description="Volume in cubic meters")
    storage_required: StorageType = Field(default=StorageType.OPEN_YARD, description="Open yard or covered shed")
    production_priority: PriorityLevel = Field(default=PriorityLevel.MEDIUM, description="Production/retrieval priority")
    arrival_timestamp: str = Field(default="2026-09-05T08:00:00Z", description="Arrival ISO timestamp")
    storage_duration_hours: float = Field(default=0.0, ge=0, description="Hours stored in yard (0 for incoming)")
    required_by_hours: Optional[float] = Field(default=None, description="Hours until needed at furnace (if known)")
    is_reserved: bool = Field(default=False, description="Whether reserved for a specific planned heat")
    # Set by gate grading (vision/grading.py); used by the recipe optimizer instead of grade averages.
    grade_confidence: Optional[float] = Field(default=None, ge=0, le=1)
    estimated_chemistry: Optional[Dict[str, float]] = Field(default=None, description="Element -> wt%")
    estimated_yield: Optional[float] = Field(default=None, gt=0, le=1)
    chemistry_source: Optional[str] = None


class Slot(BaseModel):
    slot_index: int = Field(..., description="0 = Front (immediate access), 1 = Middle, 2 = Rear")
    batch: Optional[ScrapBatch] = None

    @property
    def is_empty(self) -> bool:
        return self.batch is None


class Bay(BaseModel):
    bay_id: str = Field(..., description="Unique bay code (e.g., BAY-A1)")
    name: str = Field(..., description="Human-readable bay name")
    zone: str = Field(..., description="Zone name, e.g. Zone A (Heavy Ferrous)")
    storage_type: StorageType = Field(default=StorageType.OPEN_YARD)
    coordinates: Tuple[float, float] = Field(..., description="(x, y) coordinates in meters in yard grid")
    max_weight_tons: float = Field(..., gt=0)
    max_volume_m3: float = Field(..., gt=0)
    allowed_categories: Optional[List[MetalCategory]] = Field(default=None, description="Permitted metal families in this bay")
    allowed_grades: Optional[List[str]] = Field(default=None, description="If set, only these grades (dedicated bay)")
    bulk_pile: bool = Field(
        default=False,
        description="Bulk heap (e.g. sponge iron): loads are tipped onto one pile, any lot can be grabbed "
                    "without moving others, and the oldest material is taken first",
    )
    is_aisle_accessible: bool = Field(default=True, description="False if equipment access is blocked")
    max_slots: int = Field(default=3, description="Depth capacity (e.g., 3 stacked/tandem positions; lots on a bulk pile)")
    slots: List[Slot] = Field(default_factory=list)
    is_draining: bool = Field(
        default=False,
        description="True once furnaces start consuming this bay; it is emptied before receiving new scrap",
    )

    @property
    def current_weight_tons(self) -> float:
        return sum(s.batch.weight_tons for s in self.slots if s.batch)

    @property
    def current_volume_m3(self) -> float:
        return sum(s.batch.volume_m3 for s in self.slots if s.batch)

    @property
    def is_empty(self) -> bool:
        return all(s.is_empty for s in self.slots)

    @property
    def batches(self) -> List[ScrapBatch]:
        return [s.batch for s in self.slots if s.batch]

    @property
    def dominant_category(self) -> Optional[MetalCategory]:
        b = self.batches
        return b[0].metal_category if b else None

    @property
    def grades(self) -> set:
        return {b.grade for b in self.batches}

    @property
    def dominant_grade(self) -> Optional[str]:
        b = self.batches
        return b[0].grade if b else None

    @property
    def available_slots(self) -> List[int]:
        return [s.slot_index for s in self.slots if s.is_empty]

    @property
    def oldest_batch_age_hours(self) -> float:
        ages = [b.storage_duration_hours for b in self.batches]
        return max(ages) if ages else 0.0

    def oldest_age_of_grade(self, grade: str) -> float:
        ages = [b.storage_duration_hours for b in self.batches if b.grade == grade]
        return max(ages) if ages else 0.0

    def blocking_count(self, slot_index: int) -> int:
        """Batches a crane must move to reach the slot (0 on a bulk pile)."""
        if self.bulk_pile:
            return 0
        return sum(1 for s in self.slots if s.slot_index < slot_index and s.batch is not None)

    @property
    def max_priority_level(self) -> int:
        priorities = [b.production_priority.weight_rank for b in self.batches]
        return max(priorities) if priorities else 0


class Furnace(BaseModel):
    furnace_id: str = Field(..., description="F1, F2, F3, F4")
    name: str = Field(..., description="Furnace 1, etc.")
    coordinates: Tuple[float, float] = Field(..., description="(x, y) coords in meters")
    active_status: str = Field(default="OPERATIONAL", description="OPERATIONAL, CHARGING, TAPPING, MAINTENANCE")


class FurnaceDemandLevel(str, Enum):
    NONE = "NONE"       # 0.0
    LOW = "LOW"         # 0.25
    MEDIUM = "MEDIUM"   # 0.60
    HIGH = "HIGH"       # 1.00

    @property
    def score_weight(self) -> float:
        mapping = {"NONE": 0.0, "LOW": 0.25, "MEDIUM": 0.60, "HIGH": 1.0}
        return mapping.get(self.value, 0.0)


class FurnaceDemandProfile(BaseModel):
    """Expected demand for each furnace by scrap grade or metal category."""
    demands: Dict[str, Dict[str, FurnaceDemandLevel]] = Field(
        default_factory=dict,
        description="grade_or_category -> {F1: HIGH, F2: LOW, ...}"
    )

    def get_demand_weight(self, grade: str, metal_cat: str, furnace_id: str) -> float:
        # Check specific grade first
        if grade in self.demands and furnace_id in self.demands[grade]:
            return self.demands[grade][furnace_id].score_weight
        # Check general category next
        if metal_cat in self.demands and furnace_id in self.demands[metal_cat]:
            return self.demands[metal_cat][furnace_id].score_weight
        # Default baseline demand
        return 0.5


class ConstraintResult(BaseModel):
    is_valid: bool
    compatible: bool = True
    capacity_ok: bool = True
    storage_req_ok: bool = True
    accessibility_ok: bool = True
    rejection_reasons: List[str] = Field(default_factory=list)


class ScoreBreakdown(BaseModel):
    furnace_demand_score: float = Field(..., ge=0, le=100)
    retrieval_access_score: float = Field(..., ge=0, le=100)
    fifo_priority_score: float = Field(..., ge=0, le=100)
    grade_consolidation_score: float = Field(..., ge=0, le=100)
    space_utilization_score: float = Field(..., ge=0, le=100)
    total_score: float = Field(..., ge=0, le=100)
    target_slot_index: int
    blocking_batches_count: int
    explanation: str


class PlacementRecommendation(BaseModel):
    rank: int
    bay_id: str
    bay_name: str
    zone: str
    total_score: float
    fill_first_lock: bool = Field(
        default=False,
        description="True if this bay is an active same-grade pile that must be filled before opening another bay",
    )
    tier_reason: str = ""
    breakdown: ScoreBreakdown
    constraint_status: ConstraintResult


class PlacementResult(BaseModel):
    batch: ScrapBatch
    valid_bays_count: int
    total_bays_count: int
    recommendations: List[PlacementRecommendation]
    rejected_bays: List[Dict[str, str]] = Field(default_factory=list)


class YardState(BaseModel):
    bays: List[Bay]
    furnaces: List[Furnace]
    inbound_gate: Tuple[float, float] = (0.0, 50.0)
    demand_profile: FurnaceDemandProfile = Field(default_factory=FurnaceDemandProfile)
