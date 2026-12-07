import pytest
from problem2.core.models import (
    ScrapBatch,
    MetalCategory,
    StorageType,
    PriorityLevel,
    FurnaceDemandLevel,
)
from problem2.core.engine import ScrapPlacementEngine
from problem2.core.constraints import evaluate_hard_constraints
from problem2.core.presets import get_default_bays, get_default_furnaces, get_default_demand_profile


@pytest.fixture
def engine():
    return ScrapPlacementEngine(prepopulate=True, state_file=None)


def test_hard_constraint_capacity(engine):
    """Test that overweight scrap exceeds capacity and is rejected."""
    heavy_batch = ScrapBatch(
        batch_id="HEAVY-TEST",
        metal_category=MetalCategory.FERROUS_CARBON,
        grade="HMS-1",
        weight_tons=150.0,  # exceeds all bay capacities
        volume_m3=20.0,
        storage_required=StorageType.OPEN_YARD,
    )
    res = engine.recommend(heavy_batch)
    assert res.valid_bays_count == 0
    assert len(res.rejected_bays) == len(engine.yard_state.bays)


def test_hard_constraint_segregation(engine):
    """Test that copper cannot enter carbon steel bays or alloy bays."""
    copper_batch = ScrapBatch(
        batch_id="CU-TEST",
        metal_category=MetalCategory.NON_FERROUS_COPPER,
        grade="CU_BERRY",
        weight_tons=5.0,
        volume_m3=3.0,
        storage_required=StorageType.COVERED_SHED,
    )
    res = engine.recommend(copper_batch)
    # Only Bay C-1 is eligible
    assert res.valid_bays_count == 1
    assert res.recommendations[0].bay_id == "BAY-C1"


def test_hard_constraint_storage_type(engine):
    """Test that scrap requiring COVERED_SHED is rejected from OPEN_YARD bays."""
    shed_batch = ScrapBatch(
        batch_id="SHED-TEST",
        metal_category=MetalCategory.FERROUS_CARBON,
        grade="TURNINGS_OILY",
        weight_tons=15.0,
        volume_m3=20.0,
        storage_required=StorageType.COVERED_SHED,
    )
    res = engine.recommend(shed_batch)
    # Check that open yard bays failed storage requirement
    for rej in res.rejected_bays:
        if "OPEN_YARD" in rej["reasons"] or "Storage mismatch" in rej["reasons"]:
            assert True
            break
    else:
        pytest.fail("Expected at least one bay to be rejected due to storage mismatch")


def test_hard_constraint_physical_accessibility(engine):
    """Test that bay marked inaccessible (BAY-A4) is rejected."""
    batch = ScrapBatch(
        batch_id="NORM-TEST",
        metal_category=MetalCategory.FERROUS_CARBON,
        grade="HMS-1",
        weight_tons=20.0,
        volume_m3=15.0,
        storage_required=StorageType.OPEN_YARD,
    )
    res = engine.recommend(batch)
    # BAY-A4 is inaccessible
    rej_bay_ids = [r["bay_id"] for r in res.rejected_bays]
    assert "BAY-A4" in rej_bay_ids


def test_retrieval_accessibility_score(engine):
    """Verify that bays with direct front-row access (0 blocking) score higher on retrieval access."""
    batch = ScrapBatch(
        batch_id="ACC-TEST",
        metal_category=MetalCategory.FERROUS_CARBON,
        grade="HMS-1",
        weight_tons=20.0,
        volume_m3=15.0,
        storage_required=StorageType.OPEN_YARD,
        production_priority=PriorityLevel.MEDIUM,
    )
    res = engine.recommend(batch)
    for rec in res.recommendations:
        if rec.breakdown.blocking_batches_count == 0:
            assert rec.breakdown.retrieval_access_score > 85.0


