import io
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import numpy as np
import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c
from PIL import Image, ImageCms, ImageOps

from umseitig.storage.child import UnreadableFile as UnreadableFile
from umseitig.storage.child import run_in_child

PDF = "application/pdf"
IMAGE_TYPES = ("image/jpeg", "image/png", "image/tiff", "image/webp")
PDF_DPI = 600
ORIENTATION = 0x0112


@dataclass(frozen=True)
class PageInfo:
    width: int
    height: int
    dpi: int | None
    is_blank: bool
    looks_like_photo: bool


def to_srgb(image: Image.Image) -> Image.Image:
    if image.mode == "I" or image.mode.startswith("I;16"):
        # convert("RGB") would clip to white; values above 16 bit are scaled by their maximum
        image = image.convert("I")
        top = max(cast(tuple[int, int], image.getextrema())[1], 65535)
        image = image.point(lambda v: v * (255 / top), "L")
    icc = image.info.get("icc_profile")
    if icc:
        try:
            source = ImageCms.ImageCmsProfile(io.BytesIO(icc))
            converted = ImageCms.profileToProfile(
                image, source, ImageCms.createProfile("sRGB"), outputMode="RGB"
            )
            if converted is not None:
                return converted
        except ImageCms.PyCMSError:
            pass
    return image.convert("RGB")


def classify(image: Image.Image) -> tuple[bool, bool]:
    """Returns (is_blank, looks_like_photo), judged on a 256 px greyscale copy."""
    scale = 256 / max(image.size)
    size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    small = to_srgb(image.resize(size, Image.Resampling.BOX)).convert("L")
    grey = np.asarray(small, dtype=np.float64)
    spread = float(grey.std())
    off = float((np.abs(grey - np.median(grey)) > 40).mean())
    return spread < 6 and off < 0.003, spread > 45 and off > 0.30


def _check_size(width: int, height: int, max_pixels: int) -> None:
    # Pillow only warns between 1x and 2x of its own limit
    if width * height > max_pixels:
        raise Image.DecompressionBombError(f"{width}x{height} exceeds the limit")


def _pdf_page(path: Path, page_index: int, max_pixels: int) -> Image.Image:
    with pdfium.PdfDocument(path) as pdf:
        page = pdf[page_index]
        width_pt, height_pt = page.get_size()
        objects = list(page.get_objects())
        if len(objects) == 1 and isinstance(objects[0], pdfium.PdfImage):
            scan = objects[0]
            matrix = scan.get_matrix()
            # a rotated or flipped image has to be rendered to come out upright
            if (
                page.get_rotation() == 0
                and matrix.b == 0
                and matrix.c == 0
                and matrix.a > 0
                and matrix.d > 0
            ):
                px_width, px_height = scan.get_px_size()
                _check_size(px_width, px_height, max_pixels)
                image: Image.Image = scan.get_bitmap().to_pil()
                dpi = round(image.width / (abs(matrix.a) / 72))
                image.info["dpi"] = (dpi, dpi)
                return image
        scale = PDF_DPI / 72
        _check_size(round(width_pt * scale), round(height_pt * scale), max_pixels)
        # no dpi: a drawn page has no scan resolution, the render size is only ours
        return cast(Image.Image, page.render(scale=scale).to_pil())


def open_side_image(
    path: Path, media_type: str, page_index: int, *, max_pixels: int
) -> Image.Image:
    """Decodes one page, upright. Call in a child process only."""
    if media_type == PDF:
        return _pdf_page(path, page_index, max_pixels)
    Image.MAX_IMAGE_PIXELS = max_pixels
    with Image.open(path) as opened:
        opened.seek(page_index if media_type == "image/tiff" else 0)
        _check_size(opened.width, opened.height, max_pixels)
        return ImageOps.exif_transpose(opened)


def _page_count(path: Path, media_type: str) -> int:
    if media_type == PDF:
        with pdfium.PdfDocument(path) as pdf:
            return len(pdf)
    if media_type != "image/tiff":
        return 1  # MPO JPEGs and animated WebP/PNG carry extra frames that are not pages
    with Image.open(path) as opened:
        return getattr(opened, "n_frames", 1)


def _inspect(path: Path, media_type: str, max_pixels: int) -> list[PageInfo]:
    if media_type == "image/heic":
        raise UnreadableFile("HEIC is not supported yet")
    if media_type != PDF and media_type not in IMAGE_TYPES:
        raise UnreadableFile("file type not supported")
    pages = []
    try:
        for index in range(_page_count(path, media_type)):
            image = open_side_image(path, media_type, index, max_pixels=max_pixels)
            dpi = image.info.get("dpi")
            pages.append(
                PageInfo(
                    image.width,
                    image.height,
                    round(dpi[0]) if dpi else None,
                    *classify(image),
                )
            )
    except Image.DecompressionBombError as error:
        raise UnreadableFile("image is larger than the pixel limit") from error
    except pdfium.PdfiumError as error:
        if error.err_code == pdfium_c.FPDF_ERR_PASSWORD:
            raise UnreadableFile("password-protected PDF") from error
        raise UnreadableFile("damaged or unreadable file") from error
    except (OSError, SyntaxError, ValueError, EOFError) as error:
        raise UnreadableFile("damaged or unreadable file") from error
    return pages


def inspect_file(
    path: Path, media_type: str, *, max_pixels: int, timeout: float = 300
) -> list[PageInfo]:
    return run_in_child(_inspect, path, media_type, max_pixels, timeout=timeout)
