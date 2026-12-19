import datetime as dt
import io
import json
import tracemalloc
import uuid
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from tests.exporthelpers import MAX, make_image, read_tags, seed_photo
from umseitig.config import Settings
from umseitig.export import archive
from umseitig.export import settings as export_settings
from umseitig.export.archive import Entry, stream_zip
from umseitig.export.build import BuiltFile, ExportPlan, build_planned
from umseitig.export.errors import ExportError
from umseitig.models import Album, AlbumPhoto, Photo, PhotoSide, SourceFile, User
from umseitig.storage.originals import store_original

URL = "/api/v1/exports/zip"
SAME = {"Sec-Fetch-Site": "same-origin"}
STAMP = dt.datetime(2026, 5, 1, 12, tzinfo=dt.UTC)


def payload(*ids: uuid.UUID | str, **extra: Any) -> dict[str, str]:
    body = {"photo_ids": [str(i) for i in ids], **{k: str(v) for k, v in extra.items()}}
    return {"payload": json.dumps(body)}


@pytest.fixture
def api(client: TestClient, login_as: Callable[[str], TestClient]) -> TestClient:
    return login_as("editor")


def tmp_files(settings: Settings) -> list[Path]:
    folder = settings.data_dir / "tmp"
    return list(folder.iterdir()) if folder.exists() else []


def album(db: Session, name: str, *photos: Photo, origin: bool = False) -> Album:
    found = Album(name=name)
    db.add(found)
    db.flush()
    for position, photo in enumerate(photos):
        db.add(AlbumPhoto(album_id=found.id, photo_id=photo.id, position=position))
        if origin:
            photo.origin_album_id = found.id
    db.commit()
    return found


def other_side(
    db: Session, settings: Settings, image: Path, kind: str, photo: Photo | None
) -> tuple[PhotoSide, Path]:
    stored = store_original(settings.data_dir, image, max_bytes=MAX)
    source = SourceFile(
        channel="upload",
        original_name=image.name,
        state="imported",
        stored_relpath=stored.relpath,
        media_type=stored.media_type,
        sha256=stored.sha256,
        size_bytes=stored.size,
    )
    db.add(source)
    db.flush()
    side = PhotoSide(
        source_file_id=source.id,
        page_index=0,
        kind=kind,
        photo_id=photo.id if photo else None,
        width=1,
        height=1,
    )
    db.add(side)
    db.commit()
    return side, settings.data_dir / stored.relpath


