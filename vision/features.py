"""
Image feature extraction for scrap loads (Pillow + numpy, no ML framework).

All ratios are fractions of image pixels (0..1). Thresholds are HSV heuristics
tuned for typical daylight yard photos; they are NOT a trained model.
"""

import base64
import io
from typing import Tuple

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import BaseModel

MAX_SIDE = 256
MAX_IMAGE_BYTES = 8 * 1024 * 1024


class ImageFeatures(BaseModel):
    width: int
    height: int
    mean_brightness: float
    mean_saturation: float
    rust_ratio: float          # orange-brown oxide
    copper_ratio: float        # bright, saturated red-orange (copper wire/berry)
    brass_ratio: float         # saturated yellow
    bright_metal_ratio: float  # low saturation, high brightness (aluminium, stainless, fresh cuts)
    grey_metal_ratio: float    # low saturation, mid brightness (mill scale, carbon steel)
    dark_ratio: float          # very dark (cast iron, oil-soaked turnings, shadows)
    # Matte mid-dark brown-grey (sponge iron / DRI lumps). Default 0.0 so audits recorded
    # before this feature existed (audit_log.jsonl) still load.
    dull_ratio: float = 0.0
    texture: float             # mean gradient magnitude 0..1 (shredded/turnings are busy)


class ImageDecodeError(ValueError):
    pass


def decode_image(data: bytes) -> Image.Image:
    if len(data) > MAX_IMAGE_BYTES:
        raise ImageDecodeError(f"Image is larger than {MAX_IMAGE_BYTES // (1024 * 1024)} MB.")
    try:
        img = Image.open(io.BytesIO(data))
        img = ImageOps.exif_transpose(img)
        return img.convert("RGB")
    except (UnidentifiedImageError, OSError) as e:
        raise ImageDecodeError(f"Could not read image: {e}") from e


def decode_base64_image(b64: str) -> Tuple[Image.Image, bytes]:
    """Accepts raw base64 or a data URL (data:image/jpeg;base64,...)."""
    if "," in b64 and b64.strip().startswith("data:"):
        b64 = b64.split(",", 1)[1]
    try:
        raw = base64.b64decode(b64, validate=False)
    except (ValueError, TypeError) as e:
        raise ImageDecodeError("Image is not valid base64.") from e
    return decode_image(raw), raw


def thumbnail_data_url(img: Image.Image, side: int = 120) -> str:
    thumb = img.copy()
    thumb.thumbnail((side, side))
    buf = io.BytesIO()
    thumb.save(buf, format="JPEG", quality=70)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def extract_features(img: Image.Image) -> ImageFeatures:
    small = img.copy()
    small.thumbnail((MAX_SIDE, MAX_SIDE))
    hsv = np.asarray(small.convert("HSV"), dtype=np.float32) / 255.0
    h, s, v = hsv[..., 0] * 360.0, hsv[..., 1], hsv[..., 2]
    n = float(h.size)

    def frac(mask) -> float:
        return round(float(mask.sum()) / n, 4)

    red_orange = (h <= 30) | (h >= 345)
    rust = (h >= 8) & (h <= 38) & (s >= 0.35) & (v >= 0.15) & (v < 0.62)
    copper = red_orange & (s >= 0.45) & (v >= 0.70)  # brighter than rust
    brass = (h > 38) & (h <= 62) & (s >= 0.40) & (v >= 0.50)
    bright = (s < 0.15) & (v >= 0.72)
    grey = (s < 0.20) & (v >= 0.28) & (v < 0.72)
    dark = v < 0.22
    dull = (v >= 0.20) & (v < 0.45) & (s >= 0.10) & (s < 0.45)

    gray = np.asarray(small.convert("L"), dtype=np.float32) / 255.0
    gx = np.abs(np.diff(gray, axis=1)).mean() if gray.shape[1] > 1 else 0.0
    gy = np.abs(np.diff(gray, axis=0)).mean() if gray.shape[0] > 1 else 0.0

    return ImageFeatures(
        width=img.width,
        height=img.height,
        mean_brightness=round(float(v.mean()), 4),
        mean_saturation=round(float(s.mean()), 4),
        rust_ratio=frac(rust),
        copper_ratio=frac(copper),
        brass_ratio=frac(brass),
        bright_metal_ratio=frac(bright),
        grey_metal_ratio=frac(grey),
        dark_ratio=frac(dark),
        dull_ratio=frac(dull),
        texture=round(min(1.0, float(gx + gy) * 2.0), 4),
    )
