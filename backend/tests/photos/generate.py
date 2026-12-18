"""Artificial scanned photos for tests. The repo never holds real photos."""

import argparse
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pikepdf
from PIL import Image, ImageCms

WIDTH, HEIGHT = 590, 885
SCANNER_BACKGROUND = (235, 235, 235)
FORMATS: list[tuple[str, str, dict[str, Any]]] = [
    ("jpg", "JPEG", {"quality": 90}),
    ("png", "PNG", {}),
    ("tif", "TIFF", {}),
    ("webp", "WEBP", {"quality": 90}),
]
KINDS = ["front", "back", "blank_back", "crooked", "carrier", "oriented"]

Rng = np.random.Generator
Array = Any  # cv2 and numpy stubs disagree on array types


def _front(rng: Rng, index: int) -> Array:
    lo = rng.uniform(10, 50, 3)
    hi = rng.uniform(190, 220, 3)
    angle = rng.uniform(0, 2 * np.pi)
    ys, xs = np.mgrid[0:HEIGHT, 0:WIDTH]
    t = (xs * np.cos(angle) + ys * np.sin(angle)) / np.hypot(WIDTH, HEIGHT)
    t = (t - t.min()) / (t.max() - t.min())
    img = (lo + (hi - lo) * t[..., None]).astype(np.uint8)
    for _ in range(int(rng.integers(6, 13))):
        low, high = (10, 70) if rng.random() < 0.5 else (180, 220)
        color = tuple(int(c) for c in rng.integers(low, high, 3))
        cx, cy = int(rng.integers(0, WIDTH)), int(rng.integers(0, HEIGHT))
        shape = int(rng.integers(0, 3))
        if shape == 0:
            half = (int(rng.integers(30, 150)), int(rng.integers(30, 150)))
            cv2.rectangle(
                img, (cx - half[0], cy - half[1]), (cx + half[0], cy + half[1]), color, -1
            )
        elif shape == 1:
            cv2.circle(img, (cx, cy), int(rng.integers(20, 120)), color, -1)
        else:
            axes = (int(rng.integers(20, 150)), int(rng.integers(20, 150)))
            cv2.ellipse(img, (cx, cy), axes, float(rng.uniform(0, 180)), 0, 360, color, -1)
    if index % 2 == 0:
        img = np.repeat(cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)[..., None], 3, axis=2)
    if index % 3 == 0:
        cv2.rectangle(img, (0, 0), (WIDTH - 1, HEIGHT - 1), (255, 255, 255), 40)
    return img


