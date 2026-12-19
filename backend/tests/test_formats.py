from pathlib import Path

import numpy as np
import pikepdf
import pytest
from PIL import Image

from tests.photos.generate import generate_files
from umseitig.storage.detect import EXTENSIONS, detect_media_type
from umseitig.storage.formats import PageInfo, UnreadableFile, inspect_file, open_side_image

PIXELS = 200_000_000


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    return generate_files(tmp_path_factory.mktemp("files"))


def test_detects_pdf_and_heic(files: dict[str, Path]) -> None:
    assert detect_media_type(files["pdf_2page"].read_bytes()[:32]) == "application/pdf"
    assert EXTENSIONS["application/pdf"] == "pdf"
    for brand in (b"heic", b"heix", b"hevc", b"heim", b"heis", b"mif1", b"msf1"):
        assert detect_media_type(b"\x00\x00\x00\x18ftyp" + brand + bytes(16)) == "image/heic"
    assert detect_media_type(b"\x00\x00\x00\x18ftypisom" + bytes(16)) is None
    assert "image/heic" not in EXTENSIONS
    assert detect_media_type(files["not_an_image"].read_bytes()) is None


@pytest.mark.parametrize(
    ("kind", "is_blank", "looks_like_photo"),
    [("front", False, True), ("back", False, False), ("blank_back", True, False)],
)
def test_classifies_generated_kinds(
    test_photos: dict[str, list[Path]], kind: str, is_blank: bool, looks_like_photo: bool
) -> None:
    for path in test_photos[kind]:
        with Image.open(path) as image:
            media_type = Image.MIME[image.format or ""]
            size = image.size
        (page,) = inspect_file(path, media_type, max_pixels=PIXELS)
        assert (page.is_blank, page.looks_like_photo) == (is_blank, looks_like_photo), path
        assert (page.width, page.height) == size


@pytest.mark.parametrize(
    ("kind", "media_type", "count"),
    [
        ("tiff_2page", "image/tiff", 2),
        ("tiff_3page", "image/tiff", 3),
        ("pdf_2page", "application/pdf", 2),
        ("pdf_drawn", "application/pdf", 1),
    ],
)
def test_page_counts(files: dict[str, Path], kind: str, media_type: str, count: int) -> None:
    pages = inspect_file(files[kind], media_type, max_pixels=PIXELS)
    assert len(pages) == count
    assert all(isinstance(p, PageInfo) and p.width > 0 and p.height > 0 for p in pages)


def test_pdf_pages_are_classified(files: dict[str, Path]) -> None:
    front, back = inspect_file(files["pdf_2page"], "application/pdf", max_pixels=PIXELS)
    assert front.looks_like_photo and not back.looks_like_photo
    assert (front.width, front.height) == (590, 885)
    assert front.dpi == 150


@pytest.mark.parametrize(
    ("kind", "media_type", "reason"),
    [
        ("heic_header", "image/heic", "HEIC is not supported yet"),
        ("pdf_password", "application/pdf", "password-protected PDF"),
        ("jpeg_truncated", "image/jpeg", "damaged or unreadable file"),
        ("not_an_image", "application/pdf", "damaged or unreadable file"),
        ("not_an_image", "text/plain", "file type not supported"),
    ],
)
def test_unreadable_reasons(
    files: dict[str, Path], kind: str, media_type: str, reason: str
) -> None:
    with pytest.raises(UnreadableFile) as error:
        inspect_file(files[kind], media_type, max_pixels=PIXELS)
    assert str(error.value) == reason


@pytest.mark.parametrize(
    ("kind", "media_type"), [("tiff_3page", "image/tiff"), ("pdf_2page", "application/pdf")]
)
def test_pixel_limit(files: dict[str, Path], kind: str, media_type: str) -> None:
    with pytest.raises(UnreadableFile) as error:
        inspect_file(files[kind], media_type, max_pixels=1000)
    assert str(error.value) == "image is larger than the pixel limit"


def mean(image: Image.Image) -> float:
    return float(np.asarray(image.convert("RGB")).mean())


def test_open_side_image_picks_the_page(files: dict[str, Path]) -> None:
    with Image.open(files["tiff_2page"]) as expected:
        first = mean(expected)
        expected.seek(1)
        second = mean(expected)
    got = open_side_image(files["tiff_2page"], "image/tiff", 1, max_pixels=PIXELS)
    assert abs(mean(got) - second) <= 1
    assert abs(second - first) > 1


