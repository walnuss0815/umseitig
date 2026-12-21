import hashlib
from pathlib import Path
from uuid import UUID, uuid7

import pytest
from PIL import Image
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from tests import jobhelpers
from tests.photos.generate import generate_files
from tests.test_import_models import make_side, make_source
from tests.test_queue import load, run_until
from umseitig.config import Settings
from umseitig.jobs.queue import Priority, enqueue
from umseitig.models import Job, PhotoSide
from umseitig.storage import child, formats, previews
from umseitig.storage.originals import store_original
from umseitig.storage.previews import preview_relpaths, render_previews

MAX = 300 * 1024 * 1024
PIXELS = 200_000_000


def longest(path: Path) -> int:
    with Image.open(path) as image:
        return max(image.size)


@pytest.mark.timeout(300)  # 50 s: stores and renders every test photo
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


@pytest.mark.parametrize(("newer", "kept"), [(("400", "2048", "full"), False), (("400",), True)])
def test_a_late_render_goes_only_for_a_complete_newer_version(
    settings: Settings,
    test_photos: dict[str, list[Path]],
    newer: tuple[str, ...],
    kept: bool,
) -> None:
    stored = store_original(settings.data_dir, test_photos["front"][0], max_bytes=MAX)
    side_id = uuid7()
    for kind in newer:
        path = settings.data_dir / preview_relpaths(side_id, 2)[kind]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
    render_previews(settings.data_dir, stored.relpath, side_id, 1, max_pixels=PIXELS)
    assert all(
        (settings.data_dir / p).exists() == kept for p in preview_relpaths(side_id, 1).values()
    )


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


@pytest.mark.timeout(400)  # 80-110 s: stores and renders every test photo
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


def test_16_bit_grayscale_is_not_clipped(settings: Settings, tmp_path: Path) -> None:
    source = tmp_path / "deep.tif"
    Image.new("I;16", (64, 48), 32768).save(source)
    stored = store_original(settings.data_dir, source, max_bytes=MAX)
    side_id = uuid7()
    render_previews(settings.data_dir, stored.relpath, side_id, 1, max_pixels=PIXELS)
    for relpath in preview_relpaths(side_id, 1).values():
        with Image.open(settings.data_dir / relpath) as preview:
            red, green, blue = preview.convert("RGB").getpixel((10, 10))  # type: ignore[misc]
        assert abs(red - 128) <= 2 and abs(green - 128) <= 2 and abs(blue - 128) <= 2


@pytest.mark.parametrize("mode", ["I;16", "I"])
def test_to_srgb_scales_deep_grayscale(mode: str) -> None:
    image = formats.to_srgb(Image.new(mode, (4, 4), 32768))
    assert image.mode == "RGB"
    assert abs(image.getpixel((0, 0))[0] - 128) <= 2  # type: ignore[index]


def test_child_error_is_reraised(settings: Settings) -> None:
    broken = settings.data_dir / "broken.jpg"
    broken.write_bytes(b"\xff\xd8\xff garbage")
    with pytest.raises(RuntimeError, match="UnidentifiedImageError"):
        render_previews(settings.data_dir, "broken.jpg", uuid7(), 1, max_pixels=PIXELS)