def _paper(rng: Rng) -> Array:
    blotch = cv2.resize(
        rng.normal(0, 3, (HEIGHT // 40 + 1, WIDTH // 40 + 1)).astype(np.float32),
        (WIDTH, HEIGHT),
        interpolation=cv2.INTER_CUBIC,
    )
    fine = rng.normal(0, 2.5, (HEIGHT, WIDTH, 1))
    tint = np.array([240, 235, 220]) + rng.uniform(-6, 6, 3)
    return np.clip(tint + blotch[..., None] + fine, 0, 255).astype(np.uint8)


def _back(rng: Rng) -> Array:
    img = _paper(rng)
    ink = [(30, 50, 150), (50, 50, 55)][int(rng.integers(0, 2))]
    for row in range(10):
        base_y = 80 + row * 78 + int(rng.integers(-4, 5))
        x = 50
        while x < WIDTH - 90:
            if rng.random() < 0.2:
                x += 30
                continue
            pts = [
                (x + int(rng.integers(0, 20)), base_y + int(rng.integers(0, 32)))
                for _ in range(int(rng.integers(4, 7)))
            ]
            cv2.polylines(img, [np.array(pts)], False, ink, 2, cv2.LINE_AA)
            x += 28
    return img


def _blank_back(rng: Rng, front: Array) -> Array:
    show_through = cv2.flip(front, 1)
    return (_paper(rng) * 0.97 + show_through * 0.03).astype(np.uint8)


def _crooked(rng: Rng, front: Array) -> Array:
    margin = 80
    canvas = np.full((HEIGHT + 2 * margin, WIDTH + 2 * margin, 3), SCANNER_BACKGROUND, np.uint8)
    canvas[margin : margin + HEIGHT, margin : margin + WIDTH] = front
    angle = float(rng.uniform(1, 8)) * (1 if rng.random() < 0.5 else -1)
    h, w = canvas.shape[:2]
    matrix = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    return cv2.warpAffine(
        canvas, matrix, (w, h), flags=cv2.INTER_LINEAR, borderValue=SCANNER_BACKGROUND
    )


def _carrier(rng: Rng, front: Array) -> Array:
    border = int(rng.integers(12, 21))
    sleeve = np.array([205, 215, 232]) + rng.uniform(-4, 4, 3)
    h, w = front.shape[0] + 2 * border, front.shape[1] + 2 * border
    img = np.clip(sleeve + rng.normal(0, 2, (h, w, 3)), 0, 255).astype(np.uint8)
    edge = (130, 150, 175)
    cv2.rectangle(img, (0, 0), (w - 1, h - 1), edge, 2)
    img[border : h - border, border : w - border] = front
    cv2.rectangle(img, (border - 1, border - 1), (w - border, h - border), edge, 1)
    return img


def _srgb_profile() -> bytes:
    profile = bytearray(ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes())
    profile[24:36] = bytes(12)  # creation date, otherwise every run differs
    profile[84:100] = bytes(16)  # profile ID is a checksum over the date
    return bytes(profile)


def generate(out_dir: Path, seed: int = 0, count: int = 3) -> dict[str, list[Path]]:
    rng = np.random.default_rng(seed)
    out_dir.mkdir(parents=True, exist_ok=True)
    result: dict[str, list[Path]] = {kind: [] for kind in KINDS}

    def save(kind: str, index: int, array: Array, **extra: Any) -> None:
        ext, fmt, options = FORMATS[index % len(FORMATS)]
        if kind == "oriented":
            ext, fmt, options = "jpg", "JPEG", FORMATS[0][2]
        path = out_dir / f"{kind}-{index}.{ext}"
        Image.fromarray(array).save(path, fmt, **options, **extra)
        result[kind].append(path)

    exif = Image.Exif()
    exif[0x0112] = 6
    for i in range(count):
        front = _front(rng, i)
        save("front", i, front)
        save("back", i, _back(rng))
        save("blank_back", i, _blank_back(rng, front))
        save("crooked", i, _crooked(rng, _front(rng, i)))
        save("carrier", i, _carrier(rng, _front(rng, i)))
        save("oriented", i, _front(rng, i), exif=exif.tobytes(), icc_profile=_srgb_profile())
    return result


def generate_files(out_dir: Path) -> dict[str, Path]:
    """Multi-page and broken files, to test reading and failure reasons."""
    rng = np.random.default_rng(0)
    out_dir.mkdir(parents=True, exist_ok=True)
    pages = [Image.fromarray(a) for a in (_front(rng, 1), _back(rng), _front(rng, 2))]
    files = {
        name: out_dir / name_ext
        for name, name_ext in {
            "tiff_2page": "two.tif",
            "tiff_3page": "three.tif",
            "pdf_2page": "two.pdf",
            "pdf_drawn": "drawn.pdf",
            "pdf_password": "locked.pdf",
            "jpeg_truncated": "cut.jpg",
            "heic_header": "photo.heic",
            "not_an_image": "notes.txt",
        }.items()
    }
    pages[0].save(files["tiff_2page"], save_all=True, append_images=pages[1:2])
    pages[0].save(files["tiff_3page"], save_all=True, append_images=pages[1:])
    pages[0].save(files["pdf_2page"], save_all=True, append_images=pages[1:2], resolution=150.0)
    for name, encryption in (("pdf_drawn", False), ("pdf_password", True)):
        pdf = pikepdf.Pdf.new()
        page = pdf.add_blank_page(page_size=(200, 300))
        page.Contents = pdf.make_stream(b"0 0 1 rg 20 20 160 260 re f")
        pdf.save(
            files[name], encryption=pikepdf.Encryption(user="u", owner="o") if encryption else False
        )
    pages[0].save(files["jpeg_truncated"], "JPEG", quality=90)
    data = files["jpeg_truncated"].read_bytes()
    files["jpeg_truncated"].write_bytes(data[: len(data) // 2])
    files["heic_header"].write_bytes(b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic")
    files["not_an_image"].write_text("just some notes\n")
    return files


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate artificial test photos")
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args()
    for kind, paths in generate(args.out_dir, args.seed).items():
        for path in paths:
            print(f"{kind}: {path}")


if __name__ == "__main__":
    main()
