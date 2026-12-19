import os
import shutil
import struct
from pathlib import Path

from PIL import ImageCms

from umseitig.storage.child import run_in_child
from umseitig.storage.formats import open_side_image, to_srgb
from umseitig.storage.previews import apply_edits


def _srgb_profile() -> bytes:
    profile = bytearray(ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes())
    # littlecms stamps the creation time: the same photo has to give the same bytes every time
    profile[24:36] = struct.pack(">6H", 2024, 1, 1, 0, 0, 0)
    return bytes(profile)


SRGB_ICC = _srgb_profile()


def is_lossless(media_type: str, rotation: int, crop: list[list[float]] | None) -> bool:
    return media_type == "image/jpeg" and rotation == 0 and not crop


def _render(
    source: Path,
    dest: Path,
    media_type: str,
    page_index: int,
    rotation: int,
    crop: list[list[float]] | None,
    max_pixels: int,
) -> None:
    upright = open_side_image(source, media_type, page_index, max_pixels=max_pixels)
    image = apply_edits(to_srgb(upright), rotation, crop)
    with dest.open("xb") as file:
        image.save(file, format="JPEG", quality=95, subsampling=0, icc_profile=SRGB_ICC)
        file.flush()
        os.fsync(file.fileno())


def render_final(
    source: Path,
    dest: Path,
    media_type: str,
    page_index: int,
    rotation: int,
    crop: list[list[float]] | None,
    *,
    max_pixels: int,
    timeout: float,
) -> bool:
    """Writes the pixels of the final file to `dest`; True if the JPEG was copied unchanged.

    Orientation, crop and rotation are those of the previews. Decoding runs in a child process.
    """
    if is_lossless(media_type, rotation, crop):
        shutil.copyfile(source, dest)
        return True
    run_in_child(
        _render, source, dest, media_type, page_index, rotation, crop, max_pixels, timeout=timeout
    )
    return False
