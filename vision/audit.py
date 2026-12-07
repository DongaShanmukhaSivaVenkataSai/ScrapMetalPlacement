"""
Gate audit for incoming scrap trucks (Problem 1: "image based detection of the
metal and audit when there is images").

Combines the image classifier (one or more photos per truck) with the truck's
declared manifest and gate sensors, produces findings, a decision, a commercial
grading (deductions, Rs value, estimated chemistry; see grading.py) and a
corrected batch ready for the placement engine. Every audit is appended to a
JSONL audit trail.

What this can and cannot check:
- Image: metal family / grade estimate, rust level, visible copper
  contamination, oily material, image quality.
- Weighbridge (if provided): declared vs measured net weight.
- Density: declared weight vs declared volume x typical bulk density for the
  grade. A large mismatch can indicate hidden heavy items, water, or a
  mis-declared grade; it cannot prove what is inside the load.
- Radiation: only from a portal monitor reading passed in; photos cannot
  detect radioactivity.
- Sealed containers / gas cylinders / explosives are NOT detectable by this
  classifier; they still require a visual inspection by the gate operator.
"""

import hashlib
import logging
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Union

from pydantic import BaseModel, Field

from problem2.core.furnace_specs import SCRAP_GRADES
from problem2.core.models import MetalCategory, PriorityLevel, ScrapBatch, StorageType
from problem2.vision.classifier import Detection, get_classifier
from problem2.vision.features import decode_image, thumbnail_data_url
from problem2.vision.grading import DOWNGRADE, GradingResult, fuse_detections, grade_load, image_agreement

DEFAULT_AUDIT_FILE = Path(__file__).resolve().parent.parent / "data" / "audit_log.jsonl"
log = logging.getLogger(__name__)

MIN_CONFIDENCE = 0.55
RUST_DOWNGRADE_RATIO = 0.45
COPPER_CONTAMINATION_RATIO = 0.05
WEIGHBRIDGE_TOLERANCE = 0.05
DENSITY_TOLERANCE = 0.40
RADIATION_ALARM_FACTOR = 3.0  # alarm above 3x background

FERROUS = {MetalCategory.FERROUS_CARBON, MetalCategory.FERROUS_ALLOY, MetalCategory.CAST_IRON,
           MetalCategory.STAINLESS_STEEL, MetalCategory.DRI}
COVERED_CATEGORIES = {MetalCategory.STAINLESS_STEEL, MetalCategory.NON_FERROUS_COPPER, MetalCategory.DRI}
# Pairs a colour/texture photo cannot reliably tell apart: a declared grade is kept (with a note)
# instead of being overridden by the image.
VISUALLY_AMBIGUOUS = {
    (MetalCategory.DRI, MetalCategory.CAST_IRON),
    (MetalCategory.CAST_IRON, MetalCategory.DRI),
    (MetalCategory.DRI, MetalCategory.FERROUS_CARBON),
}

LIMITATIONS = [
    "Heuristic colour/texture classifier, not a trained model: treat category/grade as a suggestion.",
    "Cannot see inside the load; sealed containers, cylinders and explosives need visual inspection.",
    "Radioactivity is only checked when a portal monitor reading is supplied.",
    "Alloy content (e.g. 304 vs 316, Cu in steel) needs a spectrometer (XRF/LIBS) reading.",
]


class GateManifest(BaseModel):
    truck_id: str = "TRUCK-UNKNOWN"
    supplier: str = ""
    batch_id: Optional[str] = None
    declared_category: Optional[MetalCategory] = None
    declared_grade: Optional[str] = None
    declared_weight_tons: Optional[float] = Field(default=None, gt=0)
    declared_volume_m3: Optional[float] = Field(default=None, gt=0)
    weighbridge_net_tons: Optional[float] = Field(default=None, gt=0)
    radiation_cpm: Optional[float] = Field(default=None, ge=0)
    radiation_background_cpm: float = Field(default=50.0, gt=0)
    production_priority: PriorityLevel = PriorityLevel.MEDIUM
    spectro_reading: Optional[Dict[str, float]] = Field(
        default=None, description="Handheld XRF/LIBS reading, element -> wt% (overrides estimated chemistry)")
    dri_metallization_pct: Optional[float] = Field(
        default=None, gt=0, le=100, description="Sponge iron metallization from the supplier certificate")


class AuditFinding(BaseModel):
    code: str
    severity: str  # INFO, WARNING, CRITICAL
    message: str


class AuditReport(BaseModel):
    audit_id: str
    timestamp: str
    image_sha256: str
    thumbnail: str
    manifest: GateManifest
    detection: Detection
    findings: List[AuditFinding]
    decision: str  # ACCEPT, ACCEPT_WITH_CORRECTIONS, HOLD_FOR_INSPECTION, REJECT
    corrected_batch: Optional[ScrapBatch] = None
    estimated_weight_tons: Optional[float] = None
    limitations: List[str] = Field(default_factory=lambda: list(LIMITATIONS))
    auditor: str = ""
    images: int = 1
    grading: Optional[GradingResult] = None


