from typing import List, Dict
from problem2.core.furnace_specs import FURNACE_PROFILES, SCRAP_GRADES
from problem2.core.models import (
    Bay,
    Slot,
    ScrapBatch,
    Furnace,
    FurnaceDemandProfile,
    FurnaceDemandLevel,
    MetalCategory,
    StorageType,
    PriorityLevel,
    YardState,
)


def get_default_furnaces() -> List[Furnace]:
    """The 4 induction furnaces of the melt shop (2 x 25 t, 2 x 30 t; each taps 5-8 times daily)."""
    return [
        Furnace(furnace_id="F1", name="IF-1 (25 t, Fe500D billets)", coordinates=(25.0, 15.0), active_status="OPERATIONAL"),
        Furnace(furnace_id="F2", name="IF-2 (25 t, Fe500D billets)", coordinates=(25.0, 85.0), active_status="OPERATIONAL"),
        Furnace(furnace_id="F3", name="IF-3 (30 t, Fe550D billets)", coordinates=(85.0, 15.0), active_status="CHARGING"),
        Furnace(furnace_id="F4", name="IF-4 (30 t, Fe550D billets)", coordinates=(85.0, 85.0), active_status="OPERATIONAL"),
    ]


def _demand_level(share: float) -> FurnaceDemandLevel:
    if share >= 0.5:
        return FurnaceDemandLevel.HIGH
    if share >= 0.25:
        return FurnaceDemandLevel.MEDIUM
    if share > 0:
        return FurnaceDemandLevel.LOW
    return FurnaceDemandLevel.NONE


def get_default_demand_profile() -> FurnaceDemandProfile:
    """Expected demand per furnace for each grade, derived from the furnace charge-mix limits
    in furnace_specs.py (max share >= 50% HIGH, >= 25% MEDIUM, > 0 LOW, not allowed NONE)."""
    return FurnaceDemandProfile(
        demands={
            grade: {
                fid: _demand_level(profile.allowed_grades.get(grade, 0.0) if spec.chargeable else 0.0)
                for fid, profile in FURNACE_PROFILES.items()
            }
            for grade, spec in SCRAP_GRADES.items()
        }
    )


def _slots(*batches) -> List[Slot]:
    return [Slot(slot_index=i, batch=b) for i, b in enumerate(batches)]


