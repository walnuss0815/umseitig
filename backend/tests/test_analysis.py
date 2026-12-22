import io
import random
from collections.abc import Callable, Collection
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageEnhance, ImageFilter
from sqlalchemy import Engine, delete, select, update
from sqlalchemy.orm import Session

from tests.photos.generate import generate
from tests.test_import_models import make_side, make_source
from tests.test_queue import run_until
from tests.test_trash import discarded, trashed
from umseitig.analysis import front, pairs
from umseitig.analysis.front import fingerprint
from umseitig.analysis.hash import THRESHOLD, distance
from umseitig.analysis.pairs import Candidate, delete_pairs, find_pairs, suggested_keep
from umseitig.analysis.quality import RESCAN_BELOW
from umseitig.analysis.schedule import schedule_search
from umseitig.config import Settings
from umseitig.imports import sessions
from umseitig.imports.sessions import delete_photos
from umseitig.jobs.locks import acquire_lock, release_lock
from umseitig.jobs.queue import Priority, RetryLater, claim, enqueue
from umseitig.library import trash
from umseitig.models import DuplicatePair, Job, Photo, PhotoSide, SourceFile, User, WorkerLock
from umseitig.storage import child, previews
from umseitig.storage.originals import store_original

MAX = 300 * 1024 * 1024
T0 = datetime(2026, 1, 1, tzinfo=UTC)
CLOCK = datetime.now(UTC) + timedelta(days=90)
OLD = CLOCK - timedelta(days=31)


@pytest.fixture(scope="module")
def fronts(tmp_path_factory: pytest.TempPathFactory) -> list[Image.Image]:
    paths = generate(tmp_path_factory.mktemp("fronts"), seed=0, count=4)["front"]
    return [Image.open(p).convert("RGB") for p in paths]