def _category_for_grade(grade: str) -> Optional[MetalCategory]:
    spec = SCRAP_GRADES.get(grade)
    return spec.category if spec else None


def audit_image(image_bytes: bytes, manifest: GateManifest, auditor: str = "",
                extra_images: Optional[List[bytes]] = None) -> AuditReport:
    """Audits and grades one truck. `extra_images`: more photos of the same load (fused)."""
    all_bytes = [image_bytes] + list(extra_images or [])
    imgs = [decode_image(b) for b in all_bytes]
    img = imgs[0]
    dets = [get_classifier().classify(i) for i in imgs]
    det = fuse_detections(dets)
    agreement = image_agreement(dets, det)
    f = det.features
    findings: List[AuditFinding] = []

    def add(code: str, severity: str, message: str):
        findings.append(AuditFinding(code=code, severity=severity, message=message))

    # --- Image quality ---
    smallest = min(dets, key=lambda d: min(d.features.width, d.features.height)).features
    if min(smallest.width, smallest.height) < 160:
        add("LOW_RESOLUTION", "WARNING",
            f"Image is only {smallest.width}x{smallest.height}px; classification is unreliable.")
    if len(dets) > 1 and agreement < 1.0:
        cats = ", ".join(sorted({d.category.value for d in dets}))
        add("IMAGES_DISAGREE", "WARNING",
            f"Photos of this load look different ({cats}): possible mixed load; check at tipping.")
    if f.mean_brightness < 0.15 or f.mean_brightness > 0.92:
        add("POOR_EXPOSURE", "WARNING", "Image is badly exposed; retake the photo in better light.")
    if det.confidence < MIN_CONFIDENCE:
        add("LOW_CONFIDENCE", "WARNING",
            f"Classifier is unsure ({det.confidence:.0%} {det.category.value}); manual grading required.")

    declared_cat = manifest.declared_category or (
        _category_for_grade(manifest.declared_grade) if manifest.declared_grade else None)
    confident = det.confidence >= MIN_CONFIDENCE

    # --- Category / grade vs manifest ---
    final_cat = declared_cat or det.category
    final_grade = manifest.declared_grade or det.grade
    grade_from_image = not manifest.declared_grade
    if declared_cat and confident and (declared_cat, det.category) in VISUALLY_AMBIGUOUS:
        add("NOT_VISUALLY_CONFIRMED", "INFO",
            f"Image looks like {det.category.value}, which a photo cannot tell apart from the declared "
            f"{declared_cat.value}; keeping the manifest grade. Check with a magnet/sample at tipping.")
    elif declared_cat and confident and det.category != declared_cat:
        severe = declared_cat in FERROUS and det.category not in FERROUS
        add("CATEGORY_MISMATCH", "CRITICAL" if severe else "WARNING",
            f"Manifest declares {declared_cat.value} but the image looks like {det.category.value} "
            f"({det.confidence:.0%}).")
        final_cat, final_grade = det.category, det.grade
        grade_from_image = True
    elif not declared_cat:
        add("NO_MANIFEST_GRADE", "INFO", f"No declared grade; using detected {det.grade} ({det.confidence:.0%}).")

    # --- Contamination ---
    # Bright rust can look copper-toned, so the threshold rises with the rust level.
    copper_threshold = COPPER_CONTAMINATION_RATIO + 0.15 * f.rust_ratio
    if final_cat in FERROUS and f.copper_ratio >= copper_threshold:
        add("COPPER_CONTAMINATION", "CRITICAL",
            f"Visible copper-toned material ({f.copper_ratio:.0%} of image) in a ferrous load. Copper cannot be "
            "refined out of steel: hand-pick before acceptance or reject the load.")
    if final_grade in DOWNGRADE and final_grade != "HMS-2" and f.rust_ratio >= RUST_DOWNGRADE_RATIO:
        add("HEAVY_RUST", "WARNING",
            f"Heavy oxidation ({f.rust_ratio:.0%} rust) lowers metallic yield; downgrade "
            f"{final_grade} → {DOWNGRADE[final_grade]}.")
        final_grade = DOWNGRADE[final_grade]
    if det.grade == "TURNINGS_OILY" and final_cat == MetalCategory.FERROUS_CARBON and final_grade != "TURNINGS_OILY":
        add("OILY_MATERIAL", "WARNING", "Load looks like oily turnings: store under cover and limit furnace share.")
        final_grade = "TURNINGS_OILY"

    # --- Weight checks ---
    weight = manifest.weighbridge_net_tons or manifest.declared_weight_tons
    if manifest.weighbridge_net_tons and manifest.declared_weight_tons:
        diff = (manifest.weighbridge_net_tons - manifest.declared_weight_tons) / manifest.declared_weight_tons
        if abs(diff) > WEIGHBRIDGE_TOLERANCE:
            add("WEIGHT_DISCREPANCY", "WARNING",
                f"Weighbridge {manifest.weighbridge_net_tons}t vs declared {manifest.declared_weight_tons}t "
                f"({diff:+.0%}). Invoice on the weighbridge figure.")

    estimated = None
    spec = SCRAP_GRADES.get(final_grade)
    if spec and manifest.declared_volume_m3:
        estimated = round(manifest.declared_volume_m3 * spec.bulk_density_t_m3, 2)
        if weight:
            ratio = weight / estimated
            if abs(ratio - 1.0) > DENSITY_TOLERANCE:
                add("DENSITY_ANOMALY", "WARNING",
                    f"{weight}t in {manifest.declared_volume_m3}m³ is {ratio:.1f}x the typical {final_grade} bulk "
                    f"density ({spec.bulk_density_t_m3} t/m³): possible hidden heavy items, water, or wrong grade. "
                    "Inspect before tipping.")

    # --- Radiation ---
    if manifest.radiation_cpm is not None:
        limit = manifest.radiation_background_cpm * RADIATION_ALARM_FACTOR
        if manifest.radiation_cpm > limit:
            add("RADIATION_ALARM", "CRITICAL",
                f"Portal monitor {manifest.radiation_cpm:g} cpm exceeds {limit:g} cpm (3x background). "
                "Quarantine the truck and call the radiation safety officer.")
    else:
        add("NO_RADIATION_READING", "INFO", "No portal monitor reading supplied with this audit.")

    # --- Decision ---
    codes = {x.code for x in findings}
    if "RADIATION_ALARM" in codes:
        decision = "REJECT"
    elif any(x.severity == "CRITICAL" for x in findings) or {"LOW_CONFIDENCE", "DENSITY_ANOMALY"} & codes:
        decision = "HOLD_FOR_INSPECTION"
    elif final_grade != (manifest.declared_grade or final_grade) or final_cat != (declared_cat or final_cat) \
            or "WEIGHT_DISCREPANCY" in codes:
        decision = "ACCEPT_WITH_CORRECTIONS"
    else:
        decision = "ACCEPT"

    grading = None
    if decision != "REJECT" and final_grade in SCRAP_GRADES:
        grading = grade_load(
            final_grade, det, images_used=len(dets), agreement=agreement, weight_tons=weight,
            grade_from_image=grade_from_image, spectro=manifest.spectro_reading,
            dri_metallization_pct=manifest.dri_metallization_pct,
        )

    corrected = None
    if decision != "REJECT" and weight:
        volume = manifest.declared_volume_m3 or (round(weight / spec.bulk_density_t_m3, 2) if spec else None)
        if volume:
            covered = final_cat in COVERED_CATEGORIES or (spec is not None and spec.storage == StorageType.COVERED_SHED)
            corrected = ScrapBatch(
                batch_id=manifest.batch_id or f"IN-{manifest.truck_id}",
                metal_category=final_cat,
                grade=final_grade,
                weight_tons=weight,
                volume_m3=volume,
                storage_required=StorageType.COVERED_SHED if covered else StorageType.OPEN_YARD,
                production_priority=manifest.production_priority,
                arrival_timestamp=datetime.now(timezone.utc).isoformat(),
                grade_confidence=grading.grade_confidence if grading else None,
                estimated_chemistry=grading.estimated_chemistry if grading else None,
                estimated_yield=grading.estimated_yield if grading else None,
                chemistry_source=grading.chemistry_source if grading else None,
            )

    return AuditReport(
        audit_id=f"AUD-{uuid.uuid4().hex[:10].upper()}",
        timestamp=datetime.now(timezone.utc).isoformat(),
        image_sha256=hashlib.sha256(b"".join(all_bytes)).hexdigest(),
        thumbnail=thumbnail_data_url(img),
        manifest=manifest,
        detection=det,
        findings=findings,
        decision=decision,
        corrected_batch=corrected,
        estimated_weight_tons=estimated,
        auditor=auditor,
        images=len(dets),
        grading=grading,
    )


