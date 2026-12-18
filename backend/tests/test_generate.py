from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from tests.photos.generate import generate

KINDS = ["front", "back", "blank_back", "crooked", "carrier", "oriented"]
BACKGROUND = 235


def grey(path: Path) -> np.ndarray:
    with Image.open(path) as img:
        return np.asarray(img.convert("L"), dtype=np.float64)


def rgb(path: Path) -> np.ndarray:
    with Image.open(path) as img:
        return np.asarray(img.convert("RGB"), dtype=np.float64)


def test_all_kinds_present_and_decodable(tmp_path: Path) -> None:
    photos = generate(tmp_path, count=4)
    assert sorted(photos) == sorted(KINDS)
    formats = set()
    for kind in KINDS:
        assert len(photos[kind]) == 4
        for path in photos[kind]:
            with Image.open(path) as img:
                img.load()
                formats.add(img.format)
    assert formats == {"JPEG", "PNG", "TIFF", "WEBP"}


def test_deterministic(tmp_path: Path) -> None:
    a = generate(tmp_path / "a", seed=1, count=4)
    b = generate(tmp_path / "b", seed=1, count=4)
    c = generate(tmp_path / "c", seed=2, count=4)
    for kind in KINDS:
        for pa, pb in zip(a[kind], b[kind], strict=True):
            assert pa.read_bytes() == pb.read_bytes()
    assert any(
        pa.read_bytes() != pc.read_bytes() for pa, pc in zip(a["front"], c["front"], strict=True)
    )


def test_blank_back_is_flat(test_photos: dict[str, list[Path]]) -> None:
    for path in test_photos["blank_back"]:
        assert grey(path).std() < 8


def test_front_has_content(test_photos: dict[str, list[Path]]) -> None:
    for path in test_photos["front"]:
        assert grey(path).std() > 30


def test_back_has_strokes(test_photos: dict[str, list[Path]]) -> None:
    for path in test_photos["back"]:
        g = grey(path)
        share = float((g < np.median(g) - 60).mean())
        assert 0.005 < share < 0.15


def test_crooked_corners_are_background(test_photos: dict[str, list[Path]]) -> None:
    for path in test_photos["crooked"]:
        img = rgb(path)
        for corner in (img[0, 0], img[0, -1], img[-1, 0], img[-1, -1]):
            assert np.abs(corner - BACKGROUND).max() <= 10
        mask = (np.abs(img - BACKGROUND).max(axis=2) > 8).astype(np.uint8)
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        angle = cv2.minAreaRect(max(contours, key=cv2.contourArea))[2] % 90
        assert 1 <= min(angle, 90 - angle) <= 8


def test_carrier_has_frame(test_photos: dict[str, list[Path]]) -> None:
    for path in test_photos["carrier"]:
        img = rgb(path)
        inner = img[40:-40, 40:-40]
        band = np.concatenate(
            [img[:10].reshape(-1, 3), img[-10:].reshape(-1, 3)]
            + [img[:, :10].reshape(-1, 3), img[:, -10:].reshape(-1, 3)]
        )
        assert np.linalg.norm(band.mean(axis=0) - inner.reshape(-1, 3).mean(axis=0)) > 20


def test_oriented_has_exif_6(test_photos: dict[str, list[Path]]) -> None:
    for path in test_photos["oriented"]:
        with Image.open(path) as img:
            assert img.format == "JPEG"
            assert img.getexif()[0x0112] == 6
            assert img.info["icc_profile"]
