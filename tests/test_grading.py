"""Problem 1 grading: photo fusion, deductions, Rs value, estimated chemistry and its use in recipes."""
import base64

import pytest

from problem2.core.engine import ScrapPlacementEngine
from problem2.core.furnace_specs import FURNACE_PROFILES, SCRAP_GRADES
from problem2.core.models import MetalCategory, ScrapBatch, StorageType
from problem2.core.recipe import compute_chemistry, optimize_recipe, stock_overrides, yard_availability
from problem2.evaluation.grading_eval import grading_sanity, perturb
from problem2.vision.audit import AuditStore, GateManifest, audit_image
from problem2.vision.classifier import HeuristicClassifier
from problem2.vision.features import decode_image
from problem2.vision.grading import fuse_detections, image_agreement
from problem2.vision.synthetic import synthetic_jpeg

HMS = GateManifest(declared_grade="HMS-1", declared_weight_tons=25.0, declared_volume_m3=23.0, radiation_cpm=45)


def b64(kind: str, seed: int = 0) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(synthetic_jpeg(kind, seed=seed)).decode()


def test_accepted_load_is_graded_and_valued():
    r = audit_image(synthetic_jpeg("clean_hms"), HMS)
    g = r.grading
    assert g.grade == "HMS-1" and g.images_used == 1
    assert g.price_per_ton == SCRAP_GRADES["HMS-1"].price_per_ton
    assert g.payable_weight_tons <= 25.0 and g.net_value <= g.gross_value
    assert r.corrected_batch.estimated_chemistry["P"] == pytest.approx(SCRAP_GRADES["HMS-1"].chemistry["P"])
    assert r.corrected_batch.estimated_yield == g.estimated_yield


def test_rejected_load_is_not_graded():
    r = audit_image(synthetic_jpeg("clean_hms"), HMS.model_copy(update={"radiation_cpm": 900}))
    assert r.decision == "REJECT" and r.grading is None


def test_rust_and_turnings_deductions():
    rusty = audit_image(synthetic_jpeg("rusty_hms"), HMS).grading
    assert rusty.grade == "HMS-2"  # downgraded by the audit
    assert next(d for d in rusty.deductions if d.code == "RUST").pct == pytest.approx(8.0)  # capped
    turn = audit_image(synthetic_jpeg("oily_turnings"), GateManifest(
        declared_grade="TURNINGS_OILY", declared_weight_tons=12.0, declared_volume_m3=20.0)).grading
    assert any(d.code == "MOISTURE" for d in turn.deductions)


def test_spectrometer_and_metallization_set_chemistry_source():
    sp = audit_image(synthetic_jpeg("clean_hms"), HMS.model_copy(update={"spectro_reading": {"P": 0.021}})).grading
    assert sp.chemistry_source == "spectrometer" and sp.estimated_chemistry["P"] == 0.021
    assert sp.grade_confidence >= 0.95
    dri = GateManifest(declared_grade="SPONGE_IRON", declared_weight_tons=30.0, declared_volume_m3=17.6,
                       dri_metallization_pct=84.0)
    g = audit_image(synthetic_jpeg("sponge_iron"), dri).grading
    assert g.chemistry_source == "supplier certificate"
    assert any(d.code == "METALLIZATION" and d.basis == "value" for d in g.deductions)
    assert g.estimated_yield < SCRAP_GRADES["SPONGE_IRON"].metallic_yield


def test_photo_fusion_and_disagreement():
    clf = HeuristicClassifier()
    same = [clf.classify(decode_image(synthetic_jpeg("cast_iron", seed=s))) for s in range(3)]
    fused = fuse_detections(same)
    assert fused.category == MetalCategory.CAST_IRON and image_agreement(same, fused) == 1.0
    assert abs(sum(c.probability for c in fused.ranking) - 1.0) < 1e-3
    mixed = audit_image(synthetic_jpeg("clean_hms"), HMS, extra_images=[synthetic_jpeg("copper_wire")])
    assert {"IMAGES_DISAGREE", "COPPER_CONTAMINATION"} <= {f.code for f in mixed.findings}
    assert mixed.images == 2 and mixed.grading.image_agreement == 0.5


