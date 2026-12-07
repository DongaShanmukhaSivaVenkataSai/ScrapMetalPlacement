"""Furnace demand scheduling for the DES engine.

Generates periodic FURNACE_DEMAND events based on configurable
furnace schedules and grade requirements.
"""
from typing import List, Dict
from problem2.simulation.events import EventType, SimEvent
from problem2.simulation.event_queue import EventQueue
from problem2.simulation.config import FURNACE_TAP_INTERVAL_S


class FurnaceDemandScheduler:
    """Generates furnace demand events for the simulation.
    
    Each furnace can have a schedule specifying which grades it needs
    and how often it requires charging.
    """
    
    def __init__(self):
        self.schedules: List[Dict] = []
    
    def add_schedule(
        self,
        furnace_id: str,
        grade: str,
        interval_s: float = FURNACE_TAP_INTERVAL_S,
        count: int = 3,
        start_time: float = 1800.0,
    ) -> None:
        """Add a furnace demand schedule.
        
        Args:
            furnace_id: Which furnace (F1, F2, F3, F4)
            grade: Scrap grade the furnace needs
            interval_s: Time between demand events (seconds)
            count: Number of demand events to generate
            start_time: Simulation time of first demand (seconds)
        """
        self.schedules.append({
            "furnace_id": furnace_id,
            "grade": grade,
            "interval_s": interval_s,
            "count": count,
            "start_time": start_time,
        })
    
    def generate_events(self, queue: EventQueue) -> int:
        """Generate all scheduled furnace demand events into the queue.
        
        Returns:
            Total number of events generated.
        """
        total = 0
        for schedule in self.schedules:
            for i in range(schedule["count"]):
                event_time = schedule["start_time"] + i * schedule["interval_s"]
                queue.push(SimEvent(
                    timestamp=event_time,
                    event_type=EventType.FURNACE_DEMAND,
                    entity_id=schedule["furnace_id"],
                    payload={
                        "furnace_id": schedule["furnace_id"],
                        "grade": schedule["grade"],
                    },
                ))
                total += 1
        return total
    
    def clear_schedules(self) -> None:
        """Remove all furnace demand schedules."""
        self.schedules = []
