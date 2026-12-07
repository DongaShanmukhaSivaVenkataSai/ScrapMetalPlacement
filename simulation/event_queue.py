"""Min-heap priority queue for simulation events."""
import heapq
from typing import Optional, List
from problem2.simulation.events import SimEvent


class EventQueue:
    """Priority queue (min-heap) ordered by event timestamp.
    
    Events with the earliest timestamp are dequeued first.
    """
    
    def __init__(self):
        self._heap: List[SimEvent] = []
        self._counter: int = 0  # tiebreaker for equal timestamps
    
    def push(self, event: SimEvent) -> None:
        """Add an event to the queue."""
        # Use counter as secondary sort key to maintain insertion order for equal timestamps
        heapq.heappush(self._heap, (event.timestamp, self._counter, event))
        self._counter += 1
    
    def pop(self) -> SimEvent:
        """Remove and return the earliest event.
        
        Raises:
            IndexError: If the queue is empty.
        """
        _, _, event = heapq.heappop(self._heap)
        return event
    
    def peek(self) -> Optional[SimEvent]:
        """Return the earliest event without removing it."""
        if not self._heap:
            return None
        return self._heap[0][2]
    
    def is_empty(self) -> bool:
        """Check if the queue has no pending events."""
        return len(self._heap) == 0
    
    def pending_count(self) -> int:
        """Number of events waiting in the queue."""
        return len(self._heap)

    def peek_all(self) -> List[SimEvent]:
        """Return all pending events in chronological order without removing them."""
        sorted_heap = sorted(self._heap, key=lambda item: (item[0], item[1]))
        return [item[2] for item in sorted_heap]