class AuditStore:
    """Append-only audit trail (JSON lines). path=None keeps it in memory (tests)."""

    def __init__(self, path: Optional[Union[Path, str]] = DEFAULT_AUDIT_FILE, max_in_memory: int = 500):
        self.path = Path(path) if path else None
        self._memory: List[AuditReport] = []
        self._max = max_in_memory
        self._lock = threading.Lock()

    def append(self, report: AuditReport) -> None:
        with self._lock:
            if self.path:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.path, "a") as fh:
                    fh.write(report.model_dump_json() + "\n")
            else:
                self._memory.append(report)
                self._memory = self._memory[-self._max:]

    def recent(self, limit: int = 20) -> List[AuditReport]:
        with self._lock:
            if not self.path:
                return list(reversed(self._memory[-limit:]))
            if not self.path.exists():
                return []
            lines = self.path.read_text().splitlines()[-limit:]
        reports = []
        for line in reversed(lines):
            if not line.strip():
                continue
            try:
                reports.append(AuditReport.model_validate_json(line))
            except ValueError as e:  # pydantic ValidationError is a ValueError
                # Keep the trail append-only: skip a record this version can't read rather than fail the page.
                log.warning("Skipping unreadable audit record in %s: %s", self.path, str(e).splitlines()[0])
        return reports
