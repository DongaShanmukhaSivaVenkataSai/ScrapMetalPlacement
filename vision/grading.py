"""
Commercial grading of an incoming load (Problem 1: "estimate grade, volume, weight,
type of metal").

The gate audit (audit.py) decides *whether* a load is accepted and under which
grade. Grading then decides *what it is worth and what it will do in the furnace*:

1. Fuse several photos of one truck (per-image classification + averaged features).
2. Apply the grade rules: rust / dirt / moisture / metallization deductions
   (the one-grade downgrade on heavy rust is decided by the audit, using DOWNGRADE).
3. Value the load at the local grade price (Rs/t) on the payable (net) weight.
4. Estimate the load's chemistry and metallic yield, from the best source available:
   spectrometer reading > supplier certificate (sponge iron) > image-adjusted grade
   average > grade average. The estimate travels with the batch to the recipe optimizer.

All rule thresholds and factors below are ASSUMPTIONS (typical trade practice), not
the plant's purchase terms; replace them with the purchase contract's quality clauses.
"""

import statistics
from typing import Dict, List, Optional, Tuple

from pydantic import BaseModel, Field

from problem2.core.furnace_specs import ELEMENTS, SCRAP_GRADES
from problem2.core.models import MetalCategory
from problem2.vision.classifier import CategoryScore, Detection
from problem2.vision.features import ImageFeatures

# --- Grade rules (ASSUMED) ---
RUST_ALLOWANCE = 0.15            # visible rust share with no deduction
RUST_DEDUCTION_PER_PCT = 0.20    # % weight deducted per % rust above the allowance
RUST_DEDUCTION_CAP = 8.0         # %
DIRT_ALLOWANCE = 0.10            # non-metal share of the frame with no deduction
DIRT_DEDUCTION_PER_PCT = 0.50
DIRT_DEDUCTION_CAP = 10.0
TURNINGS_MOISTURE_PCT = 3.0      # standard moisture/oil deduction on turnings
DRI_MIN_METALLIZATION = 88.0     # supplier spec minimum (typical coal-based DRI)
DRI_DEDUCTION_PER_PCT = 1.0      # % value per % metallization below the minimum
DRI_NOMINAL_METALLIZATION = 90.0

# Image -> chemistry adjustments (ASSUMED)
CU_PER_COPPER_SURFACE = 0.20     # +% Cu in the steel per 1% copper-tone surface
YIELD_LOSS_PER_RUST = 0.08       # metallic yield lost per unit rust share

# Features where one photo showing the defect is enough (max over photos, not the mean).
CONTAMINATION_FEATURES = {"copper_ratio", "brass_ratio"}

DOWNGRADE = {
    "PUNCHING": "MELTING", "END_CUT": "MELTING", "STRUCTURE": "HMS-1", "HMS-1": "HMS-2",
    "MELTING": "LIGHT_MIXED", "HMS-2": "LIGHT_MIXED",
}


class Deduction(BaseModel):
    code: str
    pct: float = Field(..., description="% of weight (or value for METALLIZATION) deducted")
    basis: str = Field("weight", description="weight or value")
    reason: str


class GradingResult(BaseModel):
    grade: str
    grade_confidence: float
    images_used: int
    image_agreement: float = Field(..., description="Share of images whose top category matches the fused one")
    quality_score: float = Field(..., description="100 minus all deductions (%)")
    deductions: List[Deduction]
    gross_weight_tons: Optional[float] = None
    payable_weight_tons: Optional[float] = None
    price_per_ton: float
    gross_value: Optional[float] = None
    net_value: Optional[float] = None
    estimated_chemistry: Dict[str, float]
    estimated_yield: float
    chemistry_source: str
    notes: List[str] = Field(default_factory=list)


def fuse_detections(dets: List[Detection]) -> Detection:
    """Combines per-image detections of one load: mean class probabilities and mean features."""
    if len(dets) == 1:
        return dets[0]
    cats = {cs.category for d in dets for cs in d.ranking}
    probs = {c: statistics.mean(next((cs.probability for cs in d.ranking if cs.category == c), 0.0) for d in dets)
             for c in cats}
    ranking = sorted((CategoryScore(category=c, probability=round(p, 4)) for c, p in probs.items()),
                     key=lambda cs: -cs.probability)
    top = ranking[0].category
    f0 = dets[0].features

    def combine(k: str):
        vals = [getattr(d.features, k) for d in dets]
        if not isinstance(vals[0], float):
            return vals[0]
        # Contamination counts if any photo shows it; everything else is averaged.
        return round(max(vals) if k in CONTAMINATION_FEATURES else statistics.mean(vals), 4)

    feats = ImageFeatures(**{k: combine(k) for k in f0.model_fields})
    # Grade from the image whose own top category matches, most confident first.
    same = sorted((d for d in dets if d.category == top), key=lambda d: -d.confidence)
    grade = same[0].grade if same else dets[0].grade
    return Detection(
        backend=dets[0].backend + f" x{len(dets)}", category=top, grade=grade,
        confidence=ranking[0].probability, ranking=ranking,
        evidence=[f"{len(dets)} images fused"] + dets[0].evidence, features=feats,
    )