def get_default_bays(prepopulate: bool = False) -> List[Bay]:
    """
    Standard yard configuration for an induction-furnace billet melt shop:
    - Zone A: steel scrap (open yard), A-4 blocked for crane-track maintenance.
    - Zone B: sponge iron / DRI bulk piles (covered sheds: DRI re-oxidises and picks up water).
    - Zone C: quarantine for copper, aluminium and stainless picked out of incoming loads (never charged),
      one bay each so one pick-out can't lock out another.
    - Zone D: cast/pig iron and overflow steel scrap (D-1), covered shed for oily turnings (D-2).
    Layout changes are backed by evaluation/placement_eval.py (see evaluation/README.md).
    By default (prepopulate=False), all bays start completely empty.
    """
    batch_old_hms1 = ScrapBatch(
        batch_id="BATCH-PRE-01",
        metal_category=MetalCategory.FERROUS_CARBON,
        grade="HMS-1",
        weight_tons=35.0,
        volume_m3=28.0,
        storage_required=StorageType.OPEN_YARD,
        production_priority=PriorityLevel.HIGH,
        arrival_timestamp="2026-08-29T08:00:00Z",
        storage_duration_hours=168.0,  # 7 days old (Aged FIFO batch!)
        is_reserved=True,
    )
    batch_med_hms1 = ScrapBatch(
        batch_id="BATCH-PRE-02",
        metal_category=MetalCategory.FERROUS_CARBON,
        grade="HMS-1",
        weight_tons=25.0,
        volume_m3=20.0,
        storage_required=StorageType.OPEN_YARD,
        production_priority=PriorityLevel.MEDIUM,
        arrival_timestamp="2026-09-03T10:00:00Z",
        storage_duration_hours=48.0,
    )
    batch_dri = ScrapBatch(
        batch_id="BATCH-PRE-03",
        metal_category=MetalCategory.DRI,
        grade="SPONGE_IRON",
        weight_tons=40.0,
        volume_m3=24.0,
        storage_required=StorageType.COVERED_SHED,
        production_priority=PriorityLevel.HIGH,
        arrival_timestamp="2026-09-05T07:00:00Z",
        storage_duration_hours=2.0,
    )
    batch_cu_pickout = ScrapBatch(
        batch_id="BATCH-PRE-04",
        metal_category=MetalCategory.NON_FERROUS_COPPER,
        grade="CU_BERRY",
        weight_tons=2.0,
        volume_m3=1.5,
        storage_required=StorageType.COVERED_SHED,
        production_priority=PriorityLevel.LOW,
        arrival_timestamp="2026-09-01T14:00:00Z",
        storage_duration_hours=90.0,
    )
    pre = (lambda b: b) if prepopulate else (lambda b: None)
    steel = [MetalCategory.FERROUS_CARBON, MetalCategory.FERROUS_ALLOY]
    pile_lots = 10  # sponge iron loads a bulk pile can hold (tonnage/volume limits still apply)

    return [
        # ZONE A: Steel scrap (near IF-2 and IF-3)
        Bay(
            bay_id="BAY-A1", name="Bay A-1 (HMS / Melting)", zone="Zone A (Steel Scrap)",
            storage_type=StorageType.OPEN_YARD, coordinates=(30.0, 75.0),  # Close to F2 (25, 85)
            max_weight_tons=100.0, max_volume_m3=80.0, allowed_categories=steel,
            slots=_slots(None, pre(batch_med_hms1), None),
        ),
        Bay(
            bay_id="BAY-A2", name="Bay A-2 (HMS - Aged Reserve)", zone="Zone A (Steel Scrap)",
            storage_type=StorageType.OPEN_YARD, coordinates=(35.0, 85.0),  # Very close to F2
            max_weight_tons=120.0, max_volume_m3=95.0, allowed_categories=steel,
            slots=_slots(None, None, pre(batch_old_hms1)),
        ),
        Bay(
            bay_id="BAY-A3", name="Bay A-3 (Clean Scrap: Punching / End Cut)", zone="Zone A (Steel Scrap)",
            storage_type=StorageType.OPEN_YARD, coordinates=(75.0, 25.0),  # Close to F3 (85, 15)
            max_weight_tons=100.0, max_volume_m3=80.0, allowed_categories=steel,
            slots=_slots(None, None, None),
        ),
        Bay(
            bay_id="BAY-A4", name="Bay A-4 (Maintenance Hold)", zone="Zone A (Steel Scrap)",
            storage_type=StorageType.OPEN_YARD, coordinates=(80.0, 35.0),
            max_weight_tons=80.0, max_volume_m3=60.0, allowed_categories=steel,
            is_aisle_accessible=False,  # Under crane track maintenance! Hard constraint test
            slots=_slots(None, None, None),
        ),

        # ZONE B: Sponge iron / DRI bulk piles (covered, near IF-1). Biggest single input (~50% of the charge).
        Bay(
            bay_id="BAY-B1", name="Bay B-1 (Sponge Iron Pile)", zone="Zone B (Sponge Iron / DRI)",
            storage_type=StorageType.COVERED_SHED, coordinates=(30.0, 25.0),  # Very close to F1 (25, 15)
            max_weight_tons=150.0, max_volume_m3=95.0, allowed_categories=[MetalCategory.DRI],
            bulk_pile=True, max_slots=pile_lots, slots=_slots(pre(batch_dri), *[None] * (pile_lots - 1)),
        ),
        Bay(
            bay_id="BAY-B2", name="Bay B-2 (Sponge Iron Reserve Pile)", zone="Zone B (Sponge Iron / DRI)",
            storage_type=StorageType.COVERED_SHED, coordinates=(35.0, 35.0),
            max_weight_tons=150.0, max_volume_m3=95.0, allowed_categories=[MetalCategory.DRI],
            bulk_pile=True, max_slots=pile_lots, slots=_slots(*[None] * pile_lots),
        ),

        # ZONE C: Quarantine for pick-outs (strictly segregated, never charged)
        Bay(
            bay_id="BAY-C1", name="Bay C-1 (Copper Quarantine)", zone="Zone C (Quarantine)",
            storage_type=StorageType.COVERED_SHED, coordinates=(50.0, 50.0),  # Central buffer
            max_weight_tons=50.0, max_volume_m3=35.0, allowed_categories=[MetalCategory.NON_FERROUS_COPPER],
            slots=_slots(pre(batch_cu_pickout), None, None),
        ),
        Bay(
            bay_id="BAY-C3", name="Bay C-3 (Stainless Quarantine)", zone="Zone C (Quarantine)",
            storage_type=StorageType.COVERED_SHED, coordinates=(50.0, 40.0),
            max_weight_tons=40.0, max_volume_m3=30.0, allowed_categories=[MetalCategory.STAINLESS_STEEL],
            slots=_slots(None, None, None),
        ),
        Bay(
            bay_id="BAY-C2", name="Bay C-2 (Aluminium Quarantine)", zone="Zone C (Quarantine)",
            storage_type=StorageType.OPEN_YARD, coordinates=(55.0, 60.0),
            max_weight_tons=50.0, max_volume_m3=50.0, allowed_categories=[MetalCategory.NON_FERROUS_ALUMINUM],
            slots=_slots(None, None, None),
        ),

        # ZONE D: Carbon units and turnings (near IF-4)
        # Dedicating D-1 to cast/pig iron and D-2 to turnings was evaluated and rejected: steel scrap
        # loses the overflow space and twice as many heats run short (evaluation/README.md).
        Bay(
            bay_id="BAY-D1", name="Bay D-1 (Cast Iron / Pig Iron)", zone="Zone D (Cast & Pig Iron)",
            storage_type=StorageType.OPEN_YARD, coordinates=(75.0, 75.0),  # Close to F4 (85, 85)
            max_weight_tons=120.0, max_volume_m3=80.0,
            allowed_categories=[MetalCategory.CAST_IRON, MetalCategory.FERROUS_CARBON],
            slots=_slots(None, None, None),
        ),
        Bay(
            bay_id="BAY-D2", name="Bay D-2 (Covered Turnings Shed)", zone="Zone D (Cast & Pig Iron)",
            storage_type=StorageType.COVERED_SHED, coordinates=(70.0, 85.0),  # Covered for oily turnings
            max_weight_tons=70.0, max_volume_m3=60.0,
            allowed_categories=[MetalCategory.FERROUS_CARBON, MetalCategory.CAST_IRON],
            slots=_slots(None, None, None),
        ),
    ]


