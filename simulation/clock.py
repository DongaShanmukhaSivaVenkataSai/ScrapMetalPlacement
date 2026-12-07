"""Simulation clock for tracking virtual time."""
from datetime import datetime, timedelta, timezone


class SimulationClock:
    """Tracks virtual simulation time.
    
    The clock starts at t=0 (simulation start) and advances
    discretely to each event's timestamp.
    """
    
    def __init__(self, start_iso: str = "2026-09-05T06:00:00Z"):
        self._current_time: float = 0.0  # seconds from simulation start
        self._start_dt = datetime.fromisoformat(start_iso.replace("Z", "+00:00"))
    
    @property
    def current_time(self) -> float:
        """Current simulation time in seconds."""
        return self._current_time
    
    def advance_to(self, t: float) -> None:
        """Advance clock to the given time. Must be >= current time."""
        if t < self._current_time:
            raise ValueError(f"Cannot go backwards: {t} < {self._current_time}")
        self._current_time = t
    
    def format_elapsed(self) -> str:
        """Format current sim time as HH:MM:SS."""
        total_sec = int(self._current_time)
        hours = total_sec // 3600
        minutes = (total_sec % 3600) // 60
        seconds = total_sec % 60
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
    
    def format_timestamp(self) -> str:
        """Format current sim time as an ISO 8601 timestamp."""
        dt = self._start_dt + timedelta(seconds=self._current_time)
        return dt.isoformat()
    
    def format_wall_time(self) -> str:
        """Format current sim time as a wall clock time (HH:MM)."""
        dt = self._start_dt + timedelta(seconds=self._current_time)
        return dt.strftime("%H:%M")
