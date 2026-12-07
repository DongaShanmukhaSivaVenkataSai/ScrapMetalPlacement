"""Problem 1: gate image classification and audit (synthetic images, not real photos)."""
import base64

import pytest

from problem2.core.engine import ScrapPlacementEngine
from problem2.core.models import MetalCategory
from problem2.simulation.des_engine import DESEngine
from problem2.vision.audit import AuditStore, GateManifest, audit_image
from problem2.vision.classifier import HeuristicClassifier, set_classifier, get_classifier
from problem2.vision.features import ImageDecodeError, decode_image
from problem2.vision.synthetic import synthetic_jpeg


def b64(kind: str) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(synthetic_jpeg(kind)).decode()


@pytest.mark.parametrize(
    "kind,category,grade",
    [
        ("clean_hms", MetalCategory.FERROUS_CARBON, "HMS-1"),
        ("rusty_hms", MetalCategory.FERROUS_CARBON, "HMS-2"),
        ("oily_turnings", MetalCategory.FERROUS_CARBON, "TURNINGS_OILY"),
        ("copper_wire", MetalCategory.NON_FERROUS_COPPER, "CU_BERRY"),
        ("aluminium", MetalCategory.NON_FERROUS_ALUMINUM, "AL_EXTRUSION"),
        ("stainless", MetalCategory.STAINLESS_STEEL, "SS-304"),
        ("cast_iron", MetalCategory.CAST_IRON, "CAST_IRON"),
        ("sponge_iron", MetalCategory.DRI, "SPONGE_IRON"),
    ],
)
def test_classifier_on_synthetic_loads(kind, category, grade):
    det = HeuristicClassifier().classify(decode_image(synthetic_jpeg(kind, seed=3)))
    assert det.category == category
    assert det.grade == grade
    assert abs(sum(r.probability for r in det.ranking) - 1.0) < 1e-3


def test_undecodable_image_is_rejected():
    with pytest.raises(ImageDecodeError):
        decode_image(b"definitely not a jpeg")


def test_clean_load_matching_manifest_is_accepted():
    m = GateManifest(truck_id="T1", declared_grade="HMS-1", declared_weight_tons=28.0,
                     declared_volume_m3=34.0, weighbridge_net_tons=28.3, radiation_cpm=45)
    report = audit_image(synthetic_jpeg("clean_hms"), m)
    assert report.decision == "ACCEPT", [f.code for f in report.findings]
    assert report.corrected_batch.grade == "HMS-1"
    assert report.corrected_batch.weight_tons == 28.3  # weighbridge figure wins
    assert len(report.image_sha256) == 64
    assert report.thumbnail.startswith("data:image/jpeg;base64,")


def test_copper_in_steel_load_is_held():
    m = GateManifest(declared_grade="HMS-1", declared_weight_tons=30.0, declared_volume_m3=37.0)
    report = audit_image(synthetic_jpeg("copper_in_hms"), m)
    codes = {f.code for f in report.findings}
    assert "COPPER_CONTAMINATION" in codes
    assert report.decision == "HOLD_FOR_INSPECTION"


def test_copper_declared_as_steel_is_critical_mismatch():
    m = GateManifest(declared_grade="HMS-1", declared_weight_tons=10.0, declared_volume_m3=6.0)
    report = audit_image(synthetic_jpeg("copper_wire"), m)
    mismatch = next(f for f in report.findings if f.code == "CATEGORY_MISMATCH")
    assert mismatch.severity == "CRITICAL"
    assert report.corrected_batch.metal_category == MetalCategory.NON_FERROUS_COPPER
    assert report.corrected_batch.storage_required.value == "COVERED_SHED"


def test_rusty_hms1_is_downgraded():
    m = GateManifest(declared_grade="HMS-1", declared_weight_tons=25.0, declared_volume_m3=38.0)
    report = audit_image(synthetic_jpeg("rusty_hms"), m)
    assert "HEAVY_RUST" in {f.code for f in report.findings}
    assert report.decision == "ACCEPT_WITH_CORRECTIONS"
    assert report.corrected_batch.grade == "HMS-2"


def test_sponge_iron_truck_is_accepted_into_covered_storage():
    m = GateManifest(declared_grade="SPONGE_IRON", declared_weight_tons=32.0, declared_volume_m3=19.0,
                     radiation_cpm=45)
    report = audit_image(synthetic_jpeg("sponge_iron"), m)
    assert report.decision == "ACCEPT", [f.code for f in report.findings]
    assert report.corrected_batch.metal_category == MetalCategory.DRI
    assert report.corrected_batch.storage_required.value == "COVERED_SHED"


def test_declared_sponge_iron_that_looks_like_cast_iron_keeps_manifest_grade():
    """A photo can't tell DRI from cast iron: keep the declared grade and say so, don't override."""
    m = GateManifest(declared_grade="SPONGE_IRON", declared_weight_tons=30.0, declared_volume_m3=17.6)
    report = audit_image(synthetic_jpeg("cast_iron"), m)
    codes = {f.code for f in report.findings}
    assert "NOT_VISUALLY_CONFIRMED" in codes and "CATEGORY_MISMATCH" not in codes
    assert report.corrected_batch.grade == "SPONGE_IRON"