def test_child_death_is_reported(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(child, "_child", jobhelpers.die_child)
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
    side = make_side(make_source(db))
    db.add(side)
    db.commit()
    side_id = side.id
    job_id = enqueue(
        db,
        "previews.render",
        {"relpath": stored.relpath, "side_id": str(side_id), "edit_version": 1},
        priority=Priority.PREVIEW,
    )
    db.commit()
    run_until(settings, lambda: load(db, job_id).state == "done")
    assert all((settings.data_dir / p).is_file() for p in preview_relpaths(side_id, 1).values())


def test_preview_job_skips_a_purged_side(
    settings: Settings,
    engine: Engine,
    test_photos: dict[str, list[Path]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(previews, "get_settings", lambda: settings)
    stored = store_original(settings.data_dir, test_photos["front"][0], max_bytes=MAX)
    side_id = uuid7()
    previews.render_job({"relpath": stored.relpath, "side_id": str(side_id), "edit_version": 0})
    assert not (settings.data_dir / "previews").exists()


def test_preview_job_leaves_nothing_when_the_side_is_purged_meanwhile(
    settings: Settings,
    engine: Engine,
    db: Session,
    test_photos: dict[str, list[Path]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(previews, "get_settings", lambda: settings)
    stored = store_original(settings.data_dir, test_photos["front"][0], max_bytes=MAX)
    side = make_side(make_source(db))
    db.add(side)
    db.commit()
    side_id = side.id

    def render_and_purge(
        data_dir: Path, relpath: str, side_id: UUID, version: int, **_: object
    ) -> None:
        for path in preview_relpaths(side_id, version).values():
            (data_dir / path).parent.mkdir(parents=True, exist_ok=True)
            (data_dir / path).write_bytes(b"x")
        db.delete(db.get_one(PhotoSide, side_id))
        db.commit()

    monkeypatch.setattr(previews, "render_previews", render_and_purge)
    previews.render_job({"relpath": stored.relpath, "side_id": str(side_id), "edit_version": 0})
    assert not list((settings.data_dir / "previews").rglob("*-0-*"))


def test_preview_job_swallows_a_failed_render_of_a_purged_side(
    settings: Settings,
    engine: Engine,
    db: Session,
    test_photos: dict[str, list[Path]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(previews, "get_settings", lambda: settings)
    stored = store_original(settings.data_dir, test_photos["front"][0], max_bytes=MAX)
    side = make_side(make_source(db))
    db.add(side)
    db.commit()
    side_id = side.id

    def purge_then_fail(
        data_dir: Path, relpath: str, side_id: UUID, version: int, **_: object
    ) -> None:
        for path in preview_relpaths(side_id, version).values():
            (data_dir / path).parent.mkdir(parents=True, exist_ok=True)
            (data_dir / path).write_bytes(b"x")
        db.delete(db.get_one(PhotoSide, side_id))
        db.commit()
        raise RuntimeError("FileNotFoundError: the original is gone")

    monkeypatch.setattr(previews, "render_previews", purge_then_fail)
    previews.render_job({"relpath": stored.relpath, "side_id": str(side_id), "edit_version": 0})
    assert not list((settings.data_dir / "previews").rglob("*-0-*"))


def test_preview_job_still_fails_when_the_side_exists(
    settings: Settings,
    engine: Engine,
    db: Session,
    test_photos: dict[str, list[Path]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(previews, "get_settings", lambda: settings)
    stored = store_original(settings.data_dir, test_photos["front"][0], max_bytes=MAX)
    side = make_side(make_source(db))
    db.add(side)
    db.commit()

    def fail(*_: object, **__: object) -> None:
        raise RuntimeError("unreadable")

    monkeypatch.setattr(previews, "render_previews", fail)
    with pytest.raises(RuntimeError, match="unreadable"):
        previews.render_job({"relpath": stored.relpath, "side_id": str(side.id), "edit_version": 0})


@pytest.mark.parametrize(
    ("kind", "media_type", "page_index"),
    [("pdf_2page", "application/pdf", 1), ("tiff_3page", "image/tiff", 2)],
)
def test_page_aware_previews(
    settings: Settings, tmp_path: Path, kind: str, media_type: str, page_index: int
) -> None:
    source = generate_files(tmp_path / "files")[kind]
    stored = store_original(settings.data_dir, source, max_bytes=MAX)
    side_id = uuid7()
    render_previews(
        settings.data_dir,
        stored.relpath,
        side_id,
        1,
        max_pixels=PIXELS,
        media_type=media_type,
        page_index=page_index,
    )
    assert all((settings.data_dir / p).is_file() for p in preview_relpaths(side_id, 1).values())


def test_no_render_is_queued_without_a_stored_original(db: Session) -> None:
    source = make_source(db)  # never stored: no stored_relpath
    side = make_side(source)
    db.add(side)
    db.flush()
    assert previews.enqueue_render(db, side) is False
    previews.rerender(db, side)
    assert db.scalars(select(Job)).all() == []
