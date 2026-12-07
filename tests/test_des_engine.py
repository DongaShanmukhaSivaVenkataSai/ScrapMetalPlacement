import pytest
from problem2.core.models import (
    Bay,
    Slot,
    ScrapBatch,
    Furnace,
    MetalCategory,
    StorageType,
    PriorityLevel,
    YardState,
)
from problem2.core.engine import ScrapPlacementEngine
from problem2.simulation.events import EventType, SimEvent
from problem2.simulation.event_queue import EventQueue
from problem2.simulation.clock import SimulationClock
from problem2.simulation.crane import Crane, CraneDispatcher
from problem2.simulation.des_engine import DESEngine


def test_event_queue_priority():
    """Verify that event queue pops in chronological order regardless of insertion order."""
    queue = EventQueue()
    e3 = SimEvent(timestamp=300.0, event_type=EventType.SCRAP_PLACED)
    e1 = SimEvent(timestamp=50.0, event_type=EventType.TRUCK_ARRIVAL)
    e2 = SimEvent(timestamp=120.0, event_type=EventType.METAL_DETECTED)

    queue.push(e3)
    queue.push(e1)
    queue.push(e2)

    assert queue.pending_count() == 3
    assert queue.pop().timestamp == 50.0
    assert queue.pop().timestamp == 120.0
    assert queue.pop().timestamp == 300.0
    assert queue.is_empty()


def test_simulation_clock():
    """Verify simulation clock formatting and time progression."""
    clock = SimulationClock("2026-09-05T08:00:00Z")
    assert clock.current_time == 0.0
    assert clock.format_elapsed() == "00:00:00"
    assert clock.format_wall_time() == "08:00"

    clock.advance_to(3665.0)  # 1 hr, 1 min, 5 sec
    assert clock.format_elapsed() == "01:01:05"
    assert clock.format_wall_time() == "09:01"


def test_crane_dispatch_timing():
    """Verify crane operation time calculation and dispatcher selection."""
    dispatcher = CraneDispatcher(num_cranes=2)
    assert len(dispatcher.cranes) == 2

    crane = dispatcher.get_nearest_available_crane((0.0, 50.0), at_time=0.0)
    assert crane is not None

    # Dispatch crane from gate (0, 50) to bay (30, 75)
    completion = dispatcher.dispatch(crane, (0.0, 50.0), (30.0, 75.0), at_time=0.0)
    assert completion > 0.0
    assert crane.status == "TRAVELING"
    assert crane.available_at == completion


def test_des_engine_inbound_flow():
    """Verify full inbound truck event flow from arrival to placement."""
    engine = ScrapPlacementEngine(prepopulate=False, state_file=None)
    des = DESEngine(placement_engine=engine)

    batch_dict = {
        "batch_id": "SIM-BATCH-01",
        "metal_category": "FERROUS_CARBON",
        "grade": "HMS-1",
        "weight_tons": 25.0,
        "volume_m3": 18.0,
        "storage_required": "OPEN_YARD",
        "production_priority": "MEDIUM",
    }

    des.schedule_truck_arrivals([batch_dict], start_time=0.0)
    assert des.queue.pending_count() == 1

    # Run simulation to completion
    entries = des.run()
    assert len(entries) > 0

    event_types = [e.event_type for e in entries]
    assert "TRUCK_ARRIVAL" in event_types
    assert "METAL_DETECTED" in event_types
    assert "PLACEMENT_DECISION" in event_types
    assert "CRANE_DISPATCH_PLACE" in event_types
    assert "SCRAP_PLACED" in event_types

    # Bay should now hold the scrap
    placed_entry = next(e for e in entries if e.event_type == "SCRAP_PLACED")
    bay_id = placed_entry.details.get("bay_id")
    bay = engine.get_bay(bay_id)
    assert bay is not None
    assert bay.current_weight_tons >= 25.0


def test_des_engine_furnace_pull_flow():
    """Verify furnace demand event successfully pulls scrap from the yard."""
    engine = ScrapPlacementEngine(prepopulate=True, state_file=None)
    des = DESEngine(placement_engine=engine)

    # Schedule furnace demand for HMS-1 at F2
    des.schedule_furnace_demands(
        furnace_id="F2",
        grade="HMS-1",
        interval_s=1800.0,
        count=1,
        start_time=0.0,
    )

    entries = des.run()
    event_types = [e.event_type for e in entries]
    assert "FURNACE_DEMAND" in event_types
    assert "CRANE_DISPATCH_FURNACE" in event_types
    assert "FURNACE_LOADED" in event_types
