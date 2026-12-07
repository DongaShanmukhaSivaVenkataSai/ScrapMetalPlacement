"""
Synthetic scrap-load images for tests and the dashboard demo.

These are procedurally generated colour/texture patterns, NOT photographs.
They exercise the pipeline end to end; they say nothing about accuracy on
real gate photos.
"""

import io
from typing import Dict, Tuple

import numpy as np
from PIL import Image

# name -> (list of (RGB colour, weight)), noise amplitude, stripe texture strength
_PALETTES: Dict[str, Tuple[list, float, float]] = {
    "rusty_hms": ([((150, 78, 38), 0.55), ((110, 105, 100), 0.35), ((70, 45, 30), 0.10)], 18, 0.0),
    "clean_hms": ([((120, 116, 112), 0.65), ((150, 80, 40), 0.20), ((85, 82, 80), 0.15)], 14, 0.0),
    "copper_wire": ([((225, 110, 55), 0.70), ((200, 90, 40), 0.20), ((90, 60, 40), 0.10)], 16, 0.3),
    "aluminium": ([((215, 218, 222), 0.75), ((175, 178, 182), 0.25)], 8, 0.0),
    "stainless": ([((190, 192, 196), 0.45), ((140, 142, 146), 0.50), ((100, 100, 104), 0.05)], 10, 0.0),
    "sponge_iron": ([((72, 64, 58), 0.45), ((98, 90, 84), 0.35), ((48, 44, 42), 0.20)], 20, 0.0),
    "cast_iron": ([((38, 38, 40), 0.60), ((85, 85, 88), 0.35), ((120, 70, 40), 0.05)], 10, 0.0),
    "oily_turnings": ([((30, 30, 32), 0.55), ((120, 118, 115), 0.35), ((140, 75, 40), 0.10)], 30, 1.0),
    "copper_in_hms": ([((150, 78, 38), 0.45), ((110, 105, 100), 0.35), ((225, 110, 55), 0.20)], 16, 0.0),
    "empty_ground": ([((95, 120, 70), 0.6), ((140, 130, 110), 0.4)], 12, 0.0),
}

KINDS = tuple(_PALETTES)


def synthetic_image(kind: str, size: Tuple[int, int] = (320, 240), seed: int = 0) -> Image.Image:
    palette, noise, stripes = _PALETTES[kind]
    rng = np.random.default_rng(seed)
    w, h = size
    block = 8
    gw, gh = w // block + 1, h // block + 1
    colours = np.array([c for c, _ in palette], dtype=np.float32)
    weights = np.array([p for _, p in palette], dtype=np.float64)
    idx = rng.choice(len(palette), size=(gh, gw), p=weights / weights.sum())
    img = np.kron(colours[idx], np.ones((block, block, 1)))[:h, :w]
    img += rng.normal(0, noise, img.shape)
    if stripes:
        yy = np.arange(h)[:, None] + np.arange(w)[None, :]
        img *= (1.0 + stripes * 0.35 * np.sin(yy * 1.3))[..., None]
    return Image.fromarray(np.clip(img, 0, 255).astype(np.uint8), "RGB")


def synthetic_jpeg(kind: str, seed: int = 0) -> bytes:
    buf = io.BytesIO()
    synthetic_image(kind, seed=seed).save(buf, format="JPEG", quality=90)
    return buf.getvalue()
