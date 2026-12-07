"""
Grading pipeline evaluation (Problem 1).

1. Classifier accuracy: per-category precision / recall, grade accuracy, confusion
   matrix and abstention (low-confidence) rate on a labelled image set.
   - Default: synthetic loads (vision/synthetic.py) with photographic perturbations
     (brightness, colour cast, blur, noise, zoom). This measures robustness of the
     heuristic to imaging conditions, NOT accuracy on real loads.
   - `--data DIR`: real labelled photos in DIR/<GRADE>/*.jpg (folder name = true grade).
2. Multi-photo fusion: the same loads classified from 1 photo vs 3 photos fused.
3. Gate decisions: expected outcome per load type (accept / hold / downgrade).
4. Grading sanity: rust and dirt deductions grow with the defect; value never exceeds
   the gross value; spectrometer readings override estimated chemistry.

    python3 -m problem2.evaluation.grading_eval --per-kind 30
"""

import argparse
import io
import json
import random
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from PIL import Image, ImageEnhance, ImageFilter
from pydantic import BaseModel

from problem2.core.furnace_specs import SCRAP_GRADES
from problem2.core.models import MetalCategory
from problem2.vision.audit import GateManifest, audit_image
from problem2.vision.classifier import get_classifier
from problem2.vision.grading import fuse_detections
from problem2.vision.synthetic import synthetic_image

DEFAULT_REPORT_DIR = Path(__file__).resolve().parent / "reports"
LOW_CONFIDENCE = 0.55

# Synthetic kind -> (true category, true grade); None = no metal load (should abstain).
LABELS: Dict[str, Optional[Tuple[MetalCategory, str]]] = {
    "clean_hms": (MetalCategory.FERROUS_CARBON, "HMS-1"),
    "rusty_hms": (MetalCategory.FERROUS_CARBON, "HMS-2"),
    "oily_turnings": (MetalCategory.FERROUS_CARBON, "TURNINGS_OILY"),
    "cast_iron": (MetalCategory.CAST_IRON, "CAST_IRON"),
    "sponge_iron": (MetalCategory.DRI, "SPONGE_IRON"),
    "stainless": (MetalCategory.STAINLESS_STEEL, "SS-304"),
    "copper_wire": (MetalCategory.NON_FERROUS_COPPER, "CU_BERRY"),
    "aluminium": (MetalCategory.NON_FERROUS_ALUMINUM, "AL_EXTRUSION"),
    "copper_in_hms": (MetalCategory.FERROUS_CARBON, "HMS-1"),
    "empty_ground": None,
}

# Load type -> (declared grade, expected decision set) for the gate-decision check.
DECISION_CASES: Dict[str, Tuple[str, set]] = {
    "clean_hms": ("HMS-1", {"ACCEPT"}),
    "rusty_hms": ("HMS-1", {"ACCEPT_WITH_CORRECTIONS"}),
    "copper_in_hms": ("HMS-1", {"HOLD_FOR_INSPECTION"}),
    "copper_wire": ("HMS-1", {"HOLD_FOR_INSPECTION"}),
    "sponge_iron": ("SPONGE_IRON", {"ACCEPT"}),
    "cast_iron": ("CAST_IRON", {"ACCEPT"}),
    "empty_ground": ("HMS-1", {"HOLD_FOR_INSPECTION"}),
}


def perturb(img: Image.Image, rng: random.Random) -> Image.Image:
    """Random photographic conditions: exposure, colour cast, blur, sensor noise, zoom."""
    img = ImageEnhance.Brightness(img).enhance(rng.uniform(0.7, 1.3))
    img = ImageEnhance.Contrast(img).enhance(rng.uniform(0.8, 1.2))
    r, g, b = img.split()
    cast = rng.uniform(-12, 12)  # warm/cool white balance
    r = r.point(lambda v: max(0, min(255, int(v + cast))))
    b = b.point(lambda v: max(0, min(255, int(v - cast))))
    img = Image.merge("RGB", (r, g, b))
    if rng.random() < 0.5:
        img = img.filter(ImageFilter.GaussianBlur(rng.uniform(0.3, 1.5)))
    if rng.random() < 0.5:
        w, h = img.size
        z = rng.uniform(0.6, 0.9)
        cw, ch = int(w * z), int(h * z)
        x, y = rng.randint(0, w - cw), rng.randint(0, h - ch)
        img = img.crop((x, y, x + cw, y + ch)).resize((w, h))
    if rng.random() < 0.5:
        noise = Image.effect_noise(img.size, rng.uniform(5, 25)).convert("RGB")
        img = Image.blend(img, noise, 0.08)
    return img


