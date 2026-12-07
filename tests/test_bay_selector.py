import pytest
from problem2.core.models import (
    Bay,
    Slot,
    ScrapBatch,
    Furnace,
    MetalCategory,
    YardState,
)
from problem2.core.bay_selector import select_best_source_bay


@pytest.fixture
def sample_furnace():
    return Furnace(furnace_id="F2", name="Furnace 2", coordinates=(25.0, 85.0))


def test_select_best_source_bay_none_available(sample_furnace):
    """When yard is completely empty or has no matching grade, return None."""
    empty_bay = Bay(
        bay_id="BAY-A1",
        name="Bay A1",
        zone="Zone A",
        coordinates=(30.0, 75.0),
        max_weight_tons=100.0,
        max_volume_m3=80.0,
        slots=[Slot(slot_index=0), Slot(slot_index=1), Slot(slot_index=2)],
    )
    yard = YardState(bays=[empty_bay], furnaces=[sample_furnace])
    result = select_best_source_bay(yard, "HMS-1", sample_furnace)
    assert result is None


def test_select_best_source_bay_prefer_fuller_bay(sample_furnace):
    """Verify that when two bays contain the same grade, the fuller bay is selected first."""
    batch1 = ScrapBatch(
        batch_id="B1",
        metal_category=MetalCategory.FERROUS_CARBON,
        grade="HMS-1",
        weight_tons=30.0,
        volume_m3=20.0,
    )
    batch2 = ScrapBatch(
        batch_id="B2",
        metal_category=MetalCategory.FERROUS_CARBON,
        grade="HMS-1",
        weight_tons=30.0,
        volume_m3=20.0,
    )

    bay1 = Bay(
        bay_id="BAY-A1",
        name="Bay A1",
        zone="Zone A",
        coordinates=(30.0, 75.0),
        max_weight_tons=100.0,
        max_volume_m3=100.0,
        slots=[Slot(slot_index=0, batch=batch1), Slot(slot_index=1), Slot(slot_index=2)],
    )

    bay2 = Bay(
        bay_id="BAY-A2",
        name="Bay A2",
        zone="Zone A",
        coordinates=(35.0, 85.0),
        max_weight_tons=100.0,
        max_volume_m3=100.0,
        slots=[Slot(slot_index=0, batch=batch1), Slot(slot_index=1, batch=batch2), Slot(slot_index=2)],
    )

    yard = YardState(bays=[bay1, bay2], furnaces=[sample_furnace])
    result = select_best_source_bay(yard, "HMS-1", sample_furnace)

    assert result is not None
    selected_bay, selected_slot = result
    assert selected_bay.bay_id == "BAY-A2"
    assert selected_slot.slot_index == 0


def test_select_best_source_bay_fifo_tiebreaker(sample_furnace):
    """When two bays have identical fill ratios, the bay with older scrap is prioritized."""
    batch_fresh = ScrapBatch(
        batch_id="B-FRESH",
        metal_category=MetalCategory.FERROUS_CARBON,
        grade="HMS-1",
        weight_tons=40.0,
        volume_m3=30.0,
        storage_duration_hours=10.0,
    )
    batch_old = ScrapBatch(
        batch_id="B-OLD",
        metal_category=MetalCategory.FERROUS_CARBON,
        grade="HMS-1",
        weight_tons=40.0,
        volume_m3=30.0,
        storage_duration_hours=100.0,
    )

    bay1 = Bay(
        bay_id="BAY-A1",
        name="Bay A1",
        zone="Zone A",
        coordinates=(30.0, 75.0),
        max_weight_tons=100.0,
        max_volume_m3=100.0,
        slots=[Slot(slot_index=0, batch=batch_fresh), Slot(slot_index=1), Slot(slot_index=2)],
    )

    bay2 = Bay(
        bay_id="BAY-A2",
        name="Bay A2",
        zone="Zone A",
        coordinates=(30.0, 75.0),
        max_weight_tons=100.0,
        max_volume_m3=100.0,
        slots=[Slot(slot_index=0, batch=batch_old), Slot(slot_index=1), Slot(slot_index=2)],
    )

    yard = YardState(bays=[bay1, bay2], furnaces=[sample_furnace])
    result = select_best_source_bay(yard, "HMS-1", sample_furnace)

    assert result is not None
    selected_bay, _ = result
    assert selected_bay.bay_id == "BAY-A2"


def test_fifo_pull_order_takes_older_pile_before_fuller_one():
    from problem2.core.bay_selector import plan_withdrawals
    from problem2.core.engine import ScrapPlacementEngine
    from problem2.core.models import MetalCategory, ScrapBatch

    engine = ScrapPlacementEngine(state_file=None)
    def hms(i, hours):
        return ScrapBatch(batch_id=f"H{i}", metal_category=MetalCategory.FERROUS_CARBON, grade="HMS-1",
                          weight_tons=25.0, volume_m3=15.0, storage_duration_hours=hours)
    for i in range(3):
        engine.commit_placement(hms(i, 2.0), "BAY-A1")   # full, fresh
    engine.commit_placement(hms(9, 30.0), "BAY-A3")      # small, old
    furnace = engine.yard_state.furnaces[0]

    fifo, _ = plan_withdrawals(engine.yard_state, "HMS-1", 20.0, furnace, 15.0)
    assert fifo[0].bay_id == "BAY-A3"
    fill, _ = plan_withdrawals(engine.yard_state, "HMS-1", 20.0, furnace, 15.0, order="fill_first")
    assert fill[0].bay_id == "BAY-A1"


def test_bulk_pile_releases_oldest_lot_first():
    from problem2.core.bay_selector import plan_withdrawals
    from problem2.core.engine import ScrapPlacementEngine
    from problem2.core.models import MetalCategory, ScrapBatch, StorageType

    engine = ScrapPlacementEngine(state_file=None)
    for i, hours in enumerate([1.0, 20.0, 5.0]):
        engine.commit_placement(ScrapBatch(
            batch_id=f"D{i}", metal_category=MetalCategory.DRI, grade="SPONGE_IRON", weight_tons=20.0,
            volume_m3=12.0, storage_required=StorageType.COVERED_SHED, storage_duration_hours=hours), "BAY-B1")
    lifts, _ = plan_withdrawals(engine.yard_state, "SPONGE_IRON", 30.0, engine.yard_state.furnaces[0], 15.0)
    assert [l.batch_id for l in lifts] == ["D1", "D1", "D2"]