def test_open_side_image_renders_drawn_pdf(files: dict[str, Path]) -> None:
    image = open_side_image(files["pdf_drawn"], "application/pdf", 0, max_pixels=PIXELS)
    assert image.size == (round(200 * 600 / 72), round(300 * 600 / 72))
    assert image.convert("RGB").getpixel((image.width // 2, image.height // 2)) == (0, 0, 255)


@pytest.mark.parametrize(
    ("matrix", "top_left"),
    [
        ("200 0 0 300 0 0", (255, 0, 0)),  # upright
        ("-200 0 0 300 200 0", (0, 255, 0)),  # mirrored left to right
        ("200 0 0 -300 0 300", (0, 0, 255)),  # mirrored top to bottom
        ("-200 0 0 -300 200 300", (255, 255, 255)),  # both
    ],
)
def test_pdf_image_placement_is_respected(
    tmp_path: Path, matrix: str, top_left: tuple[int, int, int]
) -> None:
    quarters = [[(255, 0, 0), (0, 255, 0)], [(0, 0, 255), (255, 255, 255)]]  # rows of the image
    raw = b"".join(bytes(quarters[y // 30][x // 20]) for y in range(60) for x in range(40))
    pdf = pikepdf.Pdf.new()
    page = pdf.add_blank_page(page_size=(200, 300))
    scan = pikepdf.Stream(
        pdf,
        raw,
        Type=pikepdf.Name.XObject,
        Subtype=pikepdf.Name.Image,
        Width=40,
        Height=60,
        ColorSpace=pikepdf.Name.DeviceRGB,
        BitsPerComponent=8,
    )
    page.Resources = pikepdf.Dictionary(XObject=pikepdf.Dictionary(Im0=scan))
    page.Contents = pdf.make_stream(f"q {matrix} cm /Im0 Do Q".encode())
    path = tmp_path / "placed.pdf"
    pdf.save(path)
    image = open_side_image(path, "application/pdf", 0, max_pixels=PIXELS).convert("RGB")
    assert image.getpixel((image.width // 4, image.height // 4)) == top_left


@pytest.mark.parametrize(
    ("fmt", "media_type", "name"),
    [("MPO", "image/jpeg", "a.jpg"), ("WEBP", "image/webp", "a.webp")],
)
def test_extra_frames_are_not_pages(tmp_path: Path, fmt: str, media_type: str, name: str) -> None:
    path = tmp_path / name
    first, second = Image.new("RGB", (64, 48), "white"), Image.new("RGB", (64, 48), "black")
    first.save(path, fmt, save_all=True, append_images=[second])
    with Image.open(path) as saved:
        assert getattr(saved, "n_frames", 1) == 2
    assert len(inspect_file(path, media_type, max_pixels=PIXELS)) == 1


def test_pdf_dpi_comes_from_the_drawn_width(tmp_path: Path) -> None:
    pdf = pikepdf.Pdf.new()
    page = pdf.add_blank_page(page_size=(595, 842))
    scan = pikepdf.Stream(
        pdf,
        bytes(1800 * 1200 * 3),
        Type=pikepdf.Name.XObject,
        Subtype=pikepdf.Name.Image,
        Width=1800,
        Height=1200,
        ColorSpace=pikepdf.Name.DeviceRGB,
        BitsPerComponent=8,
    )
    page.Resources = pikepdf.Dictionary(XObject=pikepdf.Dictionary(Im0=scan))
    # a 6 x 4 inch photo placed on an A4 page
    page.Contents = pdf.make_stream(b"q 432 0 0 288 81 300 cm /Im0 Do Q")
    path = tmp_path / "small.pdf"
    pdf.save(path)
    image = open_side_image(path, "application/pdf", 0, max_pixels=PIXELS)
    assert image.info["dpi"] == (300, 300)


def test_a_rendered_pdf_page_has_no_dpi(tmp_path: Path) -> None:
    # a drawn page has no resolution of its own: the render size is no scan metadata
    drawn = generate_files(tmp_path)["pdf_drawn"]
    assert "dpi" not in open_side_image(drawn, "application/pdf", 0, max_pixels=PIXELS).info
    assert inspect_file(drawn, "application/pdf", max_pixels=PIXELS)[0].dpi is None