def _jpeg(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=88)
    return buf.getvalue()


class ClassMetrics(BaseModel):
    label: str
    support: int
    precision: float
    recall: float


class AccuracyResult(BaseModel):
    source: str
    samples: int
    category_accuracy: float
    grade_accuracy: float
    abstain_rate: float
    accuracy_when_confident: float
    empty_frames_abstained: Optional[float] = None
    per_class: List[ClassMetrics]
    confusion: Dict[str, Dict[str, int]]


def _metrics(source: str, rows: List[Tuple[Optional[str], Optional[str], str, str, float]]) -> AccuracyResult:
    """rows: (true_category | None, true_grade | None, predicted_category, predicted_grade, confidence)."""
    labelled = [r for r in rows if r[0] is not None]
    empties = [r for r in rows if r[0] is None]
    confusion: Dict[str, Dict[str, int]] = {}
    for t, _, p, _, _ in labelled:
        confusion.setdefault(t, {})
        confusion[t][p] = confusion[t].get(p, 0) + 1
    cats = sorted({r[0] for r in labelled} | {r[2] for r in labelled})
    per = []
    for c in cats:
        tp = sum(1 for r in labelled if r[0] == c and r[2] == c)
        pred = sum(1 for r in labelled if r[2] == c)
        sup = sum(1 for r in labelled if r[0] == c)
        if sup or pred:
            per.append(ClassMetrics(label=c, support=sup, precision=round(tp / pred, 3) if pred else 0.0,
                                    recall=round(tp / sup, 3) if sup else 0.0))
    confident = [r for r in labelled if r[4] >= LOW_CONFIDENCE]
    n = len(labelled) or 1
    return AccuracyResult(
        source=source, samples=len(rows),
        category_accuracy=round(sum(1 for r in labelled if r[0] == r[2]) / n, 3),
        grade_accuracy=round(sum(1 for r in labelled if r[1] == r[3]) / n, 3),
        abstain_rate=round(sum(1 for r in labelled if r[4] < LOW_CONFIDENCE) / n, 3),
        accuracy_when_confident=round(sum(1 for r in confident if r[0] == r[2]) / len(confident), 3)
        if confident else 0.0,
        empty_frames_abstained=round(sum(1 for r in empties if r[4] < LOW_CONFIDENCE) / len(empties), 3)
        if empties else None,
        per_class=per, confusion=confusion,
    )


def synthetic_accuracy(per_kind: int, photos: int, seed: int = 0) -> AccuracyResult:
    rng = random.Random(seed)
    clf = get_classifier()
    rows = []
    for kind, label in LABELS.items():
        for i in range(per_kind):
            load_seed = rng.randrange(1_000_000)
            dets = [clf.classify(perturb(synthetic_image(kind, seed=load_seed + k), rng)) for k in range(photos)]
            det = fuse_detections(dets)
            rows.append((label[0].value if label else None, label[1] if label else None,
                         det.category.value, det.grade, det.confidence))
    return _metrics(f"synthetic x{photos} photo(s)", rows)


def folder_accuracy(root: Path) -> AccuracyResult:
    """Real labelled photos: root/<GRADE>/*.{jpg,jpeg,png}."""
    clf = get_classifier()
    rows = []
    for gdir in sorted(p for p in root.iterdir() if p.is_dir()):
        spec = SCRAP_GRADES.get(gdir.name)
        if spec is None:
            continue
        for f in sorted(gdir.iterdir()):
            if f.suffix.lower() not in (".jpg", ".jpeg", ".png"):
                continue
            det = clf.classify(Image.open(f).convert("RGB"))
            rows.append((spec.category.value, gdir.name, det.category.value, det.grade, det.confidence))
    return _metrics(f"labelled photos in {root}", rows)