@pytest.fixture(autouse=True)
def _settings(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    for module in (front, pairs, previews):
        monkeypatch.setattr(module, "get_settings", lambda: settings)


def turned(degrees: int) -> Callable[[Image.Image], Image.Image]:
    return lambda image: image.rotate(-degrees, expand=True)  # clockwise


def cropped(image: Image.Image, share: float = 0.08) -> Image.Image:
    dx, dy = int(image.width * share), int(image.height * share)
    return image.crop((dx, dy, image.width - dx, image.height - dy))


def recompressed(image: Image.Image) -> Image.Image:
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=40)
    with Image.open(io.BytesIO(buffer.getvalue())) as copy:
        return copy.convert("RGB").resize((image.width // 2, image.height // 2))


def crop_copy(image: Image.Image) -> Image.Image:
    return recompressed(cropped(image))


VARIANTS: dict[str, tuple[Callable[[Image.Image], Image.Image], int]] = {
    "turned 90": (turned(90), 90),
    "turned 180": (turned(180), 180),
    "turned 270": (turned(270), 270),
    "cropped 8 %, JPEG 40, half size": (crop_copy, 0),
    "cropped and turned 90": (lambda image: turned(90)(crop_copy(image)), 90),
}


def overexposed(image: Image.Image) -> Image.Image:
    return image.point(lambda v: min(255, int(v * 2.5)))


def print_of(image: Image.Image, size: tuple[int, int] = (1200, 1800)) -> Image.Image:
    """The picture scanned as a print: 4 x 6 inches at 300 dpi by default."""
    return image.resize(size, Image.Resampling.LANCZOS)


def hashes_of(image: Image.Image) -> list[str]:
    return fingerprint(image)["hashes"]  # type: ignore[no-any-return]


@pytest.mark.parametrize("name", VARIANTS)
def test_a_changed_copy_is_found_with_its_rotation(name: str, fronts: list[Image.Image]) -> None:
    change, rotation = VARIANTS[name]
    for original in fronts:
        nearest, found = distance(hashes_of(original), hashes_of(change(original)))
        assert nearest <= THRESHOLD
        assert found == rotation


def test_unrelated_photos_are_far_apart(fronts: list[Image.Image]) -> None:
    sets = [hashes_of(f) for f in fronts]
    copies = [hashes_of(crop_copy(f)) for f in fronts]
    for i, mine in enumerate(sets):
        for j, other in enumerate(sets):
            if i != j:
                assert distance(mine, other)[0] > THRESHOLD
                assert distance(mine, copies[j])[0] > THRESHOLD


def test_good_prints_are_not_flagged_for_rescan(fronts: list[Image.Image]) -> None:
    for original in fronts:
        for size in ((1200, 1800), (750, 1050)):  # 4 x 6 and 2.5 x 3.5 inches at 300 dpi
            assert fingerprint(print_of(original, size), 300)["total"] >= RESCAN_BELOW


def test_a_faded_scan_is_not_flagged_for_rescan(fronts: list[Image.Image]) -> None:
    for original in fronts:
        faded = ImageEnhance.Contrast(print_of(original)).enhance(0.4)
        assert fingerprint(faded, 300)["total"] >= RESCAN_BELOW


@pytest.mark.parametrize("weak", ["blur 2", "blur 4", "gain 2.5"])
def test_weak_scans_rank_below_the_good_one_and_are_flagged(
    weak: str, fronts: list[Image.Image]
) -> None:
    changes: dict[str, Callable[[Image.Image], Image.Image]] = {
        "blur 2": lambda image: image.filter(ImageFilter.GaussianBlur(2)),
        "blur 4": lambda image: image.filter(ImageFilter.GaussianBlur(4)),
        "gain 2.5": overexposed,
    }
    for original in fronts:
        good = fingerprint(print_of(original), 300)["total"]
        bad = fingerprint(changes[weak](print_of(original)), 300)["total"]
        assert bad < good
        assert bad < RESCAN_BELOW


def test_resolution_follows_the_dpi_else_the_short_edge(fronts: list[Image.Image]) -> None:
    image = print_of(fronts[1], (600, 900))
    assert fingerprint(image, 300)["resolution"] == 100
    assert fingerprint(image, 200)["resolution"] == 50
    assert fingerprint(image, 150)["resolution"] == 25
    assert fingerprint(image)["resolution"] == pytest.approx(25)  # 600 px short edge


def test_a_dark_scan_is_flagged_for_rescan(fronts: list[Image.Image]) -> None:
    for original in fronts:
        good = fingerprint(print_of(original), 300)["total"]
        dark = fingerprint(print_of(original).point(lambda v: v // 3), 300)["total"]
        assert dark < good
        assert dark < RESCAN_BELOW


@pytest.mark.parametrize("dpi", [72, 96, 149])
def test_an_implausible_dpi_counts_as_unknown(dpi: int, fronts: list[Image.Image]) -> None:
    wide = print_of(fronts[1], (2400, 3600))  # the 72 dpi is only a default of the file
    assert fingerprint(wide, dpi)["resolution"] == 100
    assert fingerprint(wide, dpi)["total"] == fingerprint(wide)["total"]


def test_the_total_is_capped_by_the_weakest_of_sharpness_and_exposure(
    fronts: list[Image.Image],
) -> None:
    result = fingerprint(print_of(fronts[1]).filter(ImageFilter.GaussianBlur(6)), 300)
    assert result["total"] <= 10 + min(result["sharpness"], result["exposure"])


# --- with the database -----------------------------------------------------------------------


def save(image: Image.Image, folder: Path, name: str) -> Path:
    path = folder / name
    folder.mkdir(parents=True, exist_ok=True)
    image.save(path)
    return path


def add_photo(
    db: Session,
    settings: Settings,
    path: Path,
    *,
    back: bool = False,
    visible: bool = True,
    deleted: bool = False,
    minutes: int = 0,
    dpi: int | None = None,
) -> Photo:
    stored = store_original(settings.data_dir, path, max_bytes=MAX)
    source = SourceFile(
        channel="upload",
        original_name=path.name,
        state="imported",
        sha256=stored.sha256,
        stored_relpath=stored.relpath,
        media_type=stored.media_type,
        first_seen_at=T0 + timedelta(minutes=minutes),
    )
    db.add(source)
    db.flush()
    photo = Photo(
        visible=visible,
        scanned_at=T0 + timedelta(minutes=minutes),
        deleted_at=T0 if deleted else None,
    )
    db.add(photo)
    db.flush()
    db.add(make_side(source, 0, kind="front", photo_id=photo.id, dpi=dpi))
    if back:
        db.add(make_side(make_source(db), 0, kind="back", photo_id=photo.id))
    db.commit()
    return photo


def front_of(db: Session, photo: Photo) -> PhotoSide:
    db.expire_all()
    return db.scalars(
        select(PhotoSide).where(PhotoSide.photo_id == photo.id, PhotoSide.kind == "front")
    ).one()


def analyse(db: Session, *photos: Photo) -> None:
    for photo in photos:
        front.analysis_job({"side_id": str(front_of(db, photo).id)})


def pair_of(db: Session, one: Photo, two: Photo) -> DuplicatePair | None:
    db.expire_all()
    low, high = sorted((one.id, two.id))
    return db.get(DuplicatePair, (low, high))


def all_pairs(db: Session) -> list[DuplicatePair]:
    db.expire_all()
    return list(db.scalars(select(DuplicatePair)))


def test_analysis_job_stores_values_and_queues_the_search(
    db: Session, settings: Settings, fronts: list[Image.Image], tmp_path: Path
) -> None:
    photo = add_photo(db, settings, save(fronts[1], tmp_path, "a.png"))
    side = front_of(db, photo)
    side.edit_version = 3
    db.commit()

    analyse(db, photo)

    side = front_of(db, photo)
    assert side.analysed_version == 3
    assert [len(h) for h in (side.hash_0, side.hash_90, side.hash_180, side.hash_270)] == [48] * 4  # type: ignore[arg-type]
    assert side.quality_total is not None and 0 <= side.quality_total <= 100
    assert db.scalars(select(Job.type).where(Job.state == "queued")).all() == ["duplicates.search"]


def test_analysis_applies_the_crop(
    db: Session, settings: Settings, fronts: list[Image.Image], tmp_path: Path
) -> None:
    original = add_photo(db, settings, save(fronts[1], tmp_path, "a.png"))
    margin = Image.new("RGB", (fronts[1].width + 400, fronts[1].height + 400), (230, 230, 230))
    margin.paste(fronts[1], (200, 200))
    framed = add_photo(db, settings, save(margin, tmp_path, "b.png"))
    side = front_of(db, framed)
    w, h = margin.size
    left, top, right, bottom = (
        200 / w,
        200 / h,
        (200 + fronts[1].width) / w,
        (200 + fronts[1].height) / h,
    )
    side.crop = [[left, top], [right, top], [right, bottom], [left, bottom]]
    db.commit()

    analyse(db, original, framed)

    assert find_pairs(db) == 1
    (pair,) = all_pairs(db)
    assert (pair.kind, pair.rotation) == ("similar", 0)


def framed_pair(
    db: Session, settings: Settings, fronts: list[Image.Image], tmp_path: Path
) -> tuple[Photo, Photo]:
    original = add_photo(db, settings, save(fronts[1], tmp_path, "a.png"))
    margin = Image.new("RGB", (fronts[1].width + 400, fronts[1].height + 400), (230, 230, 230))
    margin.paste(fronts[1], (200, 200))
    framed = add_photo(db, settings, save(margin, tmp_path, "b.png"))
    w, h = margin.size
    left, top = 200 / w, 200 / h
    right, bottom = (200 + fronts[1].width) / w, (200 + fronts[1].height) / h
    front_of(db, framed).crop = [[left, top], [right, top], [right, bottom], [left, bottom]]
    db.commit()
    analyse(db, original, framed)
    assert find_pairs(db) == 1
    return original, framed


def recrop(db: Session, photo: Photo) -> None:
    side = front_of(db, photo)
    side.crop = [[0.0, 0.0], [0.3, 0.0], [0.3, 0.3], [0.0, 0.3]]
    side.edit_version += 1
    db.commit()


def test_an_open_similar_pair_goes_when_a_new_crop_makes_the_photos_differ(
    db: Session, settings: Settings, fronts: list[Image.Image], tmp_path: Path
) -> None:
    original, framed = framed_pair(db, settings, fronts, tmp_path)

    recrop(db, framed)
    find_pairs(db)
    assert pair_of(db, original, framed) is not None  # the new crop is not analysed yet

    analyse(db, framed)
    find_pairs(db)

    assert all_pairs(db) == []


def test_a_decided_pair_stays_when_a_new_crop_makes_the_photos_differ(
    db: Session, settings: Settings, fronts: list[Image.Image], tmp_path: Path
) -> None:
    original, framed = framed_pair(db, settings, fronts, tmp_path)
    (pair,) = all_pairs(db)
    pair.state = "not_duplicate"
    db.commit()

    recrop(db, framed)
    analyse(db, framed)
    find_pairs(db)

    (pair,) = all_pairs(db)
    assert pair.state == "not_duplicate"


def test_the_search_finds_every_kind_of_copy_and_nothing_else(
    db: Session, settings: Settings, fronts: list[Image.Image], tmp_path: Path
) -> None:
    path = save(fronts[1], tmp_path, "original.png")
    original = add_photo(db, settings, path, minutes=0)
    same_file = add_photo(db, settings, path, minutes=1)
    sideways = add_photo(db, settings, save(turned(90)(fronts[1]), tmp_path, "turned.png"))
    smaller = add_photo(db, settings, save(crop_copy(fronts[1]), tmp_path, "copy.png"))
    other = add_photo(db, settings, save(fronts[2], tmp_path, "other.png"))
    analyse(db, original, same_file, sideways, smaller, other)

    assert find_pairs(db) == 6

    found = {frozenset((p.photo_a, p.photo_b)): p for p in all_pairs(db)}
    related = [original, same_file, sideways, smaller]
    assert len(found) == 6
    assert all(other.id not in key for key in found)
    identical = found[frozenset((original.id, same_file.id))]
    assert (identical.kind, identical.distance, identical.rotation) == ("identical", 0, 0)
    assert [p.kind for p in found.values()].count("identical") == 1
    pair = pair_of(db, original, sideways)
    assert pair is not None and pair.kind == "similar"
    low_is_original = pair.photo_a == original.id
    assert pair.rotation == (90 if low_is_original else 270)
    assert all(
        p.state == "open" and p.suggested_keep in (p.photo_a, p.photo_b) for p in found.values()
    )
    assert {i for key in found for i in key} == {p.id for p in related}


def test_a_byte_identical_import_is_found_before_any_analysis(
    db: Session, settings: Settings, fronts: list[Image.Image], tmp_path: Path
) -> None:
    path = save(fronts[1], tmp_path, "original.png")
    one, two = add_photo(db, settings, path), add_photo(db, settings, path)
    add_photo(db, settings, save(fronts[2], tmp_path, "other.png"))

    pairs.search_job({})

    (pair,) = all_pairs(db)
    assert (pair.kind, {pair.photo_a, pair.photo_b}) == ("identical", {one.id, two.id})
    assert db.scalars(select(Job).where(Job.type == "analysis.front")).all()


def test_the_search_only_pairs_visible_photos_that_are_not_trashed(
    db: Session, settings: Settings, fronts: list[Image.Image], tmp_path: Path
) -> None:
    path = save(fronts[1], tmp_path, "original.png")
    shown = add_photo(db, settings, path)
    add_photo(db, settings, path, visible=False)
    add_photo(db, settings, path, deleted=True)
    analyse(db, *db.scalars(select(Photo)).all())

    assert find_pairs(db) == 0
    assert pair_of(db, shown, shown) is None


def test_a_pair_marked_not_a_duplicate_does_not_come_back(
    db: Session, settings: Settings, fronts: list[Image.Image], tmp_path: Path
) -> None:
    path = save(fronts[1], tmp_path, "original.png")
    one, two = add_photo(db, settings, path), add_photo(db, settings, path)
    other = add_photo(db, settings, save(turned(180)(fronts[1]), tmp_path, "turned.png"))
    analyse(db, one, two, other)
    assert find_pairs(db) == 3
    for pair in all_pairs(db):
        pair.state = "not_duplicate"
    db.commit()

    assert find_pairs(db) == 0
    pairs.search_job({})

    assert [p.state for p in all_pairs(db)] == ["not_duplicate"] * 3


def test_a_known_pair_keeps_its_distance_and_state(
    db: Session, settings: Settings, fronts: list[Image.Image], tmp_path: Path
) -> None:
    path = save(fronts[1], tmp_path, "original.png")
    one, two = add_photo(db, settings, path), add_photo(db, settings, path)
    low, high = sorted((one.id, two.id))
    db.add(
        DuplicatePair(
            photo_a=low,
            photo_b=high,
            kind="similar",
            distance=7,
            state="merged",
            merged_keep=low,
        )
    )
    db.commit()

    assert find_pairs(db) == 0

    (pair,) = all_pairs(db)
    assert (pair.kind, pair.distance, pair.state) == ("similar", 7, "merged")


def candidate(**fields: object) -> Candidate:
    values: dict[str, object] = {
        "scanned_at": T0,
        "has_back": False,
        "quality": 50.0,
        "sha256": None,
        "page_index": 0,
        "hashes": None,
        "side_id": UUID(int=1),
        "version": None,
    }
    return Candidate(**{"photo_id": UUID(int=1), **values, **fields})  # type: ignore[arg-type]


def test_the_suggested_keep_prefers_quality_then_a_back_then_the_older_import() -> None:
    a, b = UUID(int=1), UUID(int=2)
    assert suggested_keep(candidate(photo_id=a, quality=60), candidate(photo_id=b, quality=70)) == b
    assert suggested_keep(candidate(photo_id=a, quality=70), candidate(photo_id=b, quality=60)) == a
    both = {"quality": 50.0}
    assert (
        suggested_keep(candidate(photo_id=a, **both), candidate(photo_id=b, has_back=True, **both))
        == b
    )
    assert (
        suggested_keep(
            candidate(photo_id=a, has_back=True, quality=1), candidate(photo_id=b, quality=2)
        )
        == b
    )
    later = {"scanned_at": T0 + timedelta(days=1)}
    assert suggested_keep(candidate(photo_id=a, **later), candidate(photo_id=b)) == b
    assert suggested_keep(candidate(photo_id=a), candidate(photo_id=b, **later)) == a
    assert (
        suggested_keep(candidate(photo_id=a, quality=None), candidate(photo_id=b, quality=0)) == b
    )


def test_the_search_suggests_the_sharper_scan_and_updates_it_later(
    db: Session, settings: Settings, fronts: list[Image.Image], tmp_path: Path
) -> None:
    sharp = add_photo(db, settings, save(fronts[1], tmp_path, "sharp.png"), minutes=5)
    soft = add_photo(
        db, settings, save(fronts[1].filter(ImageFilter.GaussianBlur(2)), tmp_path, "soft.png")
    )
    analyse(db, sharp)
    pairs.search_job({})
    assert all_pairs(db) == []  # the blurred copy is not analysed yet

    analyse(db, soft)
    pairs.search_job({})

    (pair,) = all_pairs(db)
    assert pair.suggested_keep == sharp.id


def test_the_search_queues_analyses_once(
    db: Session, settings: Settings, fronts: list[Image.Image], tmp_path: Path
) -> None:
    for n in range(3):
        add_photo(db, settings, save(fronts[n], tmp_path, f"{n}.png"))
    add_photo(db, settings, save(fronts[3], tmp_path, "hidden.png"), visible=False)
    for _ in range(2):
        pairs.search_job({})

    queued = db.scalars(select(Job).where(Job.type == "analysis.front")).all()
    assert len(queued) == 3
    assert {j.priority for j in queued} == {Priority.ANALYSIS}


def test_the_backfill_at_worker_start_queues_one_search(db: Session, settings: Settings) -> None:
    for _ in range(2):
        schedule_search(db)
        db.commit()
    assert db.scalars(select(Job.type).where(Job.type == "duplicates.search")).all() == [
        "duplicates.search"
    ]

    def states() -> list[str]:
        db.expire_all()
        return sorted(db.scalars(select(Job.state).where(Job.type == "duplicates.search")))

    run_until(settings, lambda: states() == ["done"])


def test_a_search_asked_for_while_one_runs_is_not_lost(db: Session) -> None:
    job_id = enqueue(db, "duplicates.search", {}, priority=Priority.ANALYSIS)
    db.commit()
    db.get_one(Job, job_id).state = "running"
    db.commit()

    schedule_search(db)
    db.commit()

    assert sorted(db.scalars(select(Job.state).where(Job.type == "duplicates.search"))) == [
        "queued",
        "running",
    ]


def test_previews_then_imports_then_analysis_then_export(db: Session, engine: Engine) -> None:
    assert Priority.PREVIEW < Priority.IMPORT < Priority.ANALYSIS < Priority.EXPORT
    now = datetime.now(UTC)
    for kind, priority in (
        ("export", Priority.EXPORT),
        ("analysis", Priority.ANALYSIS),
        ("preview", Priority.PREVIEW),
        ("import", Priority.IMPORT),
    ):
        enqueue(db, kind, {}, priority=priority)
    db.commit()
    order = [claim(engine, "w", now + timedelta(minutes=1)) for _ in range(4)]
    assert [j.type for j in order if j] == ["preview", "import", "analysis", "export"]


def test_a_finished_render_queues_the_analysis_once(
    db: Session, settings: Settings, fronts: list[Image.Image], tmp_path: Path
) -> None:
    photo = add_photo(db, settings, save(fronts[1], tmp_path, "a.png"))
    side = front_of(db, photo)
    file = db.get_one(SourceFile, side.source_file_id)
    payload = {
        "relpath": file.stored_relpath,
        "side_id": str(side.id),
        "edit_version": 0,
        "media_type": file.media_type,
    }

    previews.render_job(payload)
    previews.render_job(payload)

    (job,) = db.scalars(select(Job).where(Job.type == "analysis.front")).all()
    assert (job.priority, job.payload, job.dedupe_key) == (
        Priority.ANALYSIS,
        {"side_id": str(side.id)},
        f"analysis:{side.id}:0",
    )


def test_analysis_leaves_a_side_that_is_not_a_front(
    db: Session, settings: Settings, fronts: list[Image.Image], tmp_path: Path
) -> None:
    photo = add_photo(db, settings, save(fronts[1], tmp_path, "a.png"))
    side = front_of(db, photo)
    side.kind, side.photo_id = "pending", None
    db.commit()

    front.analysis_job({"side_id": str(side.id)})
    front.analysis_job({"side_id": str(UUID(int=5))})

    db.refresh(side)
    assert side.analysed_version is None and side.hash_0 is None
    assert db.scalars(select(Job)).all() == []


def test_analysis_drops_a_result_made_stale_by_a_crop_change(
    db: Session,
    settings: Settings,
    fronts: list[Image.Image],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    photo = add_photo(db, settings, save(fronts[1], tmp_path, "a.png"))
    side_id = front_of(db, photo).id
    real: Callable[..., Any] = child.run_in_child

    def crop_changes_meanwhile(*args: Any, **kwargs: float) -> Any:
        result = real(*args, **kwargs)
        with Session(db.get_bind()) as other:
            other.get_one(PhotoSide, side_id).edit_version = 1
            other.commit()
        return result

    monkeypatch.setattr(front, "run_in_child", crop_changes_meanwhile)
    front.analysis_job({"side_id": str(side_id)})

    side = front_of(db, photo)
    assert side.analysed_version is None and side.hash_0 is None


def test_restoring_a_photo_queues_a_search(
    db: Session, settings: Settings, make_user: Callable[..., User]
) -> None:
    photo = trashed(db, settings.data_dir, OLD)
    assert db.scalars(select(Job)).all() == []

    assert trash.restore(db, make_user("editor"), [photo.id], []) == (None, [])
    db.commit()

    assert db.scalars(select(Job.type)).all() == ["duplicates.search"]


# --- cleanup ---------------------------------------------------------------------------------


def two_with_a_pair(db: Session, settings: Settings, tmp_path: Path) -> tuple[Photo, Photo]:
    one = add_photo(db, settings, save(Image.new("RGB", (40, 40), "red"), tmp_path, "r.png"))
    two = add_photo(
        db, settings, save(Image.new("RGB", (40, 40), "blue"), tmp_path, "b.png"), back=True
    )
    low, high = sorted((one.id, two.id))
    back = db.scalars(
        select(PhotoSide).where(PhotoSide.photo_id == two.id, PhotoSide.kind == "back")
    ).one()
    db.add(
        DuplicatePair(
            photo_a=low,
            photo_b=high,
            kind="similar",
            distance=3,
            suggested_keep=low,
            state="merged",
            merged_keep=low,
            merged_back_side_id=back.id,
            merged_displaced_back_side_id=back.id,
        )
    )
    db.commit()
    return one, two


def test_delete_photos_removes_their_pairs(db: Session, settings: Settings, tmp_path: Path) -> None:
    one, two = two_with_a_pair(db, settings, tmp_path)
    third = add_photo(db, settings, save(Image.new("RGB", (40, 40), "green"), tmp_path, "g.png"))
    low, high = sorted((two.id, third.id))
    db.add(DuplicatePair(photo_a=low, photo_b=high, kind="similar", distance=3))
    db.commit()

    delete_pairs(db, [one.id])
    db.commit()
    assert len(all_pairs(db)) == 1

    db.execute(select(Photo))  # sides are detached before the photo goes, as the import reset does
    for side in db.scalars(select(PhotoSide).where(PhotoSide.photo_id == two.id)):
        side.kind, side.photo_id = "pending", None
    db.flush()
    db.execute(
        update(DuplicatePair).values(merged_back_side_id=None, merged_displaced_back_side_id=None)
    )
    delete_photos(db, [two.id])
    db.commit()
    assert all_pairs(db) == []


def test_purge_removes_the_pairs_of_purged_photos(
    db: Session, settings: Settings, tmp_path: Path
) -> None:
    one, two = two_with_a_pair(db, settings, tmp_path)
    live = add_photo(db, settings, save(Image.new("RGB", (40, 40), "green"), tmp_path, "g.png"))
    low, high = sorted((one.id, live.id))
    db.add(DuplicatePair(photo_a=low, photo_b=high, kind="similar", distance=3))
    db.commit()
    db.get_one(Photo, two.id).deleted_at = OLD
    db.commit()

    trash.purge_expired(db, settings.data_dir, CLOCK)

    db.expire_all()
    assert db.get(Photo, two.id) is None
    assert [(p.photo_a, p.photo_b) for p in all_pairs(db)] == [(low, high)]


# --- grid ------------------------------------------------------------------------------------


def listed(api: TestClient, **params: object) -> list[str]:
    response = api.get("/api/v1/photos", params=params)  # type: ignore[arg-type]
    assert response.status_code == 200
    return [i["id"] for i in response.json()["items"]]


def test_the_rescan_filter_lists_fronts_below_40(
    db: Session,
    settings: Settings,
    fronts: list[Image.Image],
    tmp_path: Path,
    login_as: Callable[[str], TestClient],
) -> None:
    api = login_as("editor")
    weak, borderline, fine, unknown = (
        add_photo(db, settings, save(fronts[n], tmp_path, f"{n}.png"), minutes=n) for n in range(4)
    )
    for photo, total in ((weak, 39.9), (borderline, 40.0), (fine, 90.0)):
        front_of(db, photo).quality_total = total
        db.commit()

    assert listed(api, rescan=True) == [str(weak.id)]
    assert len(listed(api)) == 4
    assert unknown.id


def test_weak_scans_are_listed_for_rescan_and_good_ones_are_not(
    db: Session,
    settings: Settings,
    fronts: list[Image.Image],
    tmp_path: Path,
    login_as: Callable[[str], TestClient],
) -> None:
    api = login_as("editor")
    base = print_of(fronts[1])
    images = {
        "good": base,
        "small": print_of(fronts[2], (750, 1050)),
        "faded": ImageEnhance.Contrast(base).enhance(0.4),
        "blurred": base.filter(ImageFilter.GaussianBlur(2)),
        "bright": overexposed(base),
    }
    photos = {
        name: add_photo(db, settings, save(image, tmp_path, f"{name}.png"), minutes=n, dpi=300)
        for n, (name, image) in enumerate(images.items())
    }
    analyse(db, *photos.values())

    assert listed(api, rescan=True) == [str(photos[n].id) for n in ("blurred", "bright")]


def test_the_analysis_reads_the_dpi_of_the_side(
    db: Session, settings: Settings, fronts: list[Image.Image], tmp_path: Path
) -> None:
    at_300 = add_photo(db, settings, save(fronts[1], tmp_path, "a.png"), dpi=300)
    unknown = add_photo(db, settings, save(fronts[2], tmp_path, "b.png"))
    analyse(db, at_300, unknown)

    assert front_of(db, at_300).quality_resolution == 100
    assert front_of(db, unknown).quality_resolution == pytest.approx(23.75)  # 590 px short edge


# --- search in steps -------------------------------------------------------------------------


def test_the_comparison_runs_with_no_transaction_open(
    db: Session,
    settings: Settings,
    fronts: list[Image.Image],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = save(fronts[1], tmp_path, "original.png")
    add_photo(db, settings, path), add_photo(db, settings, path)
    seen: list[bool] = []
    real = pairs.compare

    def watch(found: list[Candidate], fresh: Collection[UUID] | None = None) -> object:
        seen.append(db.in_transaction())
        return real(found, fresh)

    monkeypatch.setattr(pairs, "compare", watch)

    assert find_pairs(db) == 1

    assert seen == [False]


def test_a_pair_that_appears_during_the_comparison_is_kept_as_it_is(
    db: Session,
    settings: Settings,
    fronts: list[Image.Image],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = save(fronts[1], tmp_path, "original.png")
    one, two = add_photo(db, settings, path), add_photo(db, settings, path)
    low, high = sorted((one.id, two.id))
    real = pairs.compare

    def meanwhile(found: list[Candidate], fresh: Collection[UUID] | None = None) -> object:
        with Session(db.get_bind()) as other:
            other.add(DuplicatePair(photo_a=low, photo_b=high, kind="similar", distance=7))
            other.commit()
        return real(found, fresh)

    monkeypatch.setattr(pairs, "compare", meanwhile)

    assert find_pairs(db) == 0

    (pair,) = all_pairs(db)
    assert (pair.kind, pair.distance) == ("similar", 7)


def test_a_failed_analysis_is_not_queued_again(
    db: Session, settings: Settings, fronts: list[Image.Image], tmp_path: Path
) -> None:
    photo = add_photo(db, settings, save(fronts[1], tmp_path, "a.png"))
    side = front_of(db, photo)
    db.add(
        Job(
            type="analysis.front",
            payload={"side_id": str(side.id)},
            dedupe_key=f"analysis:{side.id}:{side.edit_version}",
            state="failed",
            priority=Priority.ANALYSIS,
        )
    )
    db.commit()

    pairs.search_job({})

    assert [j.state for j in db.scalars(select(Job).where(Job.type == "analysis.front"))] == [
        "failed"
    ]


def test_a_new_edit_version_is_analysed_even_after_a_failure(
    db: Session, settings: Settings, fronts: list[Image.Image], tmp_path: Path
) -> None:
    photo = add_photo(db, settings, save(fronts[1], tmp_path, "a.png"))
    side = front_of(db, photo)
    db.add(
        Job(
            type="analysis.front",
            payload={"side_id": str(side.id)},
            dedupe_key=f"analysis:{side.id}:{side.edit_version}",
            state="failed",
            priority=Priority.ANALYSIS,
        )
    )
    side.edit_version += 1
    db.commit()

    pairs.search_job({})

    assert sorted(j.state for j in db.scalars(select(Job).where(Job.type == "analysis.front"))) == [
        "failed",
        "queued",
    ]


# --- trims -----------------------------------------------------------------------------------


def trims(*values: str) -> list[str]:
    return ["".join(values)] * 4


FULL, FIVE, TEN = "0123456789abcdef", "fedcba9876543210", "13579bdf02468ace"
NOISE = ("5555555555555555", "aaaaaaaaaaaaaaaa", "0f0f0f0f0f0f0f0f")


def test_the_threshold_is_10() -> None:
    assert THRESHOLD == 10


def test_neighbouring_trims_are_compared() -> None:
    mine = trims(FULL, FIVE, TEN)
    assert distance(mine, trims(NOISE[0], FULL, NOISE[1]))[0] == 0  # 0 % against 5 %
    assert distance(mine, trims(NOISE[0], NOISE[1], FIVE))[0] == 0  # 5 % against 10 %
    assert distance(mine, trims(FULL, NOISE[0], NOISE[1]))[0] == 0  # the same trim


def test_trims_two_steps_apart_are_not_compared() -> None:
    mine = trims(FULL, FIVE, TEN)
    assert distance(mine, trims(NOISE[0], NOISE[1], FULL))[0] > THRESHOLD
    assert distance(mine, trims(TEN, NOISE[0], NOISE[1]))[0] > THRESHOLD


# --- purge -----------------------------------------------------------------------------------


def test_purge_clears_the_side_references_of_a_pair_that_stays(
    db: Session, settings: Settings, tmp_path: Path
) -> None:
    one = add_photo(db, settings, save(Image.new("RGB", (40, 40), "red"), tmp_path, "r.png"))
    two = add_photo(db, settings, save(Image.new("RGB", (40, 40), "blue"), tmp_path, "b.png"))
    gone = discarded(db, settings.data_dir, OLD)
    low, high = sorted((one.id, two.id))
    db.add(
        DuplicatePair(
            photo_a=low,
            photo_b=high,
            kind="similar",
            distance=3,
            state="merged",
            merged_keep=low,
            merged_back_side_id=gone.id,
            merged_displaced_back_side_id=gone.id,
        )
    )
    db.commit()
    gone_id = gone.id

    trash.purge_expired(db, settings.data_dir, CLOCK)

    db.expire_all()
    assert db.get(PhotoSide, gone_id) is None
    (pair,) = all_pairs(db)
    assert (pair.state, pair.merged_back_side_id, pair.merged_displaced_back_side_id) == (
        "merged",
        None,
        None,
    )


# --- renders ---------------------------------------------------------------------------------


def test_a_render_of_a_side_that_is_not_a_front_queues_no_analysis(
    db: Session, settings: Settings, fronts: list[Image.Image], tmp_path: Path
) -> None:
    photo = add_photo(db, settings, save(fronts[1], tmp_path, "a.png"))
    side = front_of(db, photo)
    file = db.get_one(SourceFile, side.source_file_id)
    side.kind, side.photo_id = "pending", None
    db.commit()

    previews.render_job(
        {
            "relpath": file.stored_relpath,
            "side_id": str(side.id),
            "edit_version": 0,
            "media_type": file.media_type,
        }
    )

    assert db.scalars(select(Job).where(Job.type == "analysis.front")).all() == []


def test_a_photo_purged_during_the_comparison_gets_no_pair(
    db: Session,
    settings: Settings,
    fronts: list[Image.Image],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = save(fronts[1], tmp_path, "original.png")
    one, two, three = (add_photo(db, settings, path) for _ in range(3))
    real = pairs.compare

    def purge_two(found: list[Candidate], fresh: Collection[UUID] | None = None) -> object:
        with Session(db.get_bind()) as other:
            other.execute(delete(PhotoSide).where(PhotoSide.photo_id == two.id))
            delete_photos(other, [two.id])
            other.commit()
        return real(found, fresh)

    monkeypatch.setattr(pairs, "compare", purge_two)

    assert find_pairs(db) == 1

    (pair,) = all_pairs(db)
    assert {pair.photo_a, pair.photo_b} == {one.id, three.id}


def test_a_viewer_cannot_use_the_rescan_filter(
    db: Session,
    settings: Settings,
    fronts: list[Image.Image],
    tmp_path: Path,
    login_as: Callable[[str], TestClient],
) -> None:
    weak, fine = (
        add_photo(db, settings, save(fronts[n], tmp_path, f"{n}.png"), minutes=n) for n in range(2)
    )
    for photo, total in ((weak, 10.0), (fine, 90.0)):
        front_of(db, photo).quality_total = total
        db.commit()

    assert listed(login_as("editor"), rescan=True) == [str(weak.id)]
    assert sorted(listed(login_as("viewer"), rescan=True)) == sorted([str(weak.id), str(fine.id)])


def test_turning_a_front_keeps_its_analysis_and_a_new_crop_drops_it(
    db: Session, settings: Settings, fronts: list[Image.Image], tmp_path: Path
) -> None:
    photo = add_photo(db, settings, save(fronts[1], tmp_path, "a.png"))
    analyse(db, photo)
    side = front_of(db, photo)
    file = db.get_one(SourceFile, side.source_file_id)

    previews.rerender(db, side, turned=True)
    db.commit()
    side = front_of(db, photo)
    assert (side.edit_version, side.analysed_version) == (1, 1)
    previews.render_job(
        {
            "relpath": file.stored_relpath,
            "side_id": str(side.id),
            "edit_version": 1,
            "media_type": file.media_type,
        }
    )
    assert db.scalars(select(Job).where(Job.type == "analysis.front")).all() == []

    previews.rerender(db, side, crop_changed=True)
    db.commit()
    side = front_of(db, photo)
    assert (side.edit_version, side.analysed_version) == (2, 1)


def test_turning_a_side_through_the_api_keeps_the_analysis_a_crop_does_not(
    db: Session,
    settings: Settings,
    fronts: list[Image.Image],
    tmp_path: Path,
    login_as: Callable[[str], TestClient],
) -> None:
    api = login_as("editor")
    photo = add_photo(db, settings, save(fronts[1], tmp_path, "a.png"))
    analyse(db, photo)
    side_id = front_of(db, photo).id

    turn = api.patch(f"/api/v1/sides/{side_id}", json={"rotation": 90, "version": photo.version})
    assert turn.status_code == 200
    side = front_of(db, photo)
    assert (side.edit_version, side.analysed_version) == (1, 1)

    quad = [[0.0, 0.0], [0.5, 0.0], [0.5, 0.5], [0.0, 0.5]]
    crop = api.patch(
        f"/api/v1/sides/{side_id}",
        json={"crop": quad, "version": db.get_one(Photo, photo.id).version},
    )
    assert crop.status_code == 200
    side = front_of(db, photo)
    assert (side.edit_version, side.analysed_version) == (2, 1)


# --- the search of the new photos ------------------------------------------------------------


def seeded_library(count: int = 80) -> list[Candidate]:
    """Random photos with close copies and turned copies among them, in id order."""
    rng = random.Random(7)  # noqa: S311

    def bits() -> str:
        return "".join(f"{rng.getrandbits(64):016x}" for _ in range(3))

    def flipped(hexes: str) -> str:
        out = ""
        for i in range(0, 48, 16):
            value = int(hexes[i : i + 16], 16)
            for _ in range(rng.randint(0, 6)):
                value ^= 1 << rng.randrange(64)
            out += f"{value:016x}"
        return out

    sets = [[bits() for _ in range(4)] for _ in range(count * 2 // 3)]
    for original in list(sets):
        if rng.random() < 0.5:
            sets.append([flipped(h) for h in original])
        elif rng.random() < 0.5:  # the copy lies on its side: its plain hash is the turned one
            sets.append([flipped(original[(i + 1) % 4]) for i in range(4)])
    rng.shuffle(sets)
    ids = sorted(UUID(int=rng.getrandbits(128)) for _ in sets)
    return [
        Candidate(i, T0, False, None, None, 0, tuple(hexes), uuid4(), 1, False)
        for i, hexes in zip(ids, sets, strict=True)
    ]


def test_comparing_only_the_fresh_photos_finds_what_a_full_comparison_finds_for_them() -> None:
    library = seeded_library()
    full = pairs.compare(library)
    fresh = {c.photo_id for c in random.Random(3).sample(library, 12)}  # noqa: S311
    fresh |= set(next(iter(full)))  # both photos of a pair are fresh
    expected = {key: v for key, v in full.items() if fresh & set(key)}

    assert pairs.compare(library, fresh) == expected
    assert any(a in fresh for a, _ in expected) and any(b in fresh for _, b in expected)
    assert len(expected) > 3 and len(expected) < len(full)
    assert any(a in fresh and b in fresh for a, b in expected)
    assert pairs.compare(library, set()) == {}


def test_a_search_with_one_new_photo_compares_each_photo_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    library = seeded_library(200)
    rows: list[int] = []
    for name in ("distances", "distances_from"):
        real = getattr(pairs, name)

        def spy(mine: Any, other: Any, real: Any = real) -> object:
            rows.append(len(other) if other.ndim == 2 else len(mine))
            return real(mine, other)

        monkeypatch.setattr(pairs, name, spy)

    pairs.compare(library, {library[len(library) // 2].photo_id})

    assert sum(rows) == len(library) - 1  # a full comparison makes n * (n - 1) / 2
    rows.clear()
    pairs.compare(library)
    assert sum(rows) == len(library) * (len(library) - 1) // 2


def marked(db: Session, photo: Photo) -> tuple[UUID | None, int | None]:
    db.expire_all()
    row = db.get_one(Photo, photo.id)
    return row.searched_side_id, row.searched_version


def test_the_search_holds_only_new_photos_against_the_library_and_keeps_known_pairs(
    db: Session,
    settings: Settings,
    fronts: list[Image.Image],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    one = add_photo(db, settings, save(fronts[1], tmp_path, "a.png"))
    two = add_photo(db, settings, save(crop_copy(fronts[1]), tmp_path, "b.png"))
    add_photo(db, settings, save(fronts[2], tmp_path, "c.png"))
    analyse(db, *db.scalars(select(Photo)).all())
    assert find_pairs(db) == 1
    (pair,) = all_pairs(db)
    pair.state = "not_duplicate"
    db.commit()
    seen: list[set[UUID]] = []
    real = pairs.compare

    def watch(found: list[Candidate], fresh: Collection[UUID] | None = None) -> object:
        if fresh is not None:
            seen.append(set(fresh))
        return real(found, fresh)

    monkeypatch.setattr(pairs, "compare", watch)

    assert find_pairs(db) == 0
    assert seen == [set()]

    new = add_photo(db, settings, save(turned(90)(fronts[1]), tmp_path, "d.png"))
    analyse(db, new)
    assert find_pairs(db) == 2
    assert seen[-1] == {new.id}
    old = pair_of(db, one, two)
    assert old is not None and old.state == "not_duplicate"
    assert pair_of(db, one, new) is not None and pair_of(db, two, new) is not None
    assert marked(db, new) == (front_of(db, new).id, 0)


def test_a_photo_restored_from_the_trash_is_held_against_the_library_again(
    db: Session,
    settings: Settings,
    fronts: list[Image.Image],
    tmp_path: Path,
    make_user: Callable[..., User],
) -> None:
    away = add_photo(db, settings, save(fronts[1], tmp_path, "a.png"))
    add_photo(db, settings, save(fronts[2], tmp_path, "b.png"))
    analyse(db, *db.scalars(select(Photo)).all())
    assert find_pairs(db) == 0
    assert marked(db, away)[0] is not None
    db.execute(update(Photo).where(Photo.id == away.id).values(deleted_at=T0))
    db.commit()
    new = add_photo(db, settings, save(turned(180)(fronts[1]), tmp_path, "c.png"))
    analyse(db, new)
    assert find_pairs(db) == 0

    assert trash.restore(db, make_user("editor"), [away.id], []) == (None, [])
    db.commit()

    assert marked(db, away) == (None, None)
    assert find_pairs(db) == 1
    assert pair_of(db, away, new) is not None


def test_showing_a_photo_again_clears_its_mark(
    db: Session, settings: Settings, fronts: list[Image.Image], tmp_path: Path
) -> None:
    photo = add_photo(db, settings, save(fronts[1], tmp_path, "a.png"))
    analyse(db, photo)
    find_pairs(db)
    assert marked(db, photo)[0] is not None
    db.execute(update(Photo).where(Photo.id == photo.id).values(visible=False))
    db.commit()

    sessions._show_clean(db, [front_of(db, photo).source_file_id])
    db.commit()

    assert marked(db, photo) == (None, None)


def test_a_front_that_is_restored_as_a_new_photo_is_compared_with_the_library(
    db: Session,
    settings: Settings,
    fronts: list[Image.Image],
    tmp_path: Path,
    make_user: Callable[..., User],
) -> None:
    photo = add_photo(db, settings, save(fronts[1], tmp_path, "a.png"))
    analyse(db, photo)
    assert find_pairs(db) == 0
    side = front_of(db, photo)
    db.execute(update(Photo).where(Photo.id == photo.id).values(deleted_at=T0))
    db.execute(
        update(PhotoSide)
        .where(PhotoSide.id == side.id)
        .values(kind="pending", photo_id=None, discarded_at=T0)
    )
    db.commit()
    twin = add_photo(db, settings, save(crop_copy(fronts[1]), tmp_path, "b.png"))
    analyse(db, twin)
    assert find_pairs(db) == 0

    assert trash.restore(db, make_user("editor"), [], [side.id]) == (None, [])
    db.commit()

    assert find_pairs(db) == 1
    (pair,) = all_pairs(db)
    assert twin.id in (pair.photo_a, pair.photo_b)


def swap_sides(db: Session, photo: Photo) -> None:
    sides = {s.kind: s for s in db.scalars(select(PhotoSide).where(PhotoSide.photo_id == photo.id))}
    front, back = sides["front"], sides["back"]
    back.photo_id = None  # one step at a time, as the swap of the check does
    db.flush()
    front.kind = "back"
    db.flush()
    back.kind, back.photo_id = "front", photo.id
    db.commit()


def test_a_photo_whose_front_was_swapped_away_and_back_is_compared_again(
    db: Session, settings: Settings, fronts: list[Image.Image], tmp_path: Path
) -> None:
    photo = add_photo(db, settings, save(fronts[1], tmp_path, "a.png"), back=True)
    analyse(db, photo)
    assert find_pairs(db) == 0
    swap_sides(db, photo)  # the back has no analysis
    twin = add_photo(db, settings, save(crop_copy(fronts[1]), tmp_path, "b.png"))
    analyse(db, twin)
    assert find_pairs(db) == 0
    assert marked(db, photo) == (None, None)

    swap_sides(db, photo)

    assert find_pairs(db) == 1
    assert pair_of(db, photo, twin) is not None


def test_a_photo_that_is_trashed_during_the_search_is_not_marked(
    db: Session,
    settings: Settings,
    fronts: list[Image.Image],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kept = add_photo(db, settings, save(fronts[1], tmp_path, "a.png"))
    going = add_photo(db, settings, save(fronts[2], tmp_path, "b.png"))
    analyse(db, kept, going)
    real = pairs.compare

    def trash_meanwhile(found: list[Candidate], fresh: Collection[UUID] | None = None) -> object:
        with Session(db.get_bind()) as other:
            other.execute(update(Photo).where(Photo.id == going.id).values(deleted_at=T0))
            other.commit()
        return real(found, fresh)

    monkeypatch.setattr(pairs, "compare", trash_meanwhile)

    find_pairs(db)

    assert marked(db, going) == (None, None)
    assert marked(db, kept)[0] is not None


def test_a_second_search_waits_while_one_runs(
    db: Session, settings: Settings, fronts: list[Image.Image], tmp_path: Path
) -> None:
    one = add_photo(db, settings, save(fronts[1], tmp_path, "a.png"))
    two = add_photo(db, settings, save(crop_copy(fronts[1]), tmp_path, "b.png"))
    analyse(db, one, two)
    engine = db.get_bind()
    assert isinstance(engine, Engine)
    assert acquire_lock(engine, pairs.SEARCH_LOCK, "other", timedelta(minutes=1), datetime.now(UTC))

    with pytest.raises(RetryLater):
        pairs.search_job({})

    assert all_pairs(db) == [] and marked(db, one) == (None, None)
    release_lock(engine, pairs.SEARCH_LOCK, "other")
    pairs.search_job({})
    assert len(all_pairs(db)) == 1
    pairs.search_job({})  # the lock of the last one is gone
    assert marked(db, one)[0] is not None


def test_the_search_lock_is_released_when_the_search_fails(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(_: Session) -> int:
        raise RuntimeError("boom")

    monkeypatch.setattr(pairs, "find_pairs", fail)

    with pytest.raises(RuntimeError):
        pairs.search_job({})

    assert db.get(WorkerLock, pairs.SEARCH_LOCK) is None
