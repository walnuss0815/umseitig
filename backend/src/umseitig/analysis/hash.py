"""Perceptual hashes that survive recompression, resizing, rotation by right angles and small crops.

Each hash is a 64-bit DCT hash (63 bits used). A photo gets three of them per rotation: of the full
image and of its 5 % and 10 % centre trims, so a copy cropped by up to about 8 % per side still has
one trim that lines up with the original.
"""

from collections.abc import Sequence

import numpy as np
from numpy.typing import NDArray
from PIL import Image

ROTATIONS = (0, 90, 180, 270)
TRIMS = (0.0, 0.05, 0.10)
THRESHOLD = 12  # measured: copies cropped by 8 % per side and recompressed stay at 10 or below,
# unrelated photos stay at 16 or above

_SIZE = 32
_KEPT = 8
_TURN = {
    90: Image.Transpose.ROTATE_270,
    180: Image.Transpose.ROTATE_180,
    270: Image.Transpose.ROTATE_90,
}

Packed = NDArray[np.uint64]


def _dct_matrix(n: int) -> NDArray[np.float64]:
    k, i = np.arange(n)[:, None], np.arange(n)[None, :]
    matrix: NDArray[np.float64] = np.cos(np.pi * (2 * i + 1) * k / (2 * n)) * np.sqrt(2 / n)
    matrix[0] /= np.sqrt(2)
    return matrix


_DCT = _dct_matrix(_SIZE)


def _trim(image: Image.Image, share: float) -> Image.Image:
    dx, dy = int(image.width * share), int(image.height * share)
    return image.crop((dx, dy, image.width - dx, image.height - dy))


def _phash(gray: Image.Image) -> str:
    pixels = np.asarray(gray.resize((_SIZE, _SIZE), Image.Resampling.LANCZOS), dtype=np.float64)
    low = (_DCT @ pixels @ _DCT.T)[:_KEPT, :_KEPT].ravel()[1:]  # without the average (DC)
    return np.packbits(np.append(low > np.median(low), False)).tobytes().hex()


def hashes(image: Image.Image) -> list[str]:
    """The hashes of the image turned clockwise by 0, 90, 180 and 270 degrees: 48 hex each."""
    gray = image.convert("L")
    result = []
    for rotation in ROTATIONS:
        turned = gray.transpose(_TURN[rotation]) if rotation else gray
        result.append("".join(_phash(_trim(turned, share)) for share in TRIMS))
    return result


def pack(hexes: Sequence[str]) -> Packed:
    """The stored hex strings of a rotation set as an array: rotations x trims."""
    return np.array(
        [[int(h[i : i + 16], 16) for i in range(0, 48, 16)] for h in hexes], dtype=np.uint64
    )


def distances(mine: Packed, others: Packed) -> tuple[NDArray[np.intp], NDArray[np.intp]]:
    """Smallest Hamming distance and its rotation of `mine` against each row of `others`.

    `mine` is rotations x trims, `others` the unrotated hashes: photos x trims. The rotation is
    how far `mine` is turned clockwise to look like the other photo.
    """
    bits = np.bitwise_count(mine[:, None, :, None] ^ others[None, :, None, :])
    per_rotation = bits.min(axis=(2, 3))
    return per_rotation.min(axis=0).astype(np.intp), per_rotation.argmin(axis=0) * 90


def distance(a: Sequence[str], b: Sequence[str]) -> tuple[int, int]:
    """Smallest distance between two photos' stored hashes and the clockwise turn of `a` for it."""
    nearest, rotation = distances(pack(a), pack(b[:1]))
    return int(nearest[0]), int(rotation[0])