class DecisionResult(BaseModel):
    load: str
    expected: List[str]
    correct_rate: float
    outcomes: Dict[str, int]


def decision_check(per_kind: int, seed: int = 0, photos: int = 1) -> List[DecisionResult]:
    rng = random.Random(seed + 1)
    out = []
    for kind, (grade, expected) in DECISION_CASES.items():
        density = SCRAP_GRADES[grade].bulk_density_t_m3
        outcomes: Dict[str, int] = {}
        for _ in range(per_kind):
            tons = rng.uniform(15, 30)
            m = GateManifest(declared_grade=grade, declared_weight_tons=round(tons, 1),
                             declared_volume_m3=round(tons / density, 1), radiation_cpm=45)
            load_seed = rng.randrange(1_000_000)
            imgs = [_jpeg(perturb(synthetic_image(kind, seed=load_seed + k), rng)) for k in range(photos)]
            d = audit_image(imgs[0], m, extra_images=imgs[1:]).decision
            outcomes[d] = outcomes.get(d, 0) + 1
        out.append(DecisionResult(load=kind, expected=sorted(expected),
                                  correct_rate=round(sum(n for d, n in outcomes.items() if d in expected) / per_kind, 3),
                                  outcomes=outcomes))
    return out


class SanityCheck(BaseModel):
    name: str
    passed: bool
    detail: str


def grading_sanity() -> List[SanityCheck]:
    checks = []
    m = GateManifest(declared_grade="HMS-1", declared_weight_tons=25.0, declared_volume_m3=23.0, radiation_cpm=45)
    clean = audit_image(_jpeg(synthetic_image("clean_hms", seed=1)), m).grading
    rusty = audit_image(_jpeg(synthetic_image("rusty_hms", seed=1)), m).grading
    rust = lambda g: sum(d.pct for d in g.deductions if d.code == "RUST")
    checks.append(SanityCheck(name="Rust deduction grows with rust", passed=rust(rusty) > rust(clean),
                              detail=f"clean {rust(clean):.2f}% vs rusty {rust(rusty):.2f}%"))
    checks.append(SanityCheck(name="Net value <= gross value", passed=all(
        g.net_value <= g.gross_value + 1e-6 for g in (clean, rusty)), detail="clean and rusty HMS loads"))
    sp = audit_image(_jpeg(synthetic_image("clean_hms", seed=1)),
                     m.model_copy(update={"spectro_reading": {"P": 0.021, "Cu": 0.15}})).grading
    checks.append(SanityCheck(name="Spectrometer overrides chemistry",
                              passed=sp.chemistry_source == "spectrometer" and sp.estimated_chemistry["P"] == 0.021,
                              detail=f"source={sp.chemistry_source}, P={sp.estimated_chemistry['P']}"))
    dri = GateManifest(declared_grade="SPONGE_IRON", declared_weight_tons=30.0, declared_volume_m3=17.6, radiation_cpm=45)
    lo = audit_image(_jpeg(synthetic_image("sponge_iron", seed=1)), dri.model_copy(update={"dri_metallization_pct": 84})).grading
    hi = audit_image(_jpeg(synthetic_image("sponge_iron", seed=1)), dri.model_copy(update={"dri_metallization_pct": 92})).grading
    checks.append(SanityCheck(name="Low metallization lowers value and yield",
                              passed=lo.net_value < hi.net_value and lo.estimated_yield < hi.estimated_yield,
                              detail=f"84%: Rs {lo.net_value:,.0f}, yield {lo.estimated_yield}; "
                                     f"92%: Rs {hi.net_value:,.0f}, yield {hi.estimated_yield}"))
    return checks


class GradingReport(BaseModel):
    accuracy: List[AccuracyResult]
    decisions: List[DecisionResult]
    decisions_3_photos: List[DecisionResult] = []
    sanity: List[SanityCheck]


