"""Quality of a scan on a 0 to 100 scale, from the cropped front only (decision 32)."""

import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from PIL import Image

RESCAN_BELOW = 40
SHARP_VARIANCE = (5.0, 500.0)  # Laplacian variance mapped to 0 and 100 on a log scale
MIN_SPREAD = 32  # a flatter picture is not stretched further, or noise would pass as detail
CLIPPED_AT = (2, 253)  # pixel values at or below / at or above count as clipped
DPI = (100, 300)  # resolution 0 and 100
MIN_PLAUSIBLE_DPI = 150  # files without scan metadata carry defaults such as 72 or 96
SHORT_EDGE = (400, 1200)  # the same without a dpi, in pixels of the crop
CAP_ABOVE_WEAKEST = 10  # a scan is never rated more than this above its sharpness or exposure


@dataclass(frozen=True)
class Quality:
    sharpness: float
    exposure: float
    resolution: float
    total: float


def _share(value: float, low: float, high: float) -> float:
    return 100 * min(1.0, max(0.0, (value - low) / (high - low)))


def _sharpness(gray: NDArray[np.float64]) -> float:
    """Laplacian variance after stretching the 1st to 99th percentile to the full range, so a
    faded scan is not mistaken for a blurred one."""
    low, high = np.percentile(gray, (1, 99))
    stretched = (gray - low) * (255 / max(high - low, MIN_SPREAD))
    laplacian = (
        stretched[:-2, 1:-1]
        + stretched[2:, 1:-1]
        + stretched[1:-1, :-2]
        + stretched[1:-1, 2:]
        - 4 * stretched[1:-1, 1:-1]
    )
    return _share(
        math.log10(max(float(laplacian.var()), 1e-9)),
        math.log10(SHARP_VARIANCE[0]),
        math.log10(SHARP_VARIANCE[1]),
    )


def _exposure(gray: NDArray[np.float64]) -> float:
    clipped = float(((gray <= CLIPPED_AT[0]) | (gray >= CLIPPED_AT[1])).mean())
    off_centre = max(0.0, abs(float(gray.mean()) - 128) - 30)  # a bright or dark scan as a whole
    # steep, so a scan at a third of its brightness rates below 30 and is flagged
    return 100 - min(60.0, clipped * 200) - min(80.0, off_centre * 1.5)


def rate(image: Image.Image, dpi: int | None, short_edge: int) -> Quality:
    """Rates the image, a downscaled copy of the crop.

    The resolution comes from the scan's dpi, or without a plausible one from the crop's short
    edge in pixels.
    """
    if min(image.size) < 3:
        return Quality(0, 0, 0, 0)
    gray = np.asarray(image.convert("L"), dtype=np.float64)
    sharpness, exposure = _sharpness(gray), _exposure(gray)
    if dpi is not None and dpi >= MIN_PLAUSIBLE_DPI:
        resolution = _share(dpi, *DPI)
    else:
        resolution = _share(short_edge, *SHORT_EDGE)
    weighted = 0.5 * sharpness + 0.3 * exposure + 0.2 * resolution
    total = min(weighted, CAP_ABOVE_WEAKEST + min(sharpness, exposure))
    return Quality(sharpness, exposure, resolution, total)