@pytest.fixture
def builds(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> list[Path]:
    """The originals that were read, and a check that no earlier file is left over."""
    stored: list[Path] = []

    def spy(settings_: Settings, plan: ExportPlan) -> BuiltFile:
        assert tmp_files(settings) == []
        stored.append(plan.stored)
        return build_planned(settings_, plan)

    monkeypatch.setattr(archive, "build_planned", spy)
    return stored


def opened(response: Any) -> zipfile.ZipFile:
    assert response.status_code == 200, response.text
    return zipfile.ZipFile(io.BytesIO(response.content))


def test_zip_has_a_folder_per_album_and_no_backs(
    api: TestClient, db: Session, settings: Settings, tmp_path: Path, builds: list[Path]
) -> None:
    def image(n: int) -> Path:
        return make_image(tmp_path / f"{n}.jpg", (200 + n, 100))

    early, late = (
        dt.datetime(2026, 1, 1, tzinfo=dt.UTC),
        dt.datetime(2026, 1, 2, tzinfo=dt.UTC),
    )
    day: dict[str, Any] = {"date_value": dt.datetime(1974, 6, 14, 12), "date_precision": "day"}
    first = seed_photo(db, settings, image(1), scanned_at=early, own_description="Über", **day)
    second = seed_photo(db, settings, image(2), scanned_at=late, **day)
    third = seed_photo(db, settings, image(3))
    fourth = seed_photo(
        db, settings, image(4), date_value=dt.datetime(1980, 1, 1), date_precision="day"
    )
    rome = album(db, "Rom", second, first, origin=True)
    album(db, "Zürich", third)
    back, back_path = other_side(db, settings, image(5), "back", first)
    envelope, envelope_path = other_side(db, settings, image(6), "envelope", None)
    rome.envelope_side_id = envelope.id
    db.commit()
    assert back.kind == "back"

    response = api.post(URL, data=payload(first.id, second.id, third.id, fourth.id), headers=SAME)

    archive_ = opened(response)
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["content-disposition"] == (
        f'attachment; filename="umseitig-{dt.datetime.now(dt.UTC).date().isoformat()}.zip"'
    )
    assert response.headers["cache-control"] == "private, no-store"
    assert archive_.namelist() == [
        "Ohne Album/1980-01-01_001.jpg",
        "Rom/1974-06-14_001.jpg",
        "Rom/1974-06-14_002.jpg",
        "Zürich/undated_001.jpg",
    ]
    assert archive_.testzip() is None
    assert back_path not in builds
    assert envelope_path not in builds
    assert len(builds) == 4
    assert tmp_files(settings) == []
    stored = archive_.getinfo("Rom/1974-06-14_001.jpg")
    assert stored.compress_type == zipfile.ZIP_STORED
    assert stored.date_time[0] == dt.datetime.now(dt.UTC).year  # the export time
    assert archive_.getinfo("Zürich/undated_001.jpg").flag_bits & 0x800  # UTF-8 names
    out = tmp_path / "out.jpg"
    out.write_bytes(archive_.read("Rom/1974-06-14_001.jpg"))
    tags = read_tags(out)
    assert tags["ExifIFD:DateTimeOriginal"] == "1974:06:14 12:00:00"
    assert tags["IFD0:ImageDescription"] == "Über"
    undated = tmp_path / "undated.jpg"
    undated.write_bytes(archive_.read("Zürich/undated_001.jpg"))
    assert "ExifIFD:DateTimeOriginal" not in read_tags(undated)


def test_given_album_files_every_photo_under_it(
    api: TestClient, db: Session, settings: Settings, tmp_path: Path
) -> None:
    one = seed_photo(db, settings, make_image(tmp_path / "1.jpg"))
    two = seed_photo(db, settings, make_image(tmp_path / "2.jpg", (210, 100)))
    album(db, "Eigener", one, origin=True)
    target = album(db, "Ziel")
    names = opened(api.post(URL, data=payload(one.id, two.id, album_id=target.id), headers=SAME))
    assert names.namelist() == ["Ziel/undated_001.jpg", "Ziel/undated_002.jpg"]


def test_content_language_names_the_unfiled_folder(
    api: TestClient, db: Session, settings: Settings, tmp_path: Path
) -> None:
    photo = seed_photo(db, settings, make_image(tmp_path / "1.jpg"))
    export_settings.set_content_language(db, "en", None)
    db.commit()
    assert opened(api.post(URL, data=payload(photo.id), headers=SAME)).namelist() == [
        "No album/undated_001.jpg"
    ]


def stored_path(db: Session, settings: Settings, photo: Photo) -> Path:
    side = db.scalars(select(PhotoSide).where(PhotoSide.photo_id == photo.id)).one()
    source = db.get(SourceFile, side.source_file_id)
    assert source is not None
    return settings.data_dir / str(source.stored_relpath)


def test_failed_photos_are_listed_in_errors_txt(
    api: TestClient,
    db: Session,
    settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    good = seed_photo(db, settings, make_image(tmp_path / "1.jpg"))
    broken = seed_photo(db, settings, make_image(tmp_path / "2.jpg", (210, 100)))
    lost = seed_photo(db, settings, make_image(tmp_path / "3.jpg", (220, 100)))
    broken_path = stored_path(db, settings, broken)
    side = db.scalars(select(PhotoSide).where(PhotoSide.photo_id == lost.id)).one()
    source = db.get(SourceFile, side.source_file_id)
    assert source is not None
    source.stored_relpath = None
    db.commit()

    def build(settings_: Settings, plan: ExportPlan) -> BuiltFile:
        if plan.stored == broken_path:
            raise ExportError("render_failed", "secret text that must not be listed")
        return build_planned(settings_, plan)

    monkeypatch.setattr(archive, "build_planned", build)

    result = opened(api.post(URL, data=payload(good.id, broken.id, lost.id), headers=SAME))

    assert len(result.namelist()) == 2
    assert result.namelist()[0].endswith("undated_001.jpg")
    assert result.read("errors.txt").decode().splitlines() == [
        f"{lost.id} source_missing",
        f"{broken.id} render_failed",
    ]
    assert "secret" not in result.read("errors.txt").decode()
    assert tmp_files(settings) == []


def test_no_errors_txt_when_everything_works(
    api: TestClient, db: Session, settings: Settings, tmp_path: Path
) -> None:
    photo = seed_photo(db, settings, make_image(tmp_path / "1.jpg"))
    assert (
        "errors.txt" not in opened(api.post(URL, data=payload(photo.id), headers=SAME)).namelist()
    )


def test_database_connection_is_not_held_while_building(
    api: TestClient,
    db: Session,
    settings: Settings,
    engine: Engine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    photo_id = seed_photo(db, settings, make_image(tmp_path / "1.jpg")).id
    db.close()
    held: list[int] = []

    def build(settings_: Settings, plan: ExportPlan) -> BuiltFile:
        held.append(api.app.state.engine.pool.checkedout())  # type: ignore[attr-defined]
        return build_planned(settings_, plan)

    monkeypatch.setattr(archive, "build_planned", build)
    opened(api.post(URL, data=payload(photo_id), headers=SAME))
    assert held == [0]


@pytest.mark.parametrize(
    "form",
    [
        {},
        {"payload": "not json"},
        {"payload": json.dumps({"photo_ids": []})},
        {"payload": json.dumps({"photo_ids": [str(uuid.uuid4())] * 3, "extra": 1})},
        {"payload": json.dumps({"photo_ids": ["nope"]})},
        {"payload": json.dumps({"photo_ids": [str(uuid.UUID(int=i)) for i in range(1001)]})},
    ],
)
def test_invalid_payload(api: TestClient, form: dict[str, str]) -> None:
    assert api.post(URL, data=form, headers=SAME).status_code == 422


def test_unknown_hidden_and_trashed_photos_are_listed(
    api: TestClient, db: Session, settings: Settings, tmp_path: Path
) -> None:
    good = seed_photo(db, settings, make_image(tmp_path / "1.jpg"))
    hidden = seed_photo(db, settings, make_image(tmp_path / "2.jpg", (210, 100)))
    hidden.visible = False
    trashed = seed_photo(db, settings, make_image(tmp_path / "3.jpg", (220, 100)))
    trashed.deleted_at = STAMP
    db.commit()
    unknown = uuid.uuid4()
    response = api.post(URL, data=payload(good.id, hidden.id, trashed.id, unknown), headers=SAME)
    assert response.status_code == 422
    assert response.json() == {
        "detail": "photo_not_found",
        "photo_ids": sorted(map(str, [hidden.id, trashed.id, unknown])),
    }
    assert tmp_files(settings) == []


def test_folders_are_grouped_by_case_and_never_clash_with_errors_txt(
    api: TestClient, db: Session, settings: Settings, tmp_path: Path
) -> None:
    ones = [
        seed_photo(db, settings, make_image(tmp_path / f"{n}.jpg", (200 + n, 100)))
        for n in range(3)
    ]
    album(db, "Rom", ones[0])
    album(db, "rom", ones[1])
    album(db, "Errors.TXT", ones[2])
    names = opened(api.post(URL, data=payload(*(p.id for p in ones)), headers=SAME)).namelist()
    assert sorted(names) == sorted(
        ["Errors.TXT_/undated_001.jpg", "Rom/undated_001.jpg", "Rom/undated_002.jpg"]
    )


def test_body_limit(api: TestClient) -> None:
    big = api.post(URL, data={"payload": "x" * (1 << 20)}, headers=SAME)
    assert big.status_code == 413
    assert big.json() == {"detail": "too_large"}
    assert api.post(URL, data={"payload": "x" * 1000}, headers=SAME).status_code == 422


def test_unknown_album(api: TestClient, db: Session, settings: Settings, tmp_path: Path) -> None:
    photo = seed_photo(db, settings, make_image(tmp_path / "1.jpg"))
    missing = uuid.uuid4()
    response = api.post(URL, data=payload(photo.id, album_id=str(missing)), headers=SAME)
    assert response.status_code == 422
    assert response.json() == {"detail": "album_not_found", "album_ids": [str(missing)]}


def test_one_zip_at_a_time(
    api: TestClient, db: Session, settings: Settings, tmp_path: Path
) -> None:
    photo = seed_photo(db, settings, make_image(tmp_path / "1.jpg"))
    assert archive.ZIPS.acquire(blocking=False)
    try:
        response = api.post(URL, data=payload(photo.id), headers=SAME)
    finally:
        archive.ZIPS.release()
    assert response.status_code == 503
    assert response.json() == {"detail": "export_busy"}
    assert response.headers["retry-after"] == "5"
    assert opened(api.post(URL, data=payload(photo.id), headers=SAME))  # free again


def test_slot_is_released_when_the_stream_is_closed_unread() -> None:
    assert archive.ZIPS.acquire(blocking=False)
    stream = archive._release_after(iter([b"x"]))
    next(stream)
    stream.close()
    assert archive.ZIPS.acquire(blocking=False)
    archive.ZIPS.release()


# --- who may ask, and from where ----------------------------------------------------------


@pytest.mark.parametrize(
    ("headers", "status"),
    [
        ({"Sec-Fetch-Site": "same-origin"}, 422),
        ({"Origin": "https://testserver"}, 422),
        ({"Sec-Fetch-Site": "cross-site"}, 403),
        ({"Sec-Fetch-Site": "same-site"}, 403),
        ({"Sec-Fetch-Site": "none"}, 403),
        ({"Origin": "https://evil.example"}, 403),
        ({"Origin": "null"}, 403),
        ({"Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example"}, 403),
        ({}, 403),
        ({"X-Umseitig": "1"}, 403),  # this path asks for more than the header
    ],
)
def test_csrf(api: TestClient, headers: dict[str, str], status: int) -> None:
    del api.headers["X-Umseitig"]
    response = api.post(URL, data=payload(uuid.uuid4()), headers=headers)  # 422: not found
    assert response.status_code == status
    if status == 403:
        assert response.json() == {"detail": "csrf"}


def test_other_form_posts_still_need_the_header(api: TestClient) -> None:
    del api.headers["X-Umseitig"]
    response = api.post("/api/v1/albums", data={"name": "x"}, headers=SAME)
    assert response.status_code == 403


@pytest.mark.parametrize(
    ("actor", "status"),
    [("anonymous", 401), ("viewer", 403), ("editor", 422), ("admin", 422)],
)
def test_roles(
    client: TestClient,
    login_as: Callable[[str], TestClient],
    make_user: Callable[..., User],
    actor: str,
    status: int,
) -> None:
    if actor != "anonymous":
        login_as(actor)
    response = client.post(URL, data=payload(uuid.uuid4()), headers=SAME)
    assert response.status_code == status


# --- memory -------------------------------------------------------------------------------


def plan(settings: Settings) -> ExportPlan:
    return ExportPlan(
        stored=settings.data_dir / "x",
        media_type="image/jpeg",
        page_index=0,
        rotation=0,
        crop=None,
        date=None,
        description="",
        names=[],
        place=None,
        city=None,
    )


def fake_photos(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, size: int
) -> Callable[[int], list[Entry]]:
    def build(_: Settings, __: ExportPlan) -> BuiltFile:
        folder = settings.data_dir / "tmp"
        folder.mkdir(exist_ok=True)
        path = folder / f"fake-{uuid.uuid4()}.jpg"
        path.write_bytes(bytes(size))
        return BuiltFile(path, "", "", size)

    monkeypatch.setattr(archive, "build_planned", build)
    return lambda count: [
        Entry(uuid.UUID(int=i), f"Album {i % 3}/{i:04d}.jpg", plan(settings)) for i in range(count)
    ]


def consume(stream: Iterator[bytes], target: Path) -> int:
    """Reads the stream like a download, keeping nothing: returns the peak traced memory."""
    tracemalloc.start()
    try:
        with target.open("wb") as out:
            for chunk in stream:
                out.write(chunk)
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def test_900_photos_stream_with_bounded_memory(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    entries = fake_photos(settings, monkeypatch, 100_000)
    small = consume(stream_zip(settings, entries(100), [], STAMP), tmp_path / "100.zip")
    large = consume(stream_zip(settings, entries(900), [], STAMP), tmp_path / "900.zip")

    assert (tmp_path / "900.zip").stat().st_size > 900 * 100_000  # 90 MB went through
    assert large < 50 * 1024 * 1024
    assert large < small + 4 * 1024 * 1024  # nine times the photos, not nine times the memory
    with zipfile.ZipFile(tmp_path / "900.zip") as result:
        assert len(result.namelist()) == 900
        assert result.testzip() is None
    assert tmp_files(settings) == []


def test_closing_the_stream_deletes_the_temp_file(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    entries = fake_photos(settings, monkeypatch, 500_000)(3)
    stream = stream_zip(settings, entries, [], STAMP)
    next(stream)
    assert len(tmp_files(settings)) == 1
    stream.close()
    assert tmp_files(settings) == []