def test_one_photo_with_copper_is_enough_to_hold():
    """Contamination is max-fused: copper visible in any photo holds the load."""
    imgs = [synthetic_jpeg("clean_hms", seed=1), synthetic_jpeg("clean_hms", seed=2), synthetic_jpeg("copper_in_hms")]
    r = audit_image(imgs[0], HMS, extra_images=imgs[1:])
    assert r.decision == "HOLD_FOR_INSPECTION"
    assert "COPPER_CONTAMINATION" in {f.code for f in r.findings}


def test_graded_chemistry_reaches_the_recipe():
    """A pile graded with high copper is averaged into stock chemistry and charged more sparingly."""
    engine = ScrapPlacementEngine(state_file=None)
    for i, cu in enumerate([0.22, 0.60]):
        engine.commit_placement(ScrapBatch(
            batch_id=f"G{i}", metal_category=MetalCategory.FERROUS_CARBON, grade="HMS-1", weight_tons=40.0,
            volume_m3=30.0, estimated_chemistry={**SCRAP_GRADES["HMS-1"].chemistry, "Cu": cu}), "BAY-A1")
    engine.commit_placement(ScrapBatch(
        batch_id="D", metal_category=MetalCategory.DRI, grade="SPONGE_IRON", weight_tons=40.0, volume_m3=24.0,
        storage_required=StorageType.COVERED_SHED), "BAY-B1")
    ov = stock_overrides(engine.yard_state)
    assert set(ov) == {"HMS-1"}  # only grades with graded batches
    assert ov["HMS-1"].chemistry["Cu"] == pytest.approx(0.41)
    stock = yard_availability(engine.yard_state)
    p = FURNACE_PROFILES["F3"]
    plain, graded = optimize_recipe(p, stock), optimize_recipe(p, stock, overrides=ov)
    chem, _ = compute_chemistry({c.grade: c.tons for c in graded.components}, ov)
    assert chem["Cu"] <= p.spec["Cu"][1] + 1e-6
    hms = lambda r: next((c.tons for c in r.components if c.grade == "HMS-1"), 0.0)
    assert hms(graded) <= hms(plain)


def test_grading_sanity_checks_pass():
    assert all(c.passed for c in grading_sanity()), [c for c in grading_sanity() if not c.passed]


def test_perturbation_is_seeded():
    import random
    from problem2.vision.synthetic import synthetic_image
    a = perturb(synthetic_image("clean_hms"), random.Random(5)).tobytes()
    b = perturb(synthetic_image("clean_hms"), random.Random(5)).tobytes()
    assert a == b


def test_api_audit_with_extra_photos(operator_client):
    manifest = {"truck_id": "TRK-7", "declared_grade": "HMS-1", "declared_weight_tons": 25,
                "declared_volume_m3": 23, "radiation_cpm": 40, "spectro_reading": {"P": 0.025}}
    res = operator_client.post("/api/vision/audit", json={
        "image_b64": b64("clean_hms"), "extra_images_b64": [b64("clean_hms", 1), b64("clean_hms", 2)],
        "manifest": manifest})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["images"] == 3 and body["grading"]["chemistry_source"] == "spectrometer"
    assert body["corrected_batch"]["estimated_chemistry"]["P"] == 0.025
    too_many = operator_client.post("/api/vision/audit", json={
        "image_b64": b64("clean_hms"), "extra_images_b64": [b64("clean_hms")] * 5, "manifest": manifest})
    assert too_many.status_code == 422


def test_audit_store_reads_records_from_before_new_features(tmp_path):
    """Audits logged before dull_ratio existed still load; an unreadable line is skipped, not fatal."""
    import json
    store = AuditStore(path=tmp_path / "audit.jsonl")
    store.append(audit_image(synthetic_jpeg("clean_hms"), HMS.model_copy(update={"truck_id": "NEW"})))
    old = json.loads(audit_image(synthetic_jpeg("cast_iron"), GateManifest(truck_id="OLD")).model_dump_json())
    del old["detection"]["features"]["dull_ratio"]  # format written by the earlier version
    for key in ("grading", "images"):
        old.pop(key, None)
    with open(tmp_path / "audit.jsonl", "a") as fh:
        fh.write(json.dumps(old) + "\n")
        fh.write('{"audit_id": "broken"}\n')
    recent = store.recent(10)
    assert [r.manifest.truck_id for r in recent] == ["OLD", "NEW"]
    assert recent[0].detection.features.dull_ratio == 0.0 and recent[0].grading is None

