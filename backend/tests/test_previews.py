import hashlib
from pathlib import Path
from uuid import uuid7

import pytest
from PIL import Image
from sqlalchemy.orm import Session

from tests import jobhelpers
from tests.test_queue import load, run_until
from umseitig.config import Settings
from umseitig.jobs.queue import Priority, enqueue
from umseitig.storage import previews
from umseitig.storage.originals import store_original
from umseitig.storage.previews import preview_relpaths, render_previews

MAX = 300 * 1024 * 1024
PIXELS = 200_000_000


def longest(path: Path) -> int:
    with Image.open(path) as image:
        return max(image.size)


def test_previews_created(settings: Settings, test_photos: dict[str, list[Path]]) -> None:
    for source in (p for paths in test_photos.values() for p in paths):
        stored = store_original(settings.data_dir, source, max_bytes=MAX)
        side_id = uuid7()
        render_previews(settings.data_dir, stored.relpath, side_id, 1, max_pixels=PIXELS)
        paths = {k: settings.data_dir / v for k, v in preview_relpaths(side_id, 1).items()}
        assert all(p.is_file() for p in paths.values())
        with Image.open(source) as original:
            size = max(original.size)
        assert longest(paths["400"]) <= 400
        assert longest(paths["2048"]) == min(2048, size)
        assert longest(paths["full"]) == size


def test_preview_paths() -> None:
    side_id = uuid7()
    hexed = side_id.hex
    assert preview_relpaths(side_id, 3) == {
        "400": f"previews/{hexed[:2]}/{hexed[2:4]}/{side_id}-3-400.webp",
        "2048": f"previews/{hexed[:2]}/{hexed[2:4]}/{side_id}-3-2048.webp",
        "full": f"previews/{hexed[:2]}/{hexed[2:4]}/{side_id}-3-full.jpg",
    }


def test_exif_orientation_applied(settings: Settings, test_photos: dict[str, list[Path]]) -> None:
    source = test_photos["oriented"][0]
    with Image.open(source) as original:
        assert original.height > original.width  # raw pixels are portrait, orientation 6 rotates
    stored = store_original(settings.data_dir, source, max_bytes=MAX)
    side_id = uuid7()
    render_previews(settings.data_dir, stored.relpath, side_id, 1, max_pixels=PIXELS)
    with Image.open(settings.data_dir / preview_relpaths(side_id, 1)["400"]) as preview:
        assert preview.width > preview.height


def test_originals_unchanged_byte_for_byte(
    settings: Settings, test_photos: dict[str, list[Path]]
) -> None:
    stored = [
        store_original(settings.data_dir, p, max_bytes=MAX)
        for paths in test_photos.values()
        for p in paths
    ]

    def state() -> list[tuple[str, int]]:
        return [
            (
                hashlib.sha256((settings.data_dir / s.relpath).read_bytes()).hexdigest(),
                (settings.data_dir / s.relpath).stat().st_mtime_ns,
            )
            for s in stored
        ]

    before = state()
    for s in stored:
        for _ in range(2):
            render_previews(settings.data_dir, s.relpath, uuid7(), 1, max_pixels=PIXELS)
    with pytest.raises(Image.DecompressionBombError):
        render_previews(settings.data_dir, stored[0].relpath, uuid7(), 1, max_pixels=1000)
    assert state() == before
    assert [s.sha256 for s in stored] == [h for h, _ in before]


def test_child_error_is_reraised(settings: Settings) -> None:
    broken = settings.data_dir / "broken.jpg"
    broken.write_bytes(b"\xff\xd8\xff garbage")
    with pytest.raises(RuntimeError, match="UnidentifiedImageError"):
        render_previews(settings.data_dir, "broken.jpg", uuid7(), 1, max_pixels=PIXELS)


def test_child_death_is_reported(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(previews, "_render_child", jobhelpers.die_child)
    with pytest.raises(RuntimeError, match="exit code 3"):
        render_previews(settings.data_dir, "x.jpg", uuid7(), 1, max_pixels=PIXELS)


def test_preview_job_via_worker(
    settings: Settings,
    db: Session,
    test_photos: dict[str, list[Path]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(previews, "get_settings", lambda: settings)
    stored = store_original(settings.data_dir, test_photos["front"][0], max_bytes=MAX)
    side_id = uuid7()
    job_id = enqueue(
        db,
        "previews.render",
        {"relpath": stored.relpath, "side_id": str(side_id), "edit_version": 1},
        priority=Priority.PREVIEW,
    )
    db.commit()
    run_until(settings, lambda: load(db, job_id).state == "done")
    assert all((settings.data_dir / p).is_file() for p in preview_relpaths(side_id, 1).values())