def run_evaluation(per_kind: int = 30, data: Optional[Path] = None, seed: int = 0) -> GradingReport:
    acc = [synthetic_accuracy(per_kind, 1, seed), synthetic_accuracy(per_kind, 3, seed)]
    if data:
        acc.append(folder_accuracy(data))
    n = max(5, per_kind // 2)
    return GradingReport(accuracy=acc, decisions=decision_check(n, seed), decisions_3_photos=decision_check(n, seed, 3),
                         sanity=grading_sanity())


def to_markdown(r: GradingReport) -> str:
    lines = ["# Grading pipeline evaluation", "",
             "- Synthetic images are procedural colour/texture patterns with random photographic conditions "
             "(exposure, white balance, blur, noise, zoom). Results show robustness of the heuristic "
             "classifier to imaging conditions, **not** accuracy on real gate photos. Run with `--data DIR` "
             "on labelled real photos for that.", ""]
    lines += ["## Classifier accuracy", "",
              "| Source | Samples | Category acc. | Grade acc. | Abstained (low confidence) | Acc. when confident "
              "| Empty frames abstained |", "|---|---|---|---|---|---|---|"]
    for a in r.accuracy:
        empty = f"{a.empty_frames_abstained:.0%}" if a.empty_frames_abstained is not None else "-"
        lines.append(f"| {a.source} | {a.samples} | {a.category_accuracy:.1%} | {a.grade_accuracy:.1%} | "
                     f"{a.abstain_rate:.1%} | {a.accuracy_when_confident:.1%} | {empty} |")
    for a in r.accuracy:
        lines += ["", f"### {a.source}: per category", "", "| Category | Support | Precision | Recall |",
                  "|---|---|---|---|"]
        lines += [f"| {c.label} | {c.support} | {c.precision:.2f} | {c.recall:.2f} |" for c in a.per_class]
        cols = sorted({p for row in a.confusion.values() for p in row})
        lines += ["", "Confusion (rows = true, columns = predicted):", "",
                  "| true \\ predicted | " + " | ".join(cols) + " |", "|---|" + "---|" * len(cols)]
        for t in sorted(a.confusion):
            lines.append(f"| {t} | " + " | ".join(str(a.confusion[t].get(c, 0)) for c in cols) + " |")
    lines += ["", "## Gate decisions", "",
              "Full audit (manifest + image) on perturbed synthetic loads; 'Correct' = share of loads that got "
              "the expected decision.", "",
              "| Load | Expected | Correct (1 photo) | Correct (3 photos) | Outcomes (1 photo) | Outcomes (3 photos) |",
              "|---|---|---|---|---|---|"]
    three = {d.load: d for d in r.decisions_3_photos}
    fmt = lambda d: ", ".join(f"{k} {v}" for k, v in sorted(d.outcomes.items())) if d else "-"
    for d in r.decisions:
        t = three.get(d.load)
        lines.append(f"| {d.load} | {', '.join(d.expected)} | {d.correct_rate:.0%} | "
                     f"{f'{t.correct_rate:.0%}' if t else '-'} | {fmt(d)} | {fmt(t)} |")
    lines += ["", "## Grading sanity checks", "", "| Check | Result | Detail |", "|---|---|---|"]
    lines += [f"| {c.name} | {'pass' if c.passed else 'FAIL'} | {c.detail} |" for c in r.sanity]
    return "\n".join(lines) + "\n"


def main(argv: Optional[List[str]] = None) -> None:
    ap = argparse.ArgumentParser(description="Evaluate the gate grading pipeline.")
    ap.add_argument("--per-kind", type=int, default=30, help="synthetic loads per load type")
    ap.add_argument("--data", type=Path, help="folder of real labelled photos: DIR/<GRADE>/*.jpg")
    ap.add_argument("--out", type=Path, default=DEFAULT_REPORT_DIR / "grading_eval.md")
    args = ap.parse_args(argv)
    t0 = time.perf_counter()
    report = run_evaluation(args.per_kind, args.data)
    md = to_markdown(report)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(md)
    args.out.with_suffix(".json").write_text(json.dumps(report.model_dump(), indent=2) + "\n")
    print(md)
    print(f"Wrote {args.out} and {args.out.with_suffix('.json')} in {time.perf_counter() - t0:.1f}s")


if __name__ == "__main__":
    main()
