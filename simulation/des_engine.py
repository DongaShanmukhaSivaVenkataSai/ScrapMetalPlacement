"""Main Discrete Event Simulation engine.

Orchestrates the full event-driven simulation:
- Truck arrivals → metal detection → placement decisions → crane dispatch → scrap placed
- Furnace demand → bay selection → crane dispatch → furnace loaded
"""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import List, Optional, Dict, Any

from problem2.simulation.events import EventType, SimEvent
from problem2.simulation.event_queue import EventQueue
from problem2.simulation.clock import SimulationClock
from problem2.simulation.crane import CraneDispatcher
from problem2.simulation.config import (
    TRUCK_UNLOAD_TIME_S,
    METAL_DETECTION_TIME_S,
    FURNACE_CHARGE_TIME_S,
    INBOUND_GATE_POSITION,
    CRANE_LIFT_CAPACITY_TONS,
    HEAT_RETRY_INTERVAL_S,
    HEAT_MAX_RETRIES,
    GATE_RETRY_INTERVAL_S,
    GATE_MAX_WAIT_S,
    SHORT_HEAT_FRACTIONS,
)
from problem2.core.engine import ScrapPlacementEngine
from problem2.core.models import ScrapBatch, Furnace
from problem2.core.bay_selector import select_best_source_bay, plan_withdrawals
from problem2.core.furnace_specs import FURNACE_PROFILES
from problem2.core.recipe import optimize_recipe, yard_availability, compute_chemistry, check_spec, stock_overrides
from problem2.vision.audit import GateManifest, audit_image
from problem2.vision.features import decode_base64_image
from problem2.vision.synthetic import synthetic_jpeg


def truck_id_label(event: SimEvent) -> str:
    grade = event.payload.get("batch_data", {}).get("grade", "")
    return f"{event.entity_id} {grade}".strip()


@dataclass
class EventLogEntry:
    """A processed event record for UI display and audit trail."""
    timestamp: float
    formatted_time: str
    wall_time: str
    event_type: str
    entity_id: str
    description: str
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "timestamp": self.timestamp,
            "formatted_time": self.formatted_time,
            "wall_time": self.wall_time,
            "event_type": self.event_type,
            "entity_id": self.entity_id,
            "description": self.description,
            "details": self.details,
        }