def test_fifo_protection_and_aging(engine):
    """Verify that placing urgent material receives front-row priority and protects aged batches."""
    urgent_batch = ScrapBatch(
        batch_id="URGENT-TEST",
        metal_category=MetalCategory.FERROUS_CARBON,
        grade="HMS-1",
        weight_tons=25.0,
        volume_m3=18.0,
        storage_required=StorageType.OPEN_YARD,
        production_priority=PriorityLevel.URGENT,
        required_by_hours=1.5,
    )
    res = engine.recommend(urgent_batch)
    best_rec = res.recommendations[0]
    # Best recommendation should have direct front slot
    assert best_rec.breakdown.target_slot_index == 0
    assert best_rec.breakdown.blocking_batches_count == 0


def test_furnace_demand_redirection():
    """Verify that adjusting furnace demand dynamically shifts the top recommendation."""
    from problem2.core.models import FurnaceDemandLevel
    engine = ScrapPlacementEngine(state_file=None)  # empty yard: no fill-first lock
    batch = ScrapBatch(
        batch_id="DEMAND-TEST", metal_category=MetalCategory.FERROUS_CARBON, grade="HMS-1",
        weight_tons=15.0, volume_m3=10.0, production_priority=PriorityLevel.MEDIUM,
    )
    demands = engine.yard_state.demand_profile.demands

    demands["HMS-1"] = {fid: FurnaceDemandLevel.NONE for fid in ("F1", "F2", "F3", "F4")}
    demands["HMS-1"]["F3"] = FurnaceDemandLevel.HIGH
    top = engine.recommend(batch).recommendations[0]
    assert top.bay_id == "BAY-A3"  # next to IF-3 (85, 15)
    assert top.breakdown.furnace_demand_score > 70.0

    demands["HMS-1"]["F3"] = FurnaceDemandLevel.NONE
    demands["HMS-1"]["F2"] = FurnaceDemandLevel.HIGH
    assert engine.recommend(batch).recommendations[0].bay_id in ("BAY-A1", "BAY-A2")  # next to IF-2 (25, 85)


def test_sponge_iron_only_goes_to_dry_dri_sheds(engine):
    dri = ScrapBatch(
        batch_id="DRI-1", metal_category=MetalCategory.DRI, grade="SPONGE_IRON",
        weight_tons=32.0, volume_m3=19.0, storage_required=StorageType.COVERED_SHED,
    )
    res = engine.recommend(dri)
    assert {r.bay_id for r in res.recommendations} == {"BAY-B1", "BAY-B2"}
    assert all(r.zone == "Zone B (Sponge Iron / DRI)" for r in res.recommendations)


def test_pickouts_have_separate_quarantine_bays():
    """Copper and stainless each get their own bay, so one pick-out can't lock out the other."""
    engine = ScrapPlacementEngine(state_file=None)
    engine.commit_placement(ScrapBatch(
        batch_id="CU-PICK", metal_category=MetalCategory.NON_FERROUS_COPPER, grade="CU_BERRY",
        weight_tons=1.0, volume_m3=0.6, storage_required=StorageType.COVERED_SHED), "BAY-C1")
    ss = ScrapBatch(
        batch_id="SS-PICK", metal_category=MetalCategory.STAINLESS_STEEL, grade="SS-304",
        weight_tons=2.0, volume_m3=1.5, storage_required=StorageType.COVERED_SHED,
    )
    assert [r.bay_id for r in engine.recommend(ss).recommendations] == ["BAY-C3"]
    ok, msg = engine.commit_placement(ss, "BAY-C1")
    assert not ok and "Zone segregation" in msg


def test_dedicated_bay_only_takes_its_grades():
    engine = ScrapPlacementEngine(state_file=None)
    engine.get_bay("BAY-D2").allowed_grades = ["TURNINGS_OILY"]
    hms = ScrapBatch(batch_id="H", metal_category=MetalCategory.FERROUS_CARBON, grade="HMS-1",
                     weight_tons=10.0, volume_m3=8.0)
    ok, msg = engine.commit_placement(hms, "BAY-D2")
    assert not ok and "Dedicated bay" in msg
    turn = ScrapBatch(batch_id="T", metal_category=MetalCategory.FERROUS_CARBON, grade="TURNINGS_OILY",
                      weight_tons=10.0, volume_m3=16.0, storage_required=StorageType.COVERED_SHED)
    assert [r.bay_id for r in engine.recommend(turn).recommendations] == ["BAY-D2"]