def get_default_yard_state(prepopulate: bool = False) -> YardState:
    """Constructs the yard state. By default, all bays start completely empty (prepopulate=False)."""
    return YardState(
        bays=get_default_bays(prepopulate=prepopulate),
        furnaces=get_default_furnaces(),
        inbound_gate=(0.0, 50.0),
        demand_profile=get_default_demand_profile(),
    )


def get_empty_yard_state() -> YardState:
    """Constructs a yard state where all bays and slots are 100% empty."""
    return get_default_yard_state(prepopulate=False)


def get_benchmark_yard_state() -> YardState:
    """Constructs the benchmark yard state with 4 pre-existing demo batches."""
    return get_default_yard_state(prepopulate=True)


# Sample realistic incoming loads for interactive demo & tests
SAMPLE_PRESET_BATCHES: Dict[str, dict] = {
    "hms1_standard": {
        "batch_id": "IN-HMS1-401",
        "metal_category": "FERROUS_CARBON",
        "grade": "HMS-1",
        "weight_tons": 28.0,
        "volume_m3": 22.0,
        "storage_required": "OPEN_YARD",
        "production_priority": "MEDIUM",
        "description": "Standard truckload of Heavy Melting Scrap #1",
    },
    "hms1_urgent": {
        "batch_id": "IN-HMS1-URGENT",
        "metal_category": "FERROUS_CARBON",
        "grade": "HMS-1",
        "weight_tons": 30.0,
        "volume_m3": 24.0,
        "storage_required": "OPEN_YARD",
        "production_priority": "URGENT",
        "required_by_hours": 3.0,
        "description": "Urgent charge needed for an upcoming IF-2 heat (tests FIFO & front-row access)",
    },
    "sponge_iron": {
        "batch_id": "IN-DRI-205",
        "metal_category": "DRI",
        "grade": "SPONGE_IRON",
        "weight_tons": 32.0,
        "volume_m3": 19.0,
        "storage_required": "COVERED_SHED",
        "production_priority": "HIGH",
        "description": "Coal-based sponge iron lumps (main iron unit, must be kept dry in Zone B)",
    },
    "punching": {
        "batch_id": "IN-PUNCH-118",
        "metal_category": "FERROUS_CARBON",
        "grade": "PUNCHING",
        "weight_tons": 18.0,
        "volume_m3": 15.0,
        "storage_required": "OPEN_YARD",
        "production_priority": "MEDIUM",
        "description": "Clean CR punchings from an auto-component press shop (dilutes P and Cu)",
    },
    "copper_wire": {
        "batch_id": "IN-CU-112",
        "metal_category": "NON_FERROUS_COPPER",
        "grade": "CU_BERRY",
        "weight_tons": 1.5,
        "volume_m3": 1.0,
        "storage_required": "COVERED_SHED",
        "production_priority": "LOW",
        "description": "Copper picked out of a steel load (quarantined in Zone C, never charged)",
    },
    "cast_iron_heavy": {
        "batch_id": "IN-CI-303",
        "metal_category": "CAST_IRON",
        "grade": "CAST_IRON",
        "weight_tons": 25.0,
        "volume_m3": 12.0,
        "storage_required": "OPEN_YARD",
        "production_priority": "MEDIUM",
        "description": "Industrial cast iron scrap (carbon units, high P: limited share)",
    },
    "turnings_oily": {
        "batch_id": "IN-TURN-502",
        "metal_category": "FERROUS_CARBON",
        "grade": "TURNINGS_OILY",
        "weight_tons": 15.0,
        "volume_m3": 25.0,
        "storage_required": "COVERED_SHED",
        "production_priority": "LOW",
        "description": "Oily machining turnings (covered storage, max 10% of a Fe500D charge)",
    },
    "overweight_bulk": {
        "batch_id": "IN-OVERLOAD-999",
        "metal_category": "FERROUS_CARBON",
        "grade": "HMS-1",
        "weight_tons": 150.0,
        "volume_m3": 110.0,
        "storage_required": "OPEN_YARD",
        "production_priority": "LOW",
        "description": "Giant 150-ton bulk shipment exceeding single bay capacities",
    },
}