def image_agreement(dets: List[Detection], fused: Detection) -> float:
    return sum(1 for d in dets if d.category == fused.category) / len(dets)


def _estimate_chemistry(grade: str, f: ImageFeatures, spectro: Optional[Dict[str, float]],
                        metallization: Optional[float]) -> Tuple[Dict[str, float], float, str]:
    spec = SCRAP_GRADES[grade]
    chem = dict(spec.chemistry)
    yld = spec.metallic_yield
    if spectro:
        chem.update({el: float(v) for el, v in spectro.items() if el in ELEMENTS})
        source = "spectrometer"
    elif metallization and spec.category == MetalCategory.DRI:
        source = "supplier certificate"
    elif spec.category in (MetalCategory.FERROUS_CARBON, MetalCategory.CAST_IRON):
        if f.copper_ratio > 0:
            chem["Cu"] = chem.get("Cu", 0.0) + CU_PER_COPPER_SURFACE * 100.0 * f.copper_ratio
        source = "image-adjusted grade average"
    else:
        source = "grade average"
    if metallization and spec.category == MetalCategory.DRI:
        yld = min(0.99, yld * metallization / DRI_NOMINAL_METALLIZATION)
    elif spec.category == MetalCategory.FERROUS_CARBON:
        yld = max(0.5, yld - YIELD_LOSS_PER_RUST * max(0.0, f.rust_ratio - RUST_ALLOWANCE))
    return {el: round(v, 4) for el, v in chem.items()}, round(yld, 4), source


def grade_load(
    grade: str,
    det: Detection,
    images_used: int,
    agreement: float,
    weight_tons: Optional[float],
    grade_from_image: bool,
    spectro: Optional[Dict[str, float]] = None,
    dri_metallization_pct: Optional[float] = None,
) -> GradingResult:
    """Grades an accepted load whose grade the audit has settled on."""
    f = det.features
    notes: List[str] = []
    deductions: List[Deduction] = []
    spec = SCRAP_GRADES.get(grade)
    if spec is None:
        raise ValueError(f"unknown grade {grade!r}")

    if spec.category in (MetalCategory.FERROUS_CARBON, MetalCategory.CAST_IRON) and f.rust_ratio > RUST_ALLOWANCE:
        pct = min(RUST_DEDUCTION_CAP, RUST_DEDUCTION_PER_PCT * 100.0 * (f.rust_ratio - RUST_ALLOWANCE))
        deductions.append(Deduction(code="RUST", pct=round(pct, 2),
                                    reason=f"{f.rust_ratio:.0%} visible rust (allowance {RUST_ALLOWANCE:.0%})"))
    metal = f.bright_metal_ratio + f.grey_metal_ratio + f.rust_ratio + f.copper_ratio + f.dark_ratio + f.dull_ratio
    dirt = max(0.0, 1.0 - metal)
    if dirt > DIRT_ALLOWANCE:
        pct = min(DIRT_DEDUCTION_CAP, DIRT_DEDUCTION_PER_PCT * 100.0 * (dirt - DIRT_ALLOWANCE))
        deductions.append(Deduction(code="DIRT", pct=round(pct, 2),
                                    reason=f"~{dirt:.0%} of the frame is not metal (soil, debris, packing)"))
    if grade == "TURNINGS_OILY":
        deductions.append(Deduction(code="MOISTURE", pct=TURNINGS_MOISTURE_PCT,
                                    reason="Standard moisture/oil deduction on turnings"))
    if spec.category == MetalCategory.DRI:
        if dri_metallization_pct is None:
            notes.append("No supplier metallization certificate: sponge iron yield assumed nominal.")
        elif dri_metallization_pct < DRI_MIN_METALLIZATION:
            pct = DRI_DEDUCTION_PER_PCT * (DRI_MIN_METALLIZATION - dri_metallization_pct)
            deductions.append(Deduction(
                code="METALLIZATION", pct=round(pct, 2), basis="value",
                reason=f"Metallization {dri_metallization_pct:g}% below the {DRI_MIN_METALLIZATION:g}% minimum"))

    weight_pct = sum(d.pct for d in deductions if d.basis == "weight")
    value_pct = sum(d.pct for d in deductions if d.basis == "value")
    payable = round(weight_tons * (1 - weight_pct / 100.0), 3) if weight_tons else None
    gross_value = round(weight_tons * spec.price_per_ton, 0) if weight_tons else None
    net_value = round(payable * spec.price_per_ton * (1 - value_pct / 100.0), 0) if payable else None

    chem, yld, source = _estimate_chemistry(grade, f, spectro, dri_metallization_pct)
    confidence = det.confidence if grade_from_image else det.confidence * agreement
    if source == "spectrometer":
        confidence = max(confidence, 0.95)
    return GradingResult(
        grade=grade, grade_confidence=round(confidence, 3), images_used=images_used,
        image_agreement=round(agreement, 3), quality_score=round(max(0.0, 100.0 - weight_pct - value_pct), 1),
        deductions=deductions, gross_weight_tons=weight_tons, payable_weight_tons=payable,
        price_per_ton=spec.price_per_ton, gross_value=gross_value, net_value=net_value,
        estimated_chemistry=chem, estimated_yield=yld, chemistry_source=source, notes=notes,
    )
