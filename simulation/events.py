"""Event types and event data class for the DES engine."""
from __future__ import annotations
from enum import Enum
from dataclasses import dataclass, field
from typing import Any, Dict


class EventType(str, Enum):
    """All discrete event types in the simulation."""
    TRUCK_ARRIVAL = "TRUCK_ARRIVAL"
    METAL_DETECTED = "METAL_DETECTED"
    PLACEMENT_DECISION = "PLACEMENT_DECISION"
    CRANE_DISPATCH_PLACE = "CRANE_DISPATCH_PLACE"
    SCRAP_PLACED = "SCRAP_PLACED"
    FURNACE_DEMAND = "FURNACE_DEMAND"
    CRANE_DISPATCH_FURNACE = "CRANE_DISPATCH_FURNACE"
    FURNACE_LOADED = "FURNACE_LOADED"
    CRANE_IDLE = "CRANE_IDLE"
    # Heat cycle (Problem 3 scheduler)
    HEAT_START = "HEAT_START"
    HEAT_MELT_START = "HEAT_MELT_START"
    HEAT_REFINE_START = "HEAT_REFINE_START"
    HEAT_TAPPED = "HEAT_TAPPED"


@dataclass(order=True)
class SimEvent:
    """A single event in the simulation timeline.
    
    Events are ordered by timestamp for priority queue insertion.
    The payload carries event-specific data (batch info, bay_id, crane_id, etc.).
    """
    timestamp: float                                    # simulation seconds
    event_type: EventType = field(compare=False)        # what happened
    entity_id: str = field(default="", compare=False)   # truck_id, crane_id, furnace_id
    payload: Dict[str, Any] = field(default_factory=dict, compare=False)
