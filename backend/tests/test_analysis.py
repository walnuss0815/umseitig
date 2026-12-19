import io
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageFilter
from sqlalchemy import Engine, select, update
from sqlalchemy.orm import Session

from tests.photos.generate import generate
from tests.test_import_models import make_side, make_source
from tests.test_queue import run_until
from tests.test_trash import trashed
from umseitig.analysis import front, pairs
from umseitig.analysis.front import fingerprint
from umseitig.analysis.hash import THRESHOLD, distance
from umseitig.analysis.pairs import Candidate, delete_pairs, find_pairs, suggested_keep
from umseitig.analysis.schedule import schedule_search
from umseitig.config import Settings
from umseitig.imports.sessions import delete_photos
from umseitig.jobs.queue import Priority, claim, enqueue
from umseitig.library import trash
from umseitig.models import DuplicatePair, Job, Photo, PhotoSide, SourceFile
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
    return image.point(lambda v: min(255, v * 4 + 40))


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


def test_blurred_and_overexposed_rank_below_the_original(fronts: list[Image.Image]) -> None:
    for original in fronts[1:3]:
        blurred = original.filter(ImageFilter.GaussianBlur(4))
        bright = overexposed(original)
        good = fingerprint(original)["total"]
        assert fingerprint(blurred)["total"] < good
        assert fingerprint(bright)["total"] < good
        assert fingerprint(blurred)["sharpness"] < fingerprint(original)["sharpness"]
        assert fingerprint(bright)["exposure"] < fingerprint(original)["exposure"]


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
    db.add(make_side(source, 0, kind="front", photo_id=photo.id))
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
    db.add(DuplicatePair(photo_a=low, photo_b=high, kind="similar", distance=7, state="merged"))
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


def test_analysis_runs_after_previews_and_before_export(db: Session, engine: Engine) -> None:
    assert Priority.PREVIEW < Priority.ANALYSIS < Priority.EXPORT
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
    assert [j.type for j in order if j] == ["import", "preview", "analysis", "export"]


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


def test_restoring_a_photo_queues_a_search(db: Session, settings: Settings) -> None:
    photo = trashed(db, settings.data_dir, OLD)
    assert db.scalars(select(Job)).all() == []

    assert trash.restore(db, [photo.id], []) is None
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


def test_blurred_and_overexposed_scans_are_listed_for_rescan(
    db: Session,
    settings: Settings,
    fronts: list[Image.Image],
    tmp_path: Path,
    login_as: Callable[[str], TestClient],
) -> None:
    api = login_as("editor")
    good = add_photo(db, settings, save(fronts[1], tmp_path, "good.png"), minutes=0)
    blurred = add_photo(
        db,
        settings,
        save(fronts[1].filter(ImageFilter.GaussianBlur(4)), tmp_path, "b.png"),
        minutes=1,
    )
    bright = add_photo(db, settings, save(overexposed(fronts[1]), tmp_path, "o.png"), minutes=2)
    analyse(db, good, blurred, bright)

    totals = {p.id: front_of(db, p).quality_total for p in (good, blurred, bright)}
    assert totals[blurred.id] < totals[good.id] and totals[bright.id] < totals[good.id]  # type: ignore[operator]
    assert listed(api, rescan=True) == [str(blurred.id), str(bright.id)]