def test_bulk_pile_has_no_blocking_and_holds_more_lots():
    engine = ScrapPlacementEngine(state_file=None)
    bay = engine.get_bay("BAY-B1")
    assert bay.bulk_pile and bay.max_slots == 10
    for i in range(4):
        ok, _ = engine.commit_placement(ScrapBatch(
            batch_id=f"DRI-{i}", metal_category=MetalCategory.DRI, grade="SPONGE_IRON", weight_tons=30.0,
            volume_m3=18.0, storage_required=StorageType.COVERED_SHED), "BAY-B1")
        assert ok
    dri = ScrapBatch(batch_id="DRI-X", metal_category=MetalCategory.DRI, grade="SPONGE_IRON", weight_tons=25.0,
                     volume_m3=15.0, storage_required=StorageType.COVERED_SHED)
    rec = next(r for r in engine.recommend(dri).recommendations if r.bay_id == "BAY-B1")
    assert rec.breakdown.blocking_batches_count == 0
    assert rec.breakdown.target_slot_index == 4
    # Tonnage still limits the pile: 120 t + 35 t > 150 t.
    big = dri.model_copy(update={"batch_id": "DRI-BIG", "weight_tons": 35.0})
    ok, msg = engine.commit_placement(big, "BAY-B1")
    assert not ok and "Weight capacity" in msg


def test_commit_placement_updates_bay(engine):
    """Verify that committing placement updates the bay slot and inventory."""
    batch = ScrapBatch(
        batch_id="COMMIT-TEST",
        metal_category=MetalCategory.FERROUS_CARBON,
        grade="HMS-1",
        weight_tons=20.0,
        volume_m3=15.0,
        storage_required=StorageType.OPEN_YARD,
    )
    res = engine.recommend(batch)
    best_bay_id = res.recommendations[0].bay_id
    bay = engine.get_bay(best_bay_id)
    initial_wt = bay.current_weight_tons

    success, msg = engine.commit_placement(batch, best_bay_id)
    assert success is True
    assert bay.current_weight_tons == initial_wt + 20.0


def test_fill_first_consolidation_preference():
    """Verify that incoming scrap of matching grade fills the active bay before opening a new one."""
    empty_engine = ScrapPlacementEngine(prepopulate=False, state_file=None)

    # 1. Place first batch into the yard
    batch1 = ScrapBatch(
        batch_id="FILL-1",
        metal_category=MetalCategory.FERROUS_CARBON,
        grade="HMS-1",
        weight_tons=30.0,
        volume_m3=20.0,
        storage_required=StorageType.OPEN_YARD,
    )
    res1 = empty_engine.recommend(batch1)
    best_bay_1 = res1.recommendations[0].bay_id
    empty_engine.commit_placement(batch1, best_bay_1)

    # 2. Evaluate second matching batch
    batch2 = ScrapBatch(
        batch_id="FILL-2",
        metal_category=MetalCategory.FERROUS_CARBON,
        grade="HMS-1",
        weight_tons=30.0,
        volume_m3=20.0,
        storage_required=StorageType.OPEN_YARD,
    )
    res2 = empty_engine.recommend(batch2)
    # The active bay holding batch1 MUST be recommended over other empty bays
    assert res2.recommendations[0].bay_id == best_bay_1
    empty_engine.commit_placement(batch2, best_bay_1)

    # 3. Evaluate third matching batch - bay is now >60% full, should prioritize completing it
    batch3 = ScrapBatch(
        batch_id="FILL-3",
        metal_category=MetalCategory.FERROUS_CARBON,
        grade="HMS-1",
        weight_tons=30.0,
        volume_m3=20.0,
        storage_required=StorageType.OPEN_YARD,
    )
    res3 = empty_engine.recommend(batch3)
    assert res3.recommendations[0].bay_id == best_bay_1
    assert res3.recommendations[0].breakdown.grade_consolidation_score == 100.0