def test_weighbridge_and_density_checks():
    m = GateManifest(declared_grade="HMS-1", declared_weight_tons=20.0, weighbridge_net_tons=24.0,
                     declared_volume_m3=10.0)  # 24t in 10 m³ = 2.4 t/m³ vs 0.8 typical
    report = audit_image(synthetic_jpeg("clean_hms"), m)
    codes = {f.code for f in report.findings}
    assert {"WEIGHT_DISCREPANCY", "DENSITY_ANOMALY"} <= codes
    assert report.estimated_weight_tons == pytest.approx(11.0)  # 10 m³ x 1.1 t/m³
    assert report.decision == "HOLD_FOR_INSPECTION"


def test_radiation_alarm_rejects_truck():
    m = GateManifest(declared_grade="HMS-1", declared_weight_tons=28.0, declared_volume_m3=34.0,
                     radiation_cpm=400, radiation_background_cpm=50)
    report = audit_image(synthetic_jpeg("clean_hms"), m)
    assert report.decision == "REJECT"
    assert report.corrected_batch is None


def test_empty_frame_is_low_confidence():
    report = audit_image(synthetic_jpeg("empty_ground"), GateManifest())
    assert "LOW_CONFIDENCE" in {f.code for f in report.findings}
    assert report.decision == "HOLD_FOR_INSPECTION"


def test_pluggable_classifier_backend():
    class FakeModel:
        name = "fake-yolo"

        def classify(self, img):
            det = HeuristicClassifier().classify(img)
            return det.model_copy(update={"backend": self.name})

    original = get_classifier()
    try:
        set_classifier(FakeModel())
        report = audit_image(synthetic_jpeg("clean_hms"), GateManifest(declared_grade="HMS-1"))
        assert report.detection.backend == "fake-yolo"
    finally:
        set_classifier(original)


def test_audit_store_persists_jsonl(tmp_path):
    store = AuditStore(path=tmp_path / "audit.jsonl")
    for kind in ("clean_hms", "copper_wire"):
        store.append(audit_image(synthetic_jpeg(kind), GateManifest(truck_id=kind)))
    recent = store.recent(10)
    assert [r.manifest.truck_id for r in recent] == ["copper_wire", "clean_hms"]  # newest first
    assert len((tmp_path / "audit.jsonl").read_text().splitlines()) == 2


# --- Simulation integration ---

def test_des_gate_audit_holds_contaminated_truck_and_places_clean_one():
    engine = ScrapPlacementEngine(state_file=None)
    audits = AuditStore(path=None)
    des = DESEngine(placement_engine=engine, audit_store=audits)
    base = {"metal_category": "FERROUS_CARBON", "grade": "HMS-1", "weight_tons": 28.0,
            "volume_m3": 34.0, "storage_required": "OPEN_YARD"}
    des.schedule_truck_arrivals([
        {**base, "batch_id": "CLEAN", "sample_image": "clean_hms"},
        {**base, "batch_id": "DIRTY", "sample_image": "copper_in_hms"},
    ])
    des.run()

    trucks = list(des.trucks.values())
    assert trucks[0]["status"] == "MOVED_SCRAP"
    assert trucks[1]["status"] == "HELD"
    assert len(audits.recent()) == 2
    placed = [b.batch_id for bay in engine.yard_state.bays for b in bay.batches]
    assert placed == ["CLEAN"]


def test_des_without_image_says_manifest_only():
    engine = ScrapPlacementEngine(state_file=None)
    des = DESEngine(placement_engine=engine)
    des.schedule_truck_arrivals([{"batch_id": "NOIMG", "metal_category": "FERROUS_CARBON", "grade": "HMS-1",
                                  "weight_tons": 20.0, "volume_m3": 20.0}])
    entries = des.run()
    detected = next(e for e in entries if e.event_type == "METAL_DETECTED")
    assert "no gate image" in detected.description


# --- API ---

def test_api_gate_audit_roundtrip(operator_client, viewer_client):
    manifest = {"truck_id": "TRK-9", "declared_grade": "HMS-1", "declared_weight_tons": 28,
                "declared_volume_m3": 34, "radiation_cpm": 40}
    res = operator_client.post("/api/vision/audit", json={"image_b64": b64("clean_hms"), "manifest": manifest})
    assert res.status_code == 200, res.text
    report = res.json()
    assert report["decision"] == "ACCEPT"
    assert report["auditor"] == "operator-user"

    history = viewer_client.get("/api/vision/audits").json()
    assert history[0]["audit_id"] == report["audit_id"]

    # Viewers can't run audits; garbage images are a 400, not a 500.
    assert viewer_client.post("/api/vision/audit", json={"image_b64": b64("clean_hms")}).status_code == 403
    bad = operator_client.post("/api/vision/audit", json={"image_b64": "bm90IGFuIGltYWdl"})
    assert bad.status_code == 400


def test_api_sample_images(viewer_client):
    kinds = viewer_client.get("/api/vision/samples").json()["kinds"]
    assert "copper_wire" in kinds
    res = viewer_client.get("/api/vision/samples/copper_wire")
    assert res.status_code == 200 and res.headers["content-type"] == "image/jpeg"
    assert viewer_client.get("/api/vision/samples/../../etc").status_code == 404
