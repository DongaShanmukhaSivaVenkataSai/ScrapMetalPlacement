"""
Scrap category/grade classification from image features.

`HeuristicClassifier` is a transparent rule-based baseline: it scores each metal
family from colour/texture evidence and turns the scores into probabilities.
It cannot see inside a load, measure alloy content, or reliably separate
visually similar families (e.g. stainless vs aluminium), and its confidence
reflects that. For production, train a model on labelled gate photos and plug
it in by implementing `ClassifierBackend` (see `set_classifier`).
"""

import math
from typing import Dict, List, Protocol

from PIL import Image
from pydantic import BaseModel

from problem2.core.models import MetalCategory
from problem2.vision.features import ImageFeatures, extract_features


class CategoryScore(BaseModel):
    category: MetalCategory
    probability: float


class Detection(BaseModel):
    backend: str
    category: MetalCategory
    grade: str
    confidence: float
    ranking: List[CategoryScore]
    evidence: List[str]
    features: ImageFeatures


class ClassifierBackend(Protocol):
    name: str

    def classify(self, img: Image.Image) -> Detection: ...


def _softmax(scores: Dict[MetalCategory, float], temperature: float = 0.12) -> Dict[MetalCategory, float]:
    m = max(scores.values())
    exps = {k: math.exp((v - m) / temperature) for k, v in scores.items()}
    total = sum(exps.values())
    return {k: v / total for k, v in exps.items()}


class HeuristicClassifier:
    name = "heuristic-hsv-v1"

    def classify(self, img: Image.Image) -> Detection:
        f = extract_features(img)
        metal_bright = f.bright_metal_ratio + f.grey_metal_ratio

        scores = {
            # A copper load must be dominated by copper tone; copper specks in a rusty
            # steel load are contamination (flagged by the audit), not a copper load.
            MetalCategory.NON_FERROUS_COPPER: 2.5 * f.copper_ratio + 1.5 * f.brass_ratio - 1.0 * f.rust_ratio,
            MetalCategory.NON_FERROUS_ALUMINUM: 1.1 * f.bright_metal_ratio - 1.5 * f.rust_ratio - 0.3 * f.dark_ratio,
            MetalCategory.STAINLESS_STEEL: 0.6 * f.bright_metal_ratio + 0.5 * f.grey_metal_ratio - 1.5 * f.rust_ratio,
            # Cast iron is dark but blocky (low texture); dark AND busy means oily turnings.
            MetalCategory.CAST_IRON: 1.2 * f.dark_ratio + 0.3 * f.grey_metal_ratio - 1.2 * f.texture - 0.4 * f.rust_ratio,
            MetalCategory.FERROUS_CARBON: (1.2 * f.rust_ratio + 0.4 * f.grey_metal_ratio + 0.2 * f.texture
                                           + 1.5 * f.dark_ratio * f.texture),
            # Sponge iron lumps are matte brown-grey: dull but not black, little bright metal or rust.
            MetalCategory.DRI: (1.5 * f.dull_ratio - 1.2 * f.dark_ratio - 0.6 * f.grey_metal_ratio
                                - 0.8 * f.rust_ratio - 0.5 * f.texture),
            MetalCategory.FERROUS_ALLOY: 0.0,  # not visually separable from carbon steel
        }
        probs = _softmax(scores)
        ranking = sorted(
            (CategoryScore(category=c, probability=round(p, 4)) for c, p in probs.items()),
            key=lambda cs: -cs.probability,
        )
        top = ranking[0].category

        evidence = [
            f"rust {f.rust_ratio:.0%}", f"copper-tone {f.copper_ratio:.0%}", f"brass-tone {f.brass_ratio:.0%}",
            f"bright metal {f.bright_metal_ratio:.0%}", f"grey metal {f.grey_metal_ratio:.0%}",
            f"dark {f.dark_ratio:.0%}", f"dull {f.dull_ratio:.0%}", f"texture {f.texture:.2f}",
        ]
        if metal_bright + f.rust_ratio + f.copper_ratio + f.dark_ratio + f.dull_ratio < 0.25:
            evidence.append("little recognisable metal surface in frame")

        return Detection(
            backend=self.name,
            category=top,
            grade=self._grade_for(top, f),
            confidence=ranking[0].probability,
            ranking=ranking,
            evidence=evidence,
            features=f,
        )

    @staticmethod
    def _grade_for(category: MetalCategory, f: ImageFeatures) -> str:
        if category == MetalCategory.FERROUS_CARBON:
            if f.dark_ratio > 0.30 and f.texture > 0.25:
                return "TURNINGS_OILY"
            if f.texture > 0.35:
                return "MELTING"
            return "HMS-2" if f.rust_ratio > 0.45 else "HMS-1"
        return {
            MetalCategory.STAINLESS_STEEL: "SS-304",
            MetalCategory.DRI: "SPONGE_IRON",
            MetalCategory.CAST_IRON: "CAST_IRON",
            MetalCategory.NON_FERROUS_COPPER: "CU_BERRY",
            MetalCategory.NON_FERROUS_ALUMINUM: "AL_EXTRUSION",
            MetalCategory.FERROUS_ALLOY: "ALLOY",
        }[category]


_backend: ClassifierBackend = HeuristicClassifier()


def get_classifier() -> ClassifierBackend:
    return _backend


def set_classifier(backend: ClassifierBackend) -> None:
    """Swap in a trained model (anything with `.name` and `.classify(img) -> Detection`)."""
    global _backend
    _backend = backend
