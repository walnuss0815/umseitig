"""Quality of a scan on a 0 to 100 scale, from the cropped front only (decision 32)."""

import math
from dataclasses import dataclass

import numpy as np
from PIL import Image

RESCAN_BELOW = 40
SHARP_VARIANCE = (5.0, 500.0)  # Laplacian variance mapped to 0 and 100 on a log scale
CLIPPED_AT = (2, 253)  # pixel values at or below / at or above count as clipped
FULL_MEGAPIXELS = 12


@dataclass(frozen=True)
class Quality:
    sharpness: float
    exposure: float
    resolution: float
    total: float


def _sharpness(gray: np.ndarray) -> float:
    laplacian = (
        gray[:-2, 1:-1] + gray[2:, 1:-1] + gray[1:-1, :-2] + gray[1:-1, 2:] - 4 * gray[1:-1, 1:-1]
    )
    low, high = (math.log10(v) for v in SHARP_VARIANCE)
    score = (math.log10(max(float(laplacian.var()), 1e-9)) - low) / (high - low)
    return 100 * min(1.0, max(0.0, score))


def _exposure(gray: np.ndarray) -> float:
    clipped = float(((gray <= CLIPPED_AT[0]) | (gray >= CLIPPED_AT[1])).mean())
    off_centre = max(0.0, abs(float(gray.mean()) - 128) - 30)  # a bright or dark scan as a whole
    return 100 - min(60.0, clipped * 200) - min(40.0, off_centre * 40 / 70)


def rate(image: Image.Image, pixels: int) -> Quality:
    """Rates the image, which is a downscaled copy; `pixels` is the size of the crop in full."""
    if min(image.size) < 3:
        return Quality(0, 0, 0, 0)
    gray = np.asarray(image.convert("L"), dtype=np.float64)
    sharpness, exposure = _sharpness(gray), _exposure(gray)
    resolution = 100 * min(1.0, pixels / (FULL_MEGAPIXELS * 1_000_000))
    total = 0.5 * sharpness + 0.3 * exposure + 0.2 * resolution
    return Quality(sharpness, exposure, resolution, total)
