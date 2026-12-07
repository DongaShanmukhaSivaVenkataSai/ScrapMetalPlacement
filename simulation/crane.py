"""Crane model and dispatcher for yard operations."""
import math
from typing import List, Optional, Tuple
from problem2.simulation.config import (
    CRANE_TRAVEL_SPEED_MPS,
    CRANE_PICKUP_TIME_S,
    CRANE_DEPOSIT_TIME_S,
    NUM_CRANES,
)


class Crane:
    """Represents a single overhead crane in the yard.
    
    Tracks position, status, and availability time.
    """
    
    def __init__(self, crane_id: str, initial_position: Tuple[float, float] = (40.0, 50.0)):
        self.crane_id = crane_id
        self.current_position = initial_position
        self.status = "IDLE"  # IDLE, TRAVELING, PICKING, DEPOSITING
        self.available_at: float = 0.0  # sim time when crane becomes free
        # Queue of dispatched jobs (each with its full timed route) for live tracking.
        self.tasks: List[dict] = []
    
    def calculate_travel_time(self, target: Tuple[float, float]) -> float:
        """Calculate travel time in seconds from current position to target."""
        dist = math.hypot(
            target[0] - self.current_position[0],
            target[1] - self.current_position[1],
        )
        if CRANE_TRAVEL_SPEED_MPS <= 0:
            return 0.0
        return dist / CRANE_TRAVEL_SPEED_MPS
    
    def calculate_total_operation_time(
        self,
        pickup_pos: Tuple[float, float],
        deposit_pos: Tuple[float, float],
    ) -> float:
        """Calculate total time for a full crane operation:
        travel to pickup → pick up → travel to deposit → deposit.
        """
        travel_to_pickup = self.calculate_travel_time(pickup_pos)
        travel_pickup_to_deposit = math.hypot(
            deposit_pos[0] - pickup_pos[0],
            deposit_pos[1] - pickup_pos[1],
        ) / CRANE_TRAVEL_SPEED_MPS
        return (
            travel_to_pickup
            + CRANE_PICKUP_TIME_S
            + travel_pickup_to_deposit
            + CRANE_DEPOSIT_TIME_S
        )
    
    def live_state(self, at_time: float) -> Tuple[Tuple[float, float], str, Optional[dict]]:
        """Where the crane is at `at_time`, its phase, and the job it is working on."""
        self.tasks = [t for t in self.tasks if t["t_end"] > at_time - 1e-6 or t is self.tasks[-1]]
        for task in self.tasks:
            if at_time < task["t_start"]:
                return tuple(task["origin"]), "QUEUED", task
            if at_time <= task["t_end"]:
                legs = [
                    ("TRAVELING", task["t_start"], task["t_pick_arrive"], task["origin"], task["pickup"]),
                    ("PICKING", task["t_pick_arrive"], task["t_pick_done"], task["pickup"], task["pickup"]),
                    ("TRAVELING", task["t_pick_done"], task["t_dep_arrive"], task["pickup"], task["deposit"]),
                    ("DEPOSITING", task["t_dep_arrive"], task["t_end"], task["deposit"], task["deposit"]),
                ]
                for phase, t0, t1, a, b in legs:
                    if at_time <= t1 + 1e-9:
                        frac = 0.0 if t1 <= t0 else max(0.0, min(1.0, (at_time - t0) / (t1 - t0)))
                        pos = (a[0] + (b[0] - a[0]) * frac, a[1] + (b[1] - a[1]) * frac)
                        return pos, phase, task
        return self.current_position, "IDLE", None

    def to_dict(self, at_time: Optional[float] = None) -> dict:
        """Serialize crane state for API responses."""
        data = {
            "crane_id": self.crane_id,
            "position": list(self.current_position),
            "status": self.status,
            "available_at": self.available_at,
        }
        if at_time is not None:
            pos, phase, task = self.live_state(at_time)
            data["live_position"] = [round(pos[0], 2), round(pos[1], 2)]
            data["phase"] = phase
            data["task"] = None if task is None else {
                "pickup": list(task["pickup"]), "deposit": list(task["deposit"]),
                "t_start": task["t_start"], "t_end": task["t_end"], "label": task.get("label", ""),
            }
        return data


class CraneDispatcher:
    """Manages multiple cranes and dispatches the nearest available one."""
    
    def __init__(self, num_cranes: int = NUM_CRANES):
        self.cranes: List[Crane] = [
            Crane(crane_id=f"CRANE-{i+1}", initial_position=(40.0, 25.0 + i * 50.0))
            for i in range(num_cranes)
        ]
    
    def get_nearest_available_crane(
        self,
        position: Tuple[float, float],
        at_time: float,
    ) -> Optional[Crane]:
        """Find the crane that is available soonest and nearest to position.
        
        Args:
            position: Target position to evaluate proximity
            at_time: Current simulation time
        
        Returns:
            The best available Crane, or None if no cranes exist.
        """
        available = [c for c in self.cranes if c.available_at <= at_time]
        
        if available:
            # Among available cranes, pick the nearest one
            available.sort(key=lambda c: math.hypot(
                position[0] - c.current_position[0],
                position[1] - c.current_position[1],
            ))
            return available[0]
        
        # All cranes busy — pick the one that frees up soonest
        # (sorted copy: the crane list order is CRANE-1, CRANE-2 for the UI)
        return min(self.cranes, key=lambda c: c.available_at)
    
    def dispatch(
        self,
        crane: Crane,
        pickup_pos: Tuple[float, float],
        deposit_pos: Tuple[float, float],
        at_time: float,
        label: str = "",
    ) -> float:
        """Dispatch a crane for a pickup-and-deposit operation.
        
        Updates crane state (position, availability, status).
        
        Args:
            crane: The crane to dispatch
            pickup_pos: Where to pick up the load
            deposit_pos: Where to deposit the load
            at_time: Current simulation time (or crane.available_at if later)
        
        Returns:
            The simulation time when the operation will be complete.
        """
        start_time = max(at_time, crane.available_at)
        op_time = crane.calculate_total_operation_time(pickup_pos, deposit_pos)
        completion_time = start_time + op_time

        t_pick_arrive = start_time + crane.calculate_travel_time(pickup_pos)
        t_pick_done = t_pick_arrive + CRANE_PICKUP_TIME_S
        t_dep_arrive = completion_time - CRANE_DEPOSIT_TIME_S
        crane.tasks.append({
            "origin": tuple(crane.current_position), "pickup": tuple(pickup_pos), "deposit": tuple(deposit_pos),
            "t_start": start_time, "t_pick_arrive": t_pick_arrive, "t_pick_done": t_pick_done,
            "t_dep_arrive": t_dep_arrive, "t_end": completion_time, "label": label,
        })

        crane.status = "TRAVELING"
        crane.current_position = deposit_pos
        crane.available_at = completion_time
        
        return completion_time
    
    def get_all_states(self, at_time: Optional[float] = None) -> List[dict]:
        """Get serialized state of all cranes (with live position if at_time is given)."""
        return [c.to_dict(at_time) for c in self.cranes]