class DESEngine:
    """Discrete Event Simulation engine for scrap yard operations.
    
    Processes events in chronological order, coordinating placement
    decisions, crane operations, and furnace loading.
    """
    
    def __init__(self, placement_engine: ScrapPlacementEngine, audit_store=None):
        self.placement_engine = placement_engine
        self.audit_store = audit_store  # optional problem2.vision.audit.AuditStore
        self.queue = EventQueue()
        self.clock = SimulationClock()
        self.crane_dispatcher = CraneDispatcher()
        self.event_log: List[EventLogEntry] = []
        self._running = False
        self._truck_counter = 0
        self.trucks: Dict[str, dict] = {}
        self.heats: Dict[str, dict] = {}
        self.recipe_safety_margin = 0.0
        self._heat_overrides: Dict[str, dict] = {}  # heat_id -> stock chemistry used for its recipe
        self._age_base: Dict[str, tuple] = {}  # batch_id -> (age h when first seen, sim time first seen)
        self.furnace_active: Dict[str, Optional[str]] = {}
    
    @property
    def is_running(self) -> bool:
        return self._running
    
    def schedule_truck_arrivals(
        self,
        batches: List[dict],
        start_time: float = 0.0,
        interval_s: float = 900.0,  # 15 min default
    ) -> None:
        """Seed the event queue with truck arrival events.
        
        Args:
            batches: List of scrap batch dicts (matching ScrapBatch fields)
            start_time: Simulation time of first arrival (seconds)
            interval_s: Time between arrivals (seconds)
        """
        for i, batch_data in enumerate(batches):
            self._truck_counter += 1
            truck_id = f"TRUCK-{self._truck_counter:03d}"
            arrival_time = start_time + i * interval_s
            self.queue.push(SimEvent(
                timestamp=arrival_time,
                event_type=EventType.TRUCK_ARRIVAL,
                entity_id=truck_id,
                payload={"batch_data": batch_data, "truck_id": truck_id},
            ))
            hrs = int(arrival_time // 3600)
            mins = int((arrival_time % 3600) // 60)
            secs = int(arrival_time % 60)
            self.trucks[truck_id] = {
                "truck_id": truck_id,
                "grade": batch_data.get("grade", "Unknown"),
                "metal_category": batch_data.get("metal_category", "Unknown"),
                "weight_tons": batch_data.get("weight_tons", 0),
                "volume_m3": batch_data.get("volume_m3", 0),
                "scheduled_time": arrival_time,
                "scheduled_time_str": f"{hrs:02d}:{mins:02d}:{secs:02d}",
                "status": "QUEUED",
                "stage": 0,
                "stage_label": "Queued (Inbound)",
                "allocated_bay": None,
                "target_slot": None,
                "assigned_crane": None,
            }
    
    def schedule_furnace_demands(
        self,
        furnace_id: str,
        grade: str,
        interval_s: float = 5400.0,  # 90 min default
        count: int = 3,
        start_time: float = 1800.0,  # first demand at 30 min
    ) -> None:
        """Schedule periodic furnace demand events.
        
        Args:
            furnace_id: Which furnace (F1, F2, F3, F4)
            grade: Scrap grade the furnace needs
            interval_s: Time between demands
            count: Number of demand events to schedule
            start_time: Time of first demand
        """
        for i in range(count):
            demand_time = start_time + i * interval_s
            self.queue.push(SimEvent(
                timestamp=demand_time,
                event_type=EventType.FURNACE_DEMAND,
                entity_id=furnace_id,
                payload={"furnace_id": furnace_id, "grade": grade},
            ))
    
    def schedule_heats(self, schedule) -> int:
        """Seeds HEAT_START events from a DaySchedule (problem2.core.scheduler).

        The plan fixes *when* each heat starts; the recipe is re-solved against
        the live yard at start time because trucks may have changed the stock.
        Returns the number of heats scheduled.
        """
        count = 0
        self.recipe_safety_margin = getattr(schedule, "safety_margin", 0.0)
        for h in schedule.heats:
            if h.status == "NO_VALID_RECIPE":
                continue
            start_s = h.charge_start_min * 60.0
            self.queue.push(SimEvent(
                timestamp=start_s,
                event_type=EventType.HEAT_START,
                entity_id=h.furnace_id,
                payload={"heat_id": h.heat_id, "furnace_id": h.furnace_id, "attempt": 0},
            ))
            self.heats[h.heat_id] = {
                "heat_id": h.heat_id,
                "furnace_id": h.furnace_id,
                "steel_grade": h.steel_grade,
                "status": "SCHEDULED",
                "planned_start": start_s,
                "planned_start_str": self._fmt_s(start_s),
                "planned_tap_str": h.tap_time,
                "actual_start_str": None,
                "tap_time_str": None,
                "recipe": None,
                "lifts_total": 0,
                "lifts_done": 0,
                "charged": {},
                "chemistry": None,
                "spec_ok": None,
                "attempts": 0,
                "message": "",
            }
            count += 1
        return count

    @staticmethod
    def _fmt_s(t: float) -> str:
        t = int(t)
        return f"{t // 3600:02d}:{(t % 3600) // 60:02d}:{t % 60:02d}"

    def start(self) -> None:
        """Mark the simulation as running."""
        self._running = True
    
    def stop(self) -> None:
        """Stop the simulation."""
        self._running = False
    
    def step(self) -> Optional[EventLogEntry]:
        """Process the next event in the queue.
        
        Returns:
            EventLogEntry for the processed event, or None if queue is empty.
        """
        if self.queue.is_empty():
            self._running = False
            return None
        
        event = self.queue.pop()
        self.clock.advance_to(event.timestamp)
        
        return self._process_event(event)
    
    def run(self, max_time: float = float('inf')) -> List[EventLogEntry]:
        """Process all events up to max_time.
        
        Args:
            max_time: Maximum simulation time in seconds
        
        Returns:
            List of all processed event log entries.
        """
        self._running = True
        results = []
        
        while not self.queue.is_empty() and self._running:
            next_event = self.queue.peek()
            if next_event and next_event.timestamp > max_time:
                break
            
            entry = self.step()
            if entry:
                results.append(entry)
        
        self._running = False
        return results
    
    def _process_event(self, event: SimEvent) -> EventLogEntry:
        """Route event to its handler and return the log entry."""
        handlers = {
            EventType.TRUCK_ARRIVAL: self._handle_truck_arrival,
            EventType.METAL_DETECTED: self._handle_metal_detected,
            EventType.PLACEMENT_DECISION: self._handle_placement_decision,
            EventType.CRANE_DISPATCH_PLACE: self._handle_crane_dispatch_place,
            EventType.SCRAP_PLACED: self._handle_scrap_placed,
            EventType.FURNACE_DEMAND: self._handle_furnace_demand,
            EventType.CRANE_DISPATCH_FURNACE: self._handle_crane_dispatch_furnace,
            EventType.FURNACE_LOADED: self._handle_furnace_loaded,
            EventType.CRANE_IDLE: self._handle_crane_idle,
            EventType.HEAT_START: self._handle_heat_start,
            EventType.HEAT_MELT_START: self._handle_heat_melt_start,
            EventType.HEAT_REFINE_START: self._handle_heat_refine_start,
            EventType.HEAT_TAPPED: self._handle_heat_tapped,
        }
        
        handler = handlers.get(event.event_type, self._handle_unknown)
        entry = handler(event)
        self.event_log.append(entry)
        return entry
    
    def _make_log_entry(
        self,
        event: SimEvent,
        description: str,
        details: Optional[Dict[str, Any]] = None,
    ) -> EventLogEntry:
        """Create a standardized log entry."""
        return EventLogEntry(
            timestamp=event.timestamp,
            formatted_time=self.clock.format_elapsed(),
            wall_time=self.clock.format_wall_time(),
            event_type=event.event_type.value,
            entity_id=event.entity_id,
            description=description,
            details=details or {},
        )
    
    # --- Placement Flow Handlers ---
    
    def _handle_truck_arrival(self, event: SimEvent) -> EventLogEntry:
        """TRUCK_ARRIVAL → schedule METAL_DETECTED after unload time."""
        batch_data = event.payload["batch_data"]
        grade = batch_data.get("grade", "Unknown")
        weight = batch_data.get("weight_tons", 0)
        
        truck_id = event.entity_id
        if truck_id in self.trucks:
            self.trucks[truck_id]["status"] = "ARRIVED"
            self.trucks[truck_id]["stage"] = 1
            self.trucks[truck_id]["stage_label"] = "Truck Arrived at Gate"

        # Schedule metal detection after truck unloading
        self.queue.push(SimEvent(
            timestamp=event.timestamp + TRUCK_UNLOAD_TIME_S,
            event_type=EventType.METAL_DETECTED,
            entity_id=event.entity_id,
            payload=event.payload,
        ))
        
        return self._make_log_entry(
            event,
            f"Truck Arrived: {truck_id} at inbound gate with {grade} ({weight}t). Unloading manifest...",
            {"grade": grade, "weight_tons": weight, "action": "Truck Arrived"},
        )
    
    def _run_gate_audit(self, truck_id: str, batch_data: dict):
        """Runs the Problem 1 image audit if the truck carries a gate photo."""
        if batch_data.get("image_b64"):
            _, image_bytes = decode_base64_image(batch_data["image_b64"])
        elif batch_data.get("sample_image"):
            image_bytes = synthetic_jpeg(batch_data["sample_image"])
        else:
            return None
        manifest = GateManifest(
            truck_id=truck_id,
            batch_id=batch_data.get("batch_id"),
            declared_category=batch_data.get("metal_category"),
            declared_grade=batch_data.get("grade"),
            declared_weight_tons=batch_data.get("weight_tons"),
            declared_volume_m3=batch_data.get("volume_m3"),
            weighbridge_net_tons=batch_data.get("weighbridge_net_tons"),
            radiation_cpm=batch_data.get("radiation_cpm"),
            production_priority=batch_data.get("production_priority", "MEDIUM"),
        )
        report = audit_image(image_bytes, manifest, auditor="DES simulation")
        if self.audit_store is not None:
            self.audit_store.append(report)
        return report

    def _handle_metal_detected(self, event: SimEvent) -> EventLogEntry:
        """METAL_DETECTED → gate image audit (if a photo exists) → schedule PLACEMENT_DECISION."""
        batch_data = event.payload["batch_data"]
        grade = batch_data.get("grade", "Unknown")
        category = batch_data.get("metal_category", "Unknown")
        truck_id = event.entity_id
        truck = self.trucks.get(truck_id)

        report = self._run_gate_audit(truck_id, batch_data)
        if report is None:
            description = f"Metal Detected: manifest-declared {grade} ({category}); no gate image to audit. Running placement solver..."
            details = {"grade": grade, "metal_category": category, "action": "Metal Detected", "audit": None}
        else:
            det = report.detection
            flags = ", ".join(f.code for f in report.findings if f.severity != "INFO") or "no issues"
            description = (f"Metal Detected: image shows {det.grade} ({det.category.value}, {det.confidence:.0%}); "
                           f"audit {report.decision} [{flags}].")
            details = {"grade": grade, "metal_category": category, "action": "Metal Detected",
                       "audit": {"audit_id": report.audit_id, "decision": report.decision,
                                 "findings": [f.code for f in report.findings]}}
            if truck:
                truck["audit_decision"] = report.decision
            if report.decision in ("REJECT", "HOLD_FOR_INSPECTION"):
                if truck:
                    truck["status"] = "REJECTED" if report.decision == "REJECT" else "HELD"
                    truck["stage"] = 2
                    truck["stage_label"] = ("Rejected at Gate Audit" if report.decision == "REJECT"
                                            else "Held for Manual Inspection")
                return self._make_log_entry(event, description + " Truck stopped at the gate.", details)
            if report.corrected_batch:
                corrected = report.corrected_batch
                batch_data = {**batch_data, "metal_category": corrected.metal_category.value,
                              "grade": corrected.grade, "weight_tons": corrected.weight_tons,
                              "volume_m3": corrected.volume_m3,
                              "storage_required": corrected.storage_required.value,
                              # gate-grading estimates travel with the batch into the recipes
                              "grade_confidence": corrected.grade_confidence,
                              "estimated_chemistry": corrected.estimated_chemistry,
                              "estimated_yield": corrected.estimated_yield,
                              "chemistry_source": corrected.chemistry_source}
                if truck:
                    truck["grade"] = corrected.grade
                    truck["metal_category"] = corrected.metal_category.value

        if truck:
            truck["status"] = "DETECTED"
            truck["stage"] = 2
            truck["stage_label"] = "Metal Detected & Classified"

        self.queue.push(SimEvent(
            timestamp=event.timestamp + METAL_DETECTION_TIME_S,
            event_type=EventType.PLACEMENT_DECISION,
            entity_id=event.entity_id,
            payload={**event.payload, "batch_data": batch_data},
        ))
        return self._make_log_entry(event, description, details)
    
    def _handle_placement_decision(self, event: SimEvent) -> EventLogEntry:
        """PLACEMENT_DECISION → run placement engine → schedule CRANE_DISPATCH_PLACE."""
        batch_data = event.payload["batch_data"]
        
        # Create ScrapBatch from data
        batch = ScrapBatch(
            batch_id=batch_data.get("batch_id", f"SIM-{event.entity_id}"),
            metal_category=batch_data["metal_category"],
            grade=batch_data["grade"],
            weight_tons=batch_data["weight_tons"],
            volume_m3=batch_data["volume_m3"],
            storage_required=batch_data.get("storage_required", "OPEN_YARD"),
            production_priority=batch_data.get("production_priority", "MEDIUM"),
            arrival_timestamp=self.clock.format_timestamp(),
            grade_confidence=batch_data.get("grade_confidence"),
            estimated_chemistry=batch_data.get("estimated_chemistry"),
            estimated_yield=batch_data.get("estimated_yield"),
            chemistry_source=batch_data.get("chemistry_source"),
        )
        
        # Run placement algorithm (ages first, so FIFO protection sees real stock ages)
        self._refresh_ages()
        result = self.placement_engine.recommend(batch)
        
        if not result.recommendations:
            waiting_since = event.payload.get("waiting_since", event.timestamp)
            waited = event.timestamp - waiting_since
            # Only wait if some bay could take this load once space frees up (a capacity problem);
            # a load no bay may ever hold (e.g. too heavy for any bay) is turned away at once.
            could_fit_later = any(
                not [r for r in (rj.get("reasons") or "").split("; ")
                     if not r.startswith(("Stack depth full", "Weight capacity", "Volume capacity", "Incompatible metal"))]
                for rj in result.rejected_bays
            ) and batch.weight_tons <= max(b.max_weight_tons for b in self.placement_engine.yard_state.bays)
            if could_fit_later and waited + GATE_RETRY_INTERVAL_S <= GATE_MAX_WAIT_S:
                self.queue.push(SimEvent(
                    timestamp=event.timestamp + GATE_RETRY_INTERVAL_S,
                    event_type=EventType.PLACEMENT_DECISION,
                    entity_id=event.entity_id,
                    payload={**event.payload, "waiting_since": waiting_since},
                ))
                if event.entity_id in self.trucks:
                    self.trucks[event.entity_id]["status"] = "WAITING_AT_GATE"
                    self.trucks[event.entity_id]["stage_label"] = "Waiting for bay space"
                return self._make_log_entry(
                    event,
                    f"No free bay for {batch.grade} ({batch.weight_tons}t) yet: truck waits at the gate "
                    f"({waited / 3600:.1f} h so far), retry in {GATE_RETRY_INTERVAL_S // 60} min.",
                    {"grade": batch.grade, "status": "WAITING_AT_GATE", "action": "Optimal Placement"},
                )
            status = "TURNED_AWAY" if could_fit_later else "REJECTED"
            if event.entity_id in self.trucks:
                self.trucks[event.entity_id]["status"] = status
                self.trucks[event.entity_id]["stage_label"] = (
                    f"Turned away after {waited / 3600:.0f} h at the gate" if could_fit_later
                    else "Hard Constraints Rejection")
            return self._make_log_entry(
                event,
                f"Placement Filtered: No eligible bay found for {batch.grade} ({batch.weight_tons}t)"
                + (f"; turned away after {waited / 3600:.1f} h at the gate." if could_fit_later else "."),
                {"grade": batch.grade, "status": status, "action": "Optimal Placement"},
            )
        
        best = result.recommendations[0]
        bay = self.placement_engine.get_bay(best.bay_id)
        
        truck_id = event.entity_id
        if truck_id in self.trucks:
            self.trucks[truck_id]["status"] = "OPTIMIZED"
            self.trucks[truck_id]["stage"] = 3
            self.trucks[truck_id]["stage_label"] = f"Optimal: {best.bay_name} (Slot {best.breakdown.target_slot_index})"
            self.trucks[truck_id]["allocated_bay"] = best.bay_name
            self.trucks[truck_id]["target_slot"] = best.breakdown.target_slot_index

        # Schedule crane dispatch
        self.queue.push(SimEvent(
            timestamp=event.timestamp,
            event_type=EventType.CRANE_DISPATCH_PLACE,
            entity_id=event.entity_id,
            payload={
                **event.payload,
                "batch": batch,
                "bay_id": best.bay_id,
                "bay_name": best.bay_name,
                "bay_coords": list(bay.coordinates) if bay else [0, 0],
                "score": best.total_score,
                "target_slot": best.breakdown.target_slot_index,
            },
        ))
        
        return self._make_log_entry(
            event,
            f"Optimal Placement: Solved target {best.bay_name} at Slot {best.breakdown.target_slot_index} (Score: {best.total_score}/100)",
            {
                "bay_id": best.bay_id,
                "bay_name": best.bay_name,
                "score": best.total_score,
                "target_slot": best.breakdown.target_slot_index,
                "action": "Optimal Placement",
            },
        )
    
    def _handle_crane_dispatch_place(self, event: SimEvent) -> EventLogEntry:
        """CRANE_DISPATCH_PLACE → dispatch crane → schedule SCRAP_PLACED."""
        bay_coords = tuple(event.payload.get("bay_coords", [0, 0]))
        bay_name = event.payload.get("bay_name", "")
        
        crane = self.crane_dispatcher.get_nearest_available_crane(
            INBOUND_GATE_POSITION, event.timestamp
        )
        
        completion_time = self.crane_dispatcher.dispatch(
            crane, INBOUND_GATE_POSITION, bay_coords, event.timestamp, label=f"{truck_id_label(event)} → {bay_name}"
        )
        
        truck_id = event.entity_id
        if truck_id in self.trucks:
            self.trucks[truck_id]["status"] = "CRANE_INSTRUCTED"
            self.trucks[truck_id]["stage"] = 4
            self.trucks[truck_id]["stage_label"] = f"Crane {crane.crane_id} Instructed"
            self.trucks[truck_id]["assigned_crane"] = crane.crane_id

        # Schedule scrap placed event
        self.queue.push(SimEvent(
            timestamp=completion_time,
            event_type=EventType.SCRAP_PLACED,
            entity_id=event.entity_id,
            payload={**event.payload, "crane_id": crane.crane_id},
        ))
        
        # Schedule crane idle event
        self.queue.push(SimEvent(
            timestamp=completion_time,
            event_type=EventType.CRANE_IDLE,
            entity_id=crane.crane_id,
            payload={"crane_id": crane.crane_id},
        ))
        
        return self._make_log_entry(
            event,
            f"Cranes Given Instruction: {crane.crane_id} assigned to pick from gate and transfer to {bay_name} (ETA: {round(completion_time - event.timestamp)}s)",
            {
                "crane_id": crane.crane_id,
                "bay_name": bay_name,
                "completion_time": completion_time,
                "action": "Cranes Given Instruction",
            },
        )
    
    def _handle_scrap_placed(self, event: SimEvent) -> EventLogEntry:
        """SCRAP_PLACED → commit placement to engine."""
        batch = event.payload.get("batch")
        bay_id = event.payload.get("bay_id", "")
        bay_name = event.payload.get("bay_name", "")
        crane_id = event.payload.get("crane_id", "")
        
        truck_id = event.entity_id
        if truck_id in self.trucks:
            self.trucks[truck_id]["status"] = "MOVED_SCRAP"
            self.trucks[truck_id]["stage"] = 5
            self.trucks[truck_id]["stage_label"] = f"Scrap Moved to {bay_name}"

        if batch and bay_id:
            success, msg = self.placement_engine.commit_placement(batch, bay_id)
            status = "SUCCESS" if success else "FAILED"
            if success:
                self._age_base[batch.batch_id] = (0.0, event.timestamp)  # ages from its drop time
        else:
            status = "FAILED"
            msg = "Missing batch or bay_id"
        
        return self._make_log_entry(
            event,
            f"Moved the Scrap: {crane_id} completed drop into {bay_name}. Bay inventory updated.",
            {
                "bay_id": bay_id,
                "bay_name": bay_name,
                "crane_id": crane_id,
                "status": status,
                "grade": batch.grade if batch else "",
                "weight_tons": batch.weight_tons if batch else 0,
                "action": "Moved the Scrap",
            },
        )
    
    # --- Furnace Pull Flow Handlers ---
    
    def _handle_furnace_demand(self, event: SimEvent) -> EventLogEntry:
        """FURNACE_DEMAND → find best source bay → schedule CRANE_DISPATCH_FURNACE."""
        furnace_id = event.payload["furnace_id"]
        grade = event.payload["grade"]
        
        # Find the furnace object
        furnace = None
        for f in self.placement_engine.yard_state.furnaces:
            if f.furnace_id == furnace_id:
                furnace = f
                break
        
        if not furnace:
            return self._make_log_entry(
                event,
                f"Furnace {furnace_id} not found. Demand ignored.",
                {"status": "ERROR"},
            )
        
        # Find best source bay
        result = select_best_source_bay(
            self.placement_engine.yard_state, grade, furnace
        )
        
        if not result:
            return self._make_log_entry(
                event,
                f"{furnace.name} requests {grade} — no matching scrap in yard.",
                {"furnace_id": furnace_id, "grade": grade, "status": "NO_STOCK"},
            )
        
        source_bay, source_slot = result
        
        # Schedule crane dispatch to furnace
        self.queue.push(SimEvent(
            timestamp=event.timestamp,
            event_type=EventType.CRANE_DISPATCH_FURNACE,
            entity_id=furnace_id,
            payload={
                "furnace_id": furnace_id,
                "furnace_coords": list(furnace.coordinates),
                "furnace_name": furnace.name,
                "grade": grade,
                "source_bay_id": source_bay.bay_id,
                "source_bay_name": source_bay.name,
                "source_bay_coords": list(source_bay.coordinates),
                "source_slot_index": source_slot.slot_index,
                "batch_weight": source_slot.batch.weight_tons if source_slot.batch else 0,
            },
        ))
        
        return self._make_log_entry(
            event,
            f"{furnace.name} demands {grade}. Source: {source_bay.name} (Slot {source_slot.slot_index})",
            {
                "furnace_id": furnace_id,
                "grade": grade,
                "source_bay_id": source_bay.bay_id,
                "source_bay_name": source_bay.name,
            },
        )
    
    def _handle_crane_dispatch_furnace(self, event: SimEvent) -> EventLogEntry:
        """CRANE_DISPATCH_FURNACE → dispatch crane → schedule FURNACE_LOADED."""
        bay_coords = tuple(event.payload.get("source_bay_coords", [0, 0]))
        furnace_coords = tuple(event.payload.get("furnace_coords", [0, 0]))
        furnace_name = event.payload.get("furnace_name", "")
        bay_name = event.payload.get("source_bay_name", "")
        
        crane = self.crane_dispatcher.get_nearest_available_crane(
            bay_coords, event.timestamp
        )
        
        completion_time = self.crane_dispatcher.dispatch(
            crane, bay_coords, furnace_coords, event.timestamp,
            label=f"{event.payload.get('tons', event.payload.get('batch_weight', ''))}t "
                  f"{event.payload.get('grade', '')} {bay_name} → {furnace_name}",
        )
        
        # Heat lifts drop into the charging bucket on arrival; the bucket is charged
        # once all lifts are in (see _handle_furnace_loaded). Single legacy pulls
        # include the furnace charging time here.
        if event.payload.get("heat_id"):
            furnace_loaded_time = completion_time
        else:
            furnace_loaded_time = completion_time + FURNACE_CHARGE_TIME_S
        
        self.queue.push(SimEvent(
            timestamp=furnace_loaded_time,
            event_type=EventType.FURNACE_LOADED,
            entity_id=event.entity_id,
            payload={**event.payload, "crane_id": crane.crane_id},
        ))
        
        # Schedule crane idle
        self.queue.push(SimEvent(
            timestamp=completion_time,
            event_type=EventType.CRANE_IDLE,
            entity_id=crane.crane_id,
            payload={"crane_id": crane.crane_id},
        ))
        
        lift_note = ""
        if event.payload.get("heat_id"):
            lift_note = (f" [{event.payload['heat_id']} lift {event.payload.get('lift_no')}/"
                         f"{event.payload.get('lifts_total')}: {event.payload.get('tons')}t {event.payload.get('grade')}]")
        return self._make_log_entry(
            event,
            f"{crane.crane_id} dispatched: {bay_name} → {furnace_name}{lift_note}",
            {
                "crane_id": crane.crane_id,
                "source_bay_name": bay_name,
                "furnace_name": furnace_name,
                "eta_seconds": round(completion_time - event.timestamp),
            },
        )
    
    def _handle_furnace_loaded(self, event: SimEvent) -> EventLogEntry:
        """FURNACE_LOADED → remove batch from source bay slot (or record a heat lift)."""
        if event.payload.get("heat_id"):
            return self._handle_heat_lift_loaded(event)
        source_bay_id = event.payload.get("source_bay_id", "")
        source_slot_index = event.payload.get("source_slot_index", 0)
        furnace_name = event.payload.get("furnace_name", "")
        grade = event.payload.get("grade", "")
        batch_weight = event.payload.get("batch_weight", 0)
        
        # Remove batch from bay (marks the bay as draining until it is empty)
        self.placement_engine.withdraw(source_bay_id, source_slot_index, batch_weight)
        
        return self._make_log_entry(
            event,
            f"{furnace_name} charged with {grade} ({batch_weight}t) from {event.payload.get('source_bay_name', '')}",
            {
                "furnace_name": furnace_name,
                "grade": grade,
                "weight_tons": batch_weight,
                "source_bay_id": source_bay_id,
                "status": "CHARGED",
            },
        )
    
    # --- Heat Cycle Handlers (Problem 3) ---

    def _refresh_ages(self) -> None:
        """
        Advances storage_duration_hours of every stored batch to the simulation clock, so the
        oldest-first furnace pulls and FIFO placement protection see real ages. Stock already in the
        yard keeps its starting age and ages from time 0; loads placed during the run start at 0 h.
        """
        now = self.clock.current_time
        for bay in self.placement_engine.yard_state.bays:
            for slot in bay.slots:
                b = slot.batch
                if b is None:
                    continue
                # Not seen yet = already in the yard when the simulation started (time 0);
                # loads placed during the run are registered when placed (_handle_scrap_placed).
                base = self._age_base.setdefault(b.batch_id, (b.storage_duration_hours, 0.0))
                b.storage_duration_hours = round(base[0] + (now - base[1]) / 3600.0, 3)

    def _find_furnace(self, furnace_id: str) -> Optional[Furnace]:
        return next((f for f in self.placement_engine.yard_state.furnaces if f.furnace_id == furnace_id), None)

    def _handle_heat_start(self, event: SimEvent) -> EventLogEntry:
        """HEAT_START → solve recipe on live stock → reserve scrap → dispatch crane lifts."""
        heat_id = event.payload["heat_id"]
        fid = event.payload["furnace_id"]
        attempt = event.payload.get("attempt", 0)
        heat = self.heats.setdefault(heat_id, {"heat_id": heat_id, "furnace_id": fid, "charged": {}})
        heat["attempts"] = attempt
        furnace = self._find_furnace(fid)
        profile = FURNACE_PROFILES.get(fid)
        if furnace is None or profile is None:
            heat["status"] = "CANCELLED"
            return self._make_log_entry(event, f"{heat_id}: furnace {fid} has no profile. Heat cancelled.", {"status": "ERROR"})

        def retry(status: str, reason: str, counts: bool = True) -> EventLogEntry:
            """counts=False: waiting for the furnace itself doesn't use up the scrap-waiting retries."""
            if counts and attempt >= HEAT_MAX_RETRIES:
                heat["status"] = "CANCELLED"
                heat["message"] = f"Cancelled after {attempt} retries: {reason}"
                return self._make_log_entry(
                    event, f"{heat_id} cancelled: {reason}",
                    {"heat_id": heat_id, "furnace_id": fid, "status": "CANCELLED", "action": "Heat Cancelled"},
                )
            self.queue.push(SimEvent(
                timestamp=event.timestamp + HEAT_RETRY_INTERVAL_S,
                event_type=EventType.HEAT_START,
                entity_id=fid,
                payload={**event.payload, "attempt": attempt + 1 if counts else attempt},
            ))
            heat["status"] = status
            heat["message"] = reason
            return self._make_log_entry(
                event,
                f"{heat_id} delayed: {reason} Retrying in {HEAT_RETRY_INTERVAL_S // 60} min"
                + (f" (attempt {attempt + 1}/{HEAT_MAX_RETRIES})." if counts else "."),
                {"heat_id": heat_id, "furnace_id": fid, "status": status, "action": "Heat Delayed"},
            )

        busy_with = self.furnace_active.get(fid)
        if busy_with:
            return retry("WAITING_FURNACE", f"{fid} is still processing {busy_with}.", counts=False)

        self._refresh_ages()
        overrides = stock_overrides(self.placement_engine.yard_state)
        recipe = optimize_recipe(profile, yard_availability(self.placement_engine.yard_state),
                                 safety_margin=self.recipe_safety_margin, overrides=overrides)
        self._heat_overrides[heat_id] = overrides
        short_note = ""
        if not recipe.feasible and attempt >= HEAT_MAX_RETRIES:
            # Waited long enough: melt a smaller in-spec heat from what the yard has, if possible.
            for frac in SHORT_HEAT_FRACTIONS:
                smaller = optimize_recipe(profile, yard_availability(self.placement_engine.yard_state),
                                          tap_tons=profile.tap_tons * frac,
                                          safety_margin=self.recipe_safety_margin, overrides=overrides)
                if smaller.feasible:
                    short_note = (f" Short heat: {smaller.tap_tons:g} t of {profile.tap_tons:g} t "
                                  f"({frac:.0%}) because the yard can't supply a full in-spec charge.")
                    heat["short_heat_fraction"] = frac
                    recipe = smaller
                    break
        if not recipe.feasible:
            short = ", ".join(f"{t}t {g}" for g, t in recipe.shortfall.items()) or "no compliant blend"
            heat["recipe"] = recipe.model_dump()
            return retry("WAITING_FOR_SCRAP", f"Yard short of {short}.")

        # Reserve the scrap now (lifted out of the bays) so concurrent heats can't double-book it.
        lifts = []
        for comp in recipe.components:
            planned, _missing = plan_withdrawals(
                self.placement_engine.yard_state, comp.grade, comp.tons, furnace, CRANE_LIFT_CAPACITY_TONS
            )
            for pl in planned:
                bay = self.placement_engine.get_bay(pl.bay_id)
                taken, _ = self.placement_engine.withdraw(pl.bay_id, pl.slot_index, pl.tons)
                if taken > 0:
                    lifts.append((pl, taken, bay))

        self.furnace_active[fid] = heat_id
        heat.update({
            "status": "CHARGING",
            "recipe": recipe.model_dump(),
            "lifts_total": len(lifts),
            "lifts_done": 0,
            "charged": {},
            "actual_start_str": self.clock.format_elapsed(),
            "actual_start_s": self.clock.current_time,
            "message": "",
        })
        for i, (pl, taken, bay) in enumerate(lifts, start=1):
            self.queue.push(SimEvent(
                timestamp=event.timestamp,
                event_type=EventType.CRANE_DISPATCH_FURNACE,
                entity_id=fid,
                payload={
                    "heat_id": heat_id,
                    "lift_no": i,
                    "lifts_total": len(lifts),
                    "furnace_id": fid,
                    "furnace_coords": list(furnace.coordinates),
                    "furnace_name": furnace.name,
                    "grade": pl.grade,
                    "tons": taken,
                    "batch_id": pl.batch_id,
                    "source_bay_id": pl.bay_id,
                    "source_bay_name": pl.bay_name,
                    "source_bay_coords": list(bay.coordinates),
                    "source_slot_index": pl.slot_index,
                },
            ))
        blend = ", ".join(f"{c.tons}t {c.grade}" for c in recipe.components)
        return self._make_log_entry(
            event,
            f"{heat_id} charging started on {furnace.name}: recipe {blend} → {len(lifts)} crane lifts "
            f"(Rs {recipe.cost_per_liquid_ton:,.0f}/t liquid).{short_note}",
            {"heat_id": heat_id, "furnace_id": fid, "status": "CHARGING", "lifts": len(lifts),
             "action": "Heat Charging"},
        )

    def _handle_heat_lift_loaded(self, event: SimEvent) -> EventLogEntry:
        heat_id = event.payload["heat_id"]
        heat = self.heats[heat_id]
        grade = event.payload.get("grade", "")
        tons = float(event.payload.get("tons", 0.0))
        heat["charged"][grade] = round(heat["charged"].get(grade, 0.0) + tons, 3)
        heat["lifts_done"] += 1
        done, total = heat["lifts_done"], heat["lifts_total"]
        if done >= total:
            self.queue.push(SimEvent(
                timestamp=event.timestamp + FURNACE_CHARGE_TIME_S,
                event_type=EventType.HEAT_MELT_START,
                entity_id=heat["furnace_id"],
                payload={"heat_id": heat_id, "furnace_id": heat["furnace_id"]},
            ))
        return self._make_log_entry(
            event,
            f"{heat_id} lift {done}/{total}: {tons}t {grade} from {event.payload.get('source_bay_name', '')} "
            f"dropped into charging bucket" + (" — bucket full, charging furnace." if done >= total else "."),
            {"heat_id": heat_id, "grade": grade, "weight_tons": tons, "status": "CHARGED",
             "source_bay_id": event.payload.get("source_bay_id"), "action": "Heat Lift Loaded"},
        )

    def _handle_heat_melt_start(self, event: SimEvent) -> EventLogEntry:
        heat_id = event.payload["heat_id"]
        heat = self.heats[heat_id]
        profile = FURNACE_PROFILES[heat["furnace_id"]]
        heat["status"] = "MELTING"
        self.queue.push(SimEvent(
            timestamp=event.timestamp + profile.melt_minutes * 60.0,
            event_type=EventType.HEAT_REFINE_START,
            entity_id=heat["furnace_id"],
            payload=event.payload,
        ))
        total = round(sum(heat["charged"].values()), 1)
        return self._make_log_entry(
            event,
            f"{heat_id}: {total}t charged, power on — melting ({profile.melt_minutes:g} min).",
            {"heat_id": heat_id, "status": "MELTING", "action": "Heat Melting"},
        )

    def _handle_heat_refine_start(self, event: SimEvent) -> EventLogEntry:
        heat_id = event.payload["heat_id"]
        heat = self.heats[heat_id]
        profile = FURNACE_PROFILES[heat["furnace_id"]]
        heat["status"] = "REFINING"
        self.queue.push(SimEvent(
            timestamp=event.timestamp + (profile.refine_minutes + profile.tap_minutes) * 60.0,
            event_type=EventType.HEAT_TAPPED,
            entity_id=heat["furnace_id"],
            payload=event.payload,
        ))
        return self._make_log_entry(
            event,
            f"{heat_id}: flat bath — refining and sampling chemistry ({profile.refine_minutes:g} min), then tapping.",
            {"heat_id": heat_id, "status": "REFINING", "action": "Heat Refining"},
        )

    def _handle_heat_tapped(self, event: SimEvent) -> EventLogEntry:
        heat_id = event.payload["heat_id"]
        heat = self.heats[heat_id]
        fid = heat["furnace_id"]
        profile = FURNACE_PROFILES[fid]
        chem, liquid = compute_chemistry(heat["charged"], self._heat_overrides.get(heat_id))
        checks = check_spec(chem, profile)
        spec_ok = all(c.ok for c in checks)
        heat.update({
            "status": "TAPPED" if spec_ok else "TAPPED_OFF_SPEC",
            "chemistry": {el: round(v, 4) for el, v in chem.items()},
            "spec_checks": [c.model_dump() for c in checks],
            "spec_ok": spec_ok,
            "liquid_tons": round(liquid, 2),
            "tap_time_str": self.clock.format_elapsed(),
            "tap_s": self.clock.current_time,
        })
        self.furnace_active[fid] = None
        summary = ", ".join(f"{c.element} {c.value}%" for c in checks)
        return self._make_log_entry(
            event,
            f"{heat_id} tapped: {round(liquid, 1)}t liquid {profile.steel_grade} — "
            f"{'IN SPEC' if spec_ok else 'OFF SPEC'} ({summary}).",
            {"heat_id": heat_id, "furnace_id": fid, "status": heat["status"], "liquid_tons": round(liquid, 2),
             "action": "Heat Tapped"},
        )

    def _handle_crane_idle(self, event: SimEvent) -> EventLogEntry:
        """CRANE_IDLE → update crane status."""
        crane_id = event.payload.get("crane_id", "")
        for crane in self.crane_dispatcher.cranes:
            # Only idle if no later job was queued on this crane in the meantime.
            if crane.crane_id == crane_id and crane.available_at <= event.timestamp + 1e-6:
                crane.status = "IDLE"
                break
        
        return self._make_log_entry(
            event,
            f"{crane_id} is now idle and available.",
            {"crane_id": crane_id, "status": "IDLE"},
        )
    
    def _handle_unknown(self, event: SimEvent) -> EventLogEntry:
        """Fallback handler for unrecognized event types."""
        return self._make_log_entry(
            event,
            f"Unknown event type: {event.event_type}",
            {},
        )
    
    def get_status(self) -> dict:
        """Get current simulation status for API."""
        pending_list = []
        for ev in self.queue.peek_all():
            hrs = int(ev.timestamp // 3600)
            mins = int((ev.timestamp % 3600) // 60)
            secs = int(ev.timestamp % 60)
            ev_name = ev.event_type.value.replace("_", " ").title()
            desc = ev.payload.get("grade", "") or ev.entity_id
            pending_list.append({
                "timestamp": ev.timestamp,
                "formatted_time": f"{hrs:02d}:{mins:02d}:{secs:02d}",
                "event_type": ev.event_type.value,
                "event_name": ev_name,
                "entity_id": ev.entity_id,
                "description": desc,
            })

        return {
            "running": self._running,
            "current_time": self.clock.current_time,
            "formatted_time": self.clock.format_elapsed(),
            "wall_time": self.clock.format_wall_time(),
            "pending_events": self.queue.pending_count(),
            "processed_events": len(self.event_log),
            "cranes": self.crane_dispatcher.get_all_states(self.clock.current_time),
            "trucks": list(self.trucks.values()),
            "heats": sorted(self.heats.values(), key=lambda h: h.get("planned_start", 0.0)),
            "furnace_states": {
                f.furnace_id: {
                    "heat_id": self.furnace_active.get(f.furnace_id),
                    "status": (self.heats[self.furnace_active[f.furnace_id]]["status"]
                               if self.furnace_active.get(f.furnace_id) else "IDLE"),
                }
                for f in self.placement_engine.yard_state.furnaces
            },
            "pending_queue": pending_list,
            "last_event": self.event_log[-1].to_dict() if self.event_log else None,
        }
    
    def get_log(self) -> List[dict]:
        """Get all processed event log entries as dicts."""
        return [e.to_dict() for e in self.event_log]
    
    def reset(self) -> None:
        """Reset the simulation to initial state."""
        self.queue = EventQueue()
        self.clock = SimulationClock()
        self.crane_dispatcher = CraneDispatcher()
        self.event_log = []
        self._running = False
        self._truck_counter = 0
        self.trucks = {}
        self.heats = {}
        self.recipe_safety_margin = 0.0
        self._heat_overrides = {}
        self._age_base = {}
        self.furnace_active = {}

