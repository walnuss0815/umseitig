import datetime as dt
import hashlib
import json
import uuid
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event, select
from sqlalchemy.orm import Session

from tests.exporthelpers import make_image, read_tags, seed_photo
from tests.immichfake import KEY, FakeImmich
from umseitig.config import Settings
from umseitig.export import job, secrets
from umseitig.export import settings as export_settings
from umseitig.export.targets import REGISTRY, open_target
from umseitig.export.targets.immich import ImmichTarget
from umseitig.jobs.queue import RetryLater
from umseitig.models import Album, ExportItem, ExportRun, ExportTarget, Photo

DAY = dt.datetime(1974, 6, 14, 12)
URL = "https://immich.lan"


@pytest.fixture
def immich(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> FakeImmich:
    fake = FakeImmich(getattr(request, "param", 4))

    def factory(settings: Settings, target: ExportTarget) -> ImmichTarget:
        return ImmichTarget(settings, target, transport=httpx2.MockTransport(fake.handle))

    monkeypatch.setitem(REGISTRY, "immich", factory)
    return fake


@pytest.fixture
def target(db: Session, settings: Settings) -> ExportTarget:
    row = ExportTarget(
        name="Immich",
        type="immich",
        settings={"url": URL},
        secret=secrets.encrypt(settings, KEY),
    )
    db.add(row)
    db.commit()
    return row


@pytest.fixture
def editor(client: TestClient, login_as: Callable[[str], TestClient]) -> TestClient:
    return login_as("editor")


@pytest.fixture
def admin_client(client: TestClient, login_as: Callable[[str], TestClient]) -> TestClient:
    return login_as("admin")


class Maker:
    def __init__(self, db: Session, settings: Settings, tmp_path: Path) -> None:
        self.db, self.settings, self.tmp_path, self.count = db, settings, tmp_path, 0

    def photo(self, **fields: Any) -> Photo:
        self.count += 1
        image = make_image(self.tmp_path / f"p{self.count}.jpg", (40 + self.count, 30))
        fields.setdefault("date_value", DAY + timedelta(days=self.count))
        fields.setdefault("date_precision", "day" if fields["date_value"] else None)
        return seed_photo(self.db, self.settings, image, **fields)


@pytest.fixture
def make(db: Session, settings: Settings, tmp_path: Path) -> Maker:
    return Maker(db, settings, tmp_path)


def start(client: TestClient, target: ExportTarget, photos: list[Photo], **body: Any) -> str:
    response = client.post(
        "/api/v1/exports",
        json={"target_id": str(target.id), "photo_ids": [str(p.id) for p in photos], **body},
    )
    assert response.status_code == 200, response.text
    return str(response.json()["id"])


def album(db: Session, name: str = "Urlaub") -> str:
    row = db.scalar(select(Album).where(Album.name == name))
    if row is None:
        row = Album(name=name)
        db.add(row)
        db.commit()
    return str(row.id)


def run_all(engine: Engine, settings: Settings, run_id: str) -> None:
    while job.run_batch(engine, settings, uuid.UUID(run_id)):
        pass


def batch(engine: Engine, settings: Settings, run_id: str) -> RetryLater:
    with pytest.raises(RetryLater) as later:
        job.run_batch(engine, settings, uuid.UUID(run_id))
    return later.value


def items(db: Session, run_id: str) -> list[ExportItem]:
    db.expire_all()
    return list(
        db.scalars(
            select(ExportItem)
            .where(ExportItem.run_id == uuid.UUID(run_id))
            .order_by(ExportItem.file_name)
        )
    )


def run_row(db: Session, run_id: str) -> ExportRun:
    db.expire_all()
    row = db.get(ExportRun, uuid.UUID(run_id))
    assert row is not None
    return row


def start_in_album(
    client: TestClient, db: Session, target: ExportTarget, photos: list[Photo], **body: Any
) -> str:
    return start(client, target, photos, album_id=album(db), **body)


# --- the state machine ---------------------------------------------------------------------


@pytest.mark.parametrize("immich", [3, 4], indirect=True)
def test_full_run_sends_every_photo_into_its_album(
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    photos = [make.photo(), make.photo(), make.photo(date_value=None, date_precision=None)]
    run_id = start_in_album(editor, db, target, photos)
    run_all(engine, settings, run_id)

    rows = items(db, run_id)
    assert {r.state for r in rows} == {"done"}
    assert {r.attempts for r in rows} == {0}  # only failed tries count
    assert {r.remote_id for r in rows} == {a["id"] for a in immich.assets.values()}
    assert {r.file_sha1 for r in rows} == set(immich.assets)
    for row in rows:
        assert (
            row.file_sha1
            == hashlib.sha1(  # noqa: S324
                next(a["bytes"] for a in immich.assets.values() if a["id"] == row.remote_id)
            ).hexdigest()
        )
    [found] = immich.albums.values()
    assert found["name"] == "Urlaub"
    assert sorted(found["assets"]) == sorted(r.remote_id or "" for r in rows)
    assert immich.count("POST", "/api/assets") == 3
    assert immich.count("POST", "/api/assets/bulk-upload-check") == 3  # asked before each upload
    assert immich.count("POST", "/api/albums") == 1
    assert run_row(db, run_id).state == "done"
    assert all(r.headers["x-api-key"] == KEY for r in immich.requests)
    # the file names reach Immich with a .jpg ending
    assert {a["file_name"] for a in immich.assets.values()} == {r.file_name for r in rows}


def test_one_http_client_serves_the_whole_batch(
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    made: list[httpx2.Client] = []

    class Counted(httpx2.Client):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            made.append(self)

    monkeypatch.setattr(httpx2, "Client", Counted)
    photos = [make.photo() for _ in range(3)]
    run_all(engine, settings, start_in_album(editor, db, target, photos))
    assert made
    assert all(c.is_closed for c in made)
    assert len(made) <= 1 + 4  # the batch's main client plus one per lane; never one per request


def test_an_album_is_created_once_by_four_lanes(
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    target.settings = {**target.settings, "parallel_exports": 4}
    db.commit()
    photos = [make.photo() for _ in range(6)]
    run_id = start_in_album(editor, db, target, photos)
    run_all(engine, settings, run_id)
    assert {r.state for r in items(db, run_id)} == {"done"}
    assert immich.count("POST", "/api/albums") == 1


def test_second_run_with_send_anyway_finds_every_photo_there(
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    photos = [make.photo(), make.photo(), make.photo()]
    first = start_in_album(editor, db, target, photos)
    run_all(engine, settings, first)
    second = start_in_album(editor, db, target, photos, send_anyway=True)
    run_all(engine, settings, second)

    assert {r.state for r in items(db, second)} == {"already_there"}
    assert {r.remote_id for r in items(db, second)} == {r.remote_id for r in items(db, first)}
    assert len(immich.assets) == 3
    [found] = immich.albums.values()
    assert sorted(found["assets"]) == sorted(r.remote_id or "" for r in items(db, first))
    assert immich.count("POST", "/api/assets") == 3  # the second run found them and sent nothing
    assert run_row(db, second).state == "done"


def test_a_photo_sent_before_is_skipped(
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    photo = make.photo()
    run_all(engine, settings, start(editor, target, [photo]))
    again = start(editor, target, [photo])
    assert [r.state for r in items(db, again)] == ["skipped"]
    assert immich.count("POST", "/api/assets") == 1


# --- resume --------------------------------------------------------------------------------


def test_crash_after_upload_repeats_only_the_album_step(
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    run_id = start_in_album(editor, db, target, [make.photo()])
    # the album call finds the server gone: the upload before it has to stay recorded
    immich.before = lambda r: (
        (_ for _ in ()).throw(httpx2.ConnectError("gone", request=r)) if r.method == "PUT" else None
    )
    assert batch(engine, settings, run_id).delay == job.UNREACHABLE_DELAY
    [row] = items(db, run_id)
    assert (row.state, row.attempts) == ("sent", 0)
    assert row.remote_id == immich.assets[row.file_sha1 or ""]["id"]
    assert run_row(db, run_id).error == "immich_unreachable"

    immich.before = None
    run_all(engine, settings, run_id)
    [row] = items(db, run_id)
    assert (row.state, run_row(db, run_id).error) == ("done", None)
    assert immich.count("POST", "/api/assets") == 1  # not sent a second time
    assert len(immich.assets) == 1
    assert list(immich.albums.values())[0]["assets"] == [row.remote_id]


def test_crash_mid_upload_makes_no_second_copy(
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    run_id = start_in_album(editor, db, target, [make.photo()])
    immich.lose_next_upload_response = True  # stored, but the answer never arrives
    batch(engine, settings, run_id)
    [row] = items(db, run_id)
    assert (row.state, row.attempts, row.remote_id) == ("waiting", 0, None)
    assert len(immich.assets) == 1
    assert row.file_sha1 in immich.assets  # saved before the upload

    assert immich.count("POST", "/api/assets/bulk-upload-check") == 1
    run_all(engine, settings, run_id)
    [row] = items(db, run_id)
    assert (row.state, row.remote_id) == ("already_there", next(iter(immich.assets.values()))["id"])
    assert len(immich.assets) == 1
    # the second try asked first and did not send the file again
    assert immich.count("POST", "/api/assets/bulk-upload-check") == 2
    assert immich.count("POST", "/api/assets") == 1
    assert list(immich.albums.values())[0]["assets"] == [row.remote_id]
    assert run_row(db, run_id).state == "done"


def test_worker_death_after_upload_is_resumed_from_the_saved_state(
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    run_id = start_in_album(editor, db, target, [make.photo()])
    run_all(engine, settings, run_id)
    before = len(immich.calls)
    run = run_row(db, run_id)
    run.state = "running"
    [row] = db.scalars(select(ExportItem).where(ExportItem.run_id == run.id))
    row.state = "sent"  # what the database held when the worker was killed
    del immich.albums[next(iter(immich.albums))]["assets"][:]
    db.commit()
    run_all(engine, settings, run_id)
    assert [c for c in immich.calls[before:] if c[1].startswith("/api/assets")] == []
    [row] = items(db, run_id)
    assert row.state == "done"
    assert list(immich.albums.values())[0]["assets"] == [row.remote_id]


# --- albums --------------------------------------------------------------------------------


def test_an_owned_album_with_the_name_is_reused(
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    immich.add_album("Urlaub", owned=False)  # somebody else's album of that name
    own = immich.add_album("Urlaub")
    run_id = start_in_album(editor, db, target, [make.photo(), make.photo()])
    run_all(engine, settings, run_id)
    assert immich.count("POST", "/api/albums") == 0
    assert len(immich.albums[own]["assets"]) == 2
    asked = next(r for r in immich.requests if r.url.path == "/api/albums" and r.method == "GET")
    assert dict(asked.url.params) == {"name": "Urlaub", "isOwned": "true"}


DESCRIBED = {
    "de": "Umschlag\nZeitraum: Sommer 1974 (ungefähr)\nOrt: Breslau\nEcke geknickt",
    "en": "Umschlag\nPeriod: Summer 1974 (approximate)\nPlace: Breslau\nEcke geknickt",
}


def described_album(db: Session, name: str = "Urlaub") -> str:
    album_id = album(db, name)
    row = db.get_one(Album, uuid.UUID(album_id))
    row.description, row.period_text = "Umschlag", "Sommer 1974"
    row.place_name, row.notes = "Breslau", "Ecke geknickt"
    db.commit()
    return album_id


def created(immich: FakeImmich) -> list[Any]:
    return [
        json.loads(r.content)
        for r in immich.requests
        if (r.method, r.url.path) == ("POST", "/api/albums")
    ]


@pytest.mark.parametrize("language", ["de", "en"])
def test_a_new_album_gets_the_album_description(
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
    language: export_settings.Language,
) -> None:
    export_settings.set_content_language(db, language, None)
    db.commit()
    run_all(engine, settings, start(editor, target, [make.photo()], album_id=described_album(db)))
    assert created(immich) == [{"albumName": "Urlaub", "description": DESCRIBED[language]}]
    [made] = immich.albums.values()
    assert made["description"] == DESCRIBED[language]


def test_an_album_without_own_fields_is_created_without_a_description(
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    run_all(engine, settings, start_in_album(editor, db, target, [make.photo()]))
    assert created(immich) == [{"albumName": "Urlaub"}]


def test_an_existing_album_gets_the_new_description_once(
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    own = immich.add_album("Urlaub", description="alt")
    album_id = described_album(db)
    photo = make.photo()
    run_all(engine, settings, start(editor, target, [photo], album_id=album_id))
    run_all(engine, settings, start(editor, target, [photo], album_id=album_id, send_anyway=True))
    assert immich.count("PATCH", f"/api/albums/{own}") == 1
    assert immich.albums[own]["description"] == DESCRIBED["de"]
    assert created(immich) == []


def test_an_unchanged_description_is_not_sent_again(
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    own = immich.add_album("Urlaub", description=DESCRIBED["de"])
    run_all(engine, settings, start(editor, target, [make.photo()], album_id=described_album(db)))
    assert immich.count("PATCH", f"/api/albums/{own}") == 0


def test_empty_album_fields_leave_the_immich_description_alone(
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    own = immich.add_album("Urlaub", description="von Hand in Immich")
    run_all(engine, settings, start_in_album(editor, db, target, [make.photo()]))
    assert immich.count("PATCH", f"/api/albums/{own}") == 0
    assert immich.albums[own]["description"] == "von Hand in Immich"


def test_two_albums_of_one_name_leave_the_description_alone(
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    album_id = described_album(db)
    db.add(Album(name="Urlaub", notes="andere Notizen"))
    db.commit()
    run_all(engine, settings, start(editor, target, [make.photo()], album_id=album_id))
    assert created(immich) == [{"albumName": "Urlaub"}]


def test_a_key_without_album_update_fails_only_when_the_text_changes(
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    own = immich.add_album("Urlaub", description="alt")
    immich.before = lambda r: (
        immich.json(403, {"message": "Missing required permission: album.update"})
        if r.method == "PATCH"
        else None
    )
    run_id = start(editor, target, [make.photo()], album_id=described_album(db))
    run_all(engine, settings, run_id)
    [row] = items(db, run_id)
    assert (row.state, row.error) == ("failed", "immich_forbidden")
    assert immich.assets == {}  # nothing uploaded for an album that could not be prepared
    assert immich.albums[own]["description"] == "alt"
    immich.albums[own]["description"] = DESCRIBED["de"]  # unchanged text: no PATCH, works
    retry = start(editor, target, [make.photo()], album_id=described_album(db))
    run_all(engine, settings, retry)
    assert [r.state for r in items(db, retry)] == ["done"]
    assert [r.method for r in immich.requests].count("PATCH") == 1  # only the refused attempt


def test_a_network_error_on_the_album_update_waits_and_retries(
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    own = immich.add_album("Urlaub", description="alt")

    def drop_patch(request: httpx2.Request) -> httpx2.Response | None:
        if request.method == "PATCH":
            raise httpx2.ConnectError("refused", request=request)
        return None

    immich.before = drop_patch
    run_id = start(editor, target, [make.photo()], album_id=described_album(db))
    assert batch(engine, settings, run_id).delay == job.UNREACHABLE_DELAY
    assert [(r.state, r.attempts) for r in items(db, run_id)] == [("waiting", 0)]
    assert run_row(db, run_id).error == "immich_unreachable"
    assert immich.assets == {}
    immich.before = None
    run_all(engine, settings, run_id)
    assert [r.state for r in items(db, run_id)] == ["done"]
    assert len(immich.assets) == 1
    assert immich.count("POST", "/api/assets") == 1
    assert immich.albums[own]["description"] == DESCRIBED["de"]


def test_an_album_is_looked_up_once_per_batch(
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    run_all(engine, settings, start_in_album(editor, db, target, [make.photo(), make.photo()]))
    assert immich.count("GET", "/api/albums") == 1


def test_album_step_errors_fail_the_item_but_duplicate_is_success(
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    run_id = start_in_album(editor, db, target, [make.photo()])
    immich.before = lambda r: (
        immich.json(
            200,
            [{"id": json.loads(r.content)["ids"][0], "success": False, "error": "no_permission"}],
        )
        if r.method == "PUT"
        else None
    )
    run_all(engine, settings, run_id)
    [row] = items(db, run_id)
    assert (row.state, row.error) == ("failed", "immich_album_no_permission")
    assert run_row(db, run_id).state == "failed"
    assert row.remote_id  # kept, so that a retry does not need a second upload


# --- undated photos ------------------------------------------------------------------------


@pytest.mark.parametrize(("language", "tag"), [("de", "Datum unbekannt"), ("en", "date unknown")])
def test_undated_photo_gets_the_tag_and_the_scan_date(
    language: str,
    tag: str,
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
    tmp_path: Path,
) -> None:
    export_settings.set_content_language(db, language, None)  # type: ignore[arg-type]
    db.commit()
    dated = make.photo(tags=("Oma",))
    undated = make.photo(date_value=None, date_precision=None, tags=("Opa",))
    scanned = undated.scanned_at
    run_all(engine, settings, start(editor, target, [dated, undated]))

    by_name = {a["file_name"]: a for a in immich.assets.values()}
    assert len(by_name) == 2
    undated_asset = next(a for n, a in by_name.items() if n.startswith("undated"))
    dated_asset = next(a for n, a in by_name.items() if not n.startswith("undated"))

    def tags(asset: dict[str, Any]) -> list[str]:
        path = tmp_path / f"{asset['id']}.jpg"
        path.write_bytes(asset["bytes"])
        value = read_tags(path).get("XMP-dc:Subject", [])
        return [value] if isinstance(value, str) else list(value)

    assert sorted(tags(undated_asset)) == sorted(["Opa", tag])
    assert tags(dated_asset) == ["Oma"]
    assert dt.datetime.fromisoformat(undated_asset["created_at"]) == scanned
    assert undated_asset["modified_at"] == undated_asset["created_at"]
    assert (
        dt.datetime.fromisoformat(dated_asset["created_at"]).replace(tzinfo=None)
        == dated.date_value
    )


# --- failures ------------------------------------------------------------------------------


def test_rejected_key_makes_the_run_wait_with_a_reason(
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    run_id = start(editor, target, [make.photo()])
    immich.key = "rotated"
    batch(engine, settings, run_id)
    assert [(r.state, r.attempts) for r in items(db, run_id)] == [("waiting", 0)]
    waiting = run_row(db, run_id)
    assert (waiting.state, waiting.error) == ("waiting", "immich_key_rejected")
    assert editor.get(f"/api/v1/exports/{run_id}").json()["error"] == "immich_key_rejected"
    immich.key = KEY
    run_all(engine, settings, run_id)
    assert (run_row(db, run_id).state, run_row(db, run_id).error) == ("done", None)


def test_key_rejected_in_the_middle_of_a_batch_waits_for_a_new_key(
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    run_id = start(editor, target, [make.photo()])
    immich.before = lambda r: (
        immich.json(401, {"message": "Invalid API key"}) if r.url.path == "/api/assets" else None
    )
    assert batch(engine, settings, run_id).delay == job.KEY_DELAY
    assert [(r.state, r.attempts) for r in items(db, run_id)] == [("waiting", 0)]
    assert run_row(db, run_id).error == "immich_key_rejected"


def test_forbidden_fails_only_that_item(
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    uploads: list[httpx2.Request] = []

    def first_is_forbidden(request: httpx2.Request) -> httpx2.Response | None:
        if request.url.path == "/api/assets":
            uploads.append(request)
            if len(uploads) == 1:
                return immich.json(403, {"message": "Missing required permission: asset.upload"})
        return None

    immich.before = first_is_forbidden
    run_id = start(editor, target, [make.photo(), make.photo(), make.photo()])
    run_all(engine, settings, run_id)
    assert sorted(r.state for r in items(db, run_id)) == ["done", "done", "failed"]
    assert next(r.error for r in items(db, run_id) if r.state == "failed") == "immich_forbidden"
    assert run_row(db, run_id).state == "failed"


def test_server_down_waits_without_failing_items(
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    run_id = start(editor, target, [make.photo(), make.photo()])
    immich.down = True
    assert batch(engine, settings, run_id).delay == job.UNREACHABLE_DELAY
    assert [(r.state, r.attempts, r.error) for r in items(db, run_id)] == [("waiting", 0, None)] * 2
    assert run_row(db, run_id).error == "immich_unreachable"
    immich.down = False
    run_all(engine, settings, run_id)
    assert {r.state for r in items(db, run_id)} == {"done"}


def test_server_error_on_an_asset_counts_as_a_try(
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    run_id = start(editor, target, [make.photo()])
    immich.before = lambda r: (
        immich.json(503, {"message": "busy"}) if r.url.path == "/api/assets" else None
    )
    assert batch(engine, settings, run_id).delay == job.UNREACHABLE_DELAY
    [row] = items(db, run_id)
    assert (row.state, row.attempts, row.error) == ("waiting", 1, "immich_server_error")
    assert run_row(db, run_id).error == "immich_server_error"


def test_an_asset_that_always_gets_a_server_error_fails_after_three_tries(
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    bad: list[str] = []

    def one_asset_breaks_the_server(request: httpx2.Request) -> httpx2.Response | None:
        if request.url.path == "/api/assets":
            checksum = request.headers["x-immich-checksum"]
            bad.append(checksum) if not bad else None
            if checksum == bad[0]:
                return immich.json(503, {"message": "boom"})
        return None

    immich.before = one_asset_breaks_the_server
    run_id = start(editor, target, [make.photo(), make.photo(), make.photo()])
    waits = 0
    while True:
        try:
            if not job.run_batch(engine, settings, uuid.UUID(run_id)):
                break
        except RetryLater:
            waits += 1
            assert waits < 10
    rows = items(db, run_id)
    assert sorted(r.state for r in rows) == ["done", "done", "failed"]
    failed = next(r for r in rows if r.state == "failed")
    assert failed.error == "immich_server_error"
    assert failed.file_sha1 == bad[0]
    uploads = [r for r in immich.requests if r.headers.get("x-immich-checksum") == bad[0]]
    assert len(uploads) == 3
    assert run_row(db, run_id).state == "failed"


def test_client_error_on_one_asset_fails_only_that_item(
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    uploads: list[httpx2.Request] = []

    def second_is_refused(request: httpx2.Request) -> httpx2.Response | None:
        if request.url.path == "/api/assets":
            uploads.append(request)
            if len(uploads) == 2:
                return immich.json(413, {"message": "too large"})
        return None

    immich.before = second_is_refused
    run_id = start(editor, target, [make.photo(), make.photo(), make.photo()])
    run_all(engine, settings, run_id)
    assert sorted(r.state for r in items(db, run_id)) == ["done", "done", "failed"]
    assert next(r.error for r in items(db, run_id) if r.state == "failed") == "immich_http_413"
    assert run_row(db, run_id).state == "failed"


def test_tls_failure_has_its_own_code(
    immich: FakeImmich,
    editor: TestClient,
    admin_client: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    immich.tls_broken = True
    body = admin_client.post(f"/api/v1/targets/{target.id}/check").json()
    assert (body["ok"], body["error"]) == (False, "immich_tls_failed")
    run_id = start(editor, target, [make.photo()])
    batch(engine, settings, run_id)
    assert run_row(db, run_id).error == "immich_tls_failed"
    assert [(r.state, r.attempts) for r in items(db, run_id)] == [("waiting", 0)]


# --- photos without an album -----------------------------------------------------------------


def test_photos_without_an_album_get_no_album_in_immich(
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    photos = [make.photo(), make.photo()]
    first = start(editor, target, photos)
    assert {r.album_name for r in items(db, first)} == {None}
    run_all(engine, settings, first)
    assert {r.state for r in items(db, first)} == {"done"}
    assert {r.remote_id for r in items(db, first)} == {a["id"] for a in immich.assets.values()}
    second = start(editor, target, photos, send_anyway=True)
    run_all(engine, settings, second)
    assert {r.state for r in items(db, second)} == {"already_there"}
    assert immich.albums == {}
    assert [c for c in immich.calls if "/api/albums" in c[1]] == []
    assert run_row(db, second).state == "done"


def test_photos_in_an_album_keep_it_next_to_photos_without(
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    run_id = start(editor, target, [make.photo()], album_id=album(db))
    other = start(editor, target, [make.photo()])
    run_all(engine, settings, run_id)
    run_all(engine, settings, other)
    assert [r.album_name for r in items(db, run_id)] == ["Urlaub"]
    assert [r.album_name for r in items(db, other)] == [None]
    [found] = immich.albums.values()
    assert len(found["assets"]) == 1


# --- resume asks first -----------------------------------------------------------------------


def test_a_resumed_item_whose_asset_exists_is_not_uploaded_again(
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    run_id = start(editor, target, [make.photo()])
    run_all(engine, settings, run_id)
    run = run_row(db, run_id)
    run.state = "running"
    [row] = db.scalars(select(ExportItem).where(ExportItem.run_id == run.id))
    row.state, row.remote_id = "waiting", None  # killed before the result was saved
    db.commit()
    run_all(engine, settings, run_id)
    [row] = items(db, run_id)
    assert (row.state, row.remote_id) == ("already_there", next(iter(immich.assets.values()))["id"])
    assert immich.count("POST", "/api/assets/bulk-upload-check") == 2
    assert immich.count("POST", "/api/assets") == 1


@pytest.mark.parametrize("trashed", [False, True])
def test_a_resumed_item_is_looked_up_by_its_earlier_checksum_too(
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
    trashed: bool,
) -> None:
    run_id = start(editor, target, [make.photo()])
    run_all(engine, settings, run_id)
    run = run_row(db, run_id)
    run.state = "running"
    [row] = db.scalars(select(ExportItem).where(ExportItem.run_id == run.id))
    # the earlier try uploaded a file whose bytes the rebuild does not reproduce
    [(_, asset)] = immich.assets.items()
    immich.assets.clear()
    immich.assets["e" * 40] = asset
    asset["trashed"] = trashed
    # two earlier tries with other bytes, the older one is the one Immich has
    row.state, row.remote_id, row.file_sha1 = "waiting", None, "f" * 40
    row.earlier_sha1s = ["e" * 40]
    db.commit()
    run_all(engine, settings, run_id)
    [row] = items(db, run_id)
    if trashed:  # not there for the user, and not the current build: the current one is sent
        assert (row.state, row.error) == ("done", None)
        assert row.remote_id != asset["id"]
        assert immich.count("POST", "/api/assets") == 2
    else:
        assert (row.state, row.remote_id) == ("already_there", asset["id"])
        assert immich.count("POST", "/api/assets") == 1  # no second copy


# --- assets in Immich's trash ----------------------------------------------------------------


@pytest.mark.parametrize("immich", [3, 4], indirect=True)
def test_an_asset_in_the_trash_fails_the_item_until_it_is_restored(
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    photo = make.photo()
    run_all(engine, settings, start_in_album(editor, db, target, [photo]))
    [asset] = immich.assets.values()
    asset["trashed"] = True  # somebody deleted it in Immich
    again = start_in_album(editor, db, target, [photo], send_anyway=True)
    run_all(engine, settings, again)
    [row] = items(db, again)
    assert (row.state, row.error) == ("failed", "immich_in_trash")
    assert run_row(db, again).state == "failed"
    assert immich.count("POST", "/api/assets") == 1  # nothing was sent, not even into the album
    [found] = immich.albums.values()
    assert found["assets"] == [asset["id"]]

    asset["trashed"] = False  # restored in Immich
    assert editor.post(f"/api/v1/exports/{again}/retry").status_code == 200
    run_all(engine, settings, again)
    [row] = items(db, again)
    assert (row.state, row.remote_id, row.error) == ("already_there", asset["id"], None)
    assert immich.count("POST", "/api/assets") == 1
    assert run_row(db, again).state == "done"


def test_an_asset_that_is_there_is_not_uploaded_again(
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    photo = make.photo()
    run_all(engine, settings, start(editor, target, [photo]))
    again = start(editor, target, [photo], send_anyway=True)
    run_all(engine, settings, again)
    assert [r.state for r in items(db, again)] == ["already_there"]
    assert immich.count("POST", "/api/assets") == 1


# --- the target is locked while an album is made -----------------------------------------------


def test_the_target_row_is_locked_while_an_album_is_looked_up(
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    seen: list[str] = []

    @event.listens_for(engine, "before_cursor_execute")
    def record(conn: Any, cursor: Any, statement: str, *_: Any) -> None:
        seen.append(statement)

    immich.before = lambda r: (
        seen.append("HTTP " + r.url.path)
        if r.url.path == "/api/albums" and r.method == "GET"
        else None
    )
    run_id = start_in_album(editor, db, target, [make.photo()])
    run_all(engine, settings, run_id)
    event.remove(engine, "before_cursor_execute", record)
    if engine.dialect.name != "postgresql":
        pytest.skip("SQLite has no row locks")
    asked = seen.index("HTTP /api/albums")
    assert any("FROM export_target" in q and "FOR UPDATE" in q for q in seen[:asked])


@pytest.mark.parametrize("major", [2, 5])
def test_unsupported_major_version_waits(
    major: int,
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    immich.major = major
    run_id = start(editor, target, [make.photo()])
    batch(engine, settings, run_id)
    assert run_row(db, run_id).error == "immich_version_unsupported"
    assert immich.count("POST", "/api/assets") == 0


def test_a_target_without_a_key_waits(
    immich: FakeImmich,
    editor: TestClient,
    db: Session,
    target: ExportTarget,
    make: Maker,
    engine: Engine,
    settings: Settings,
) -> None:
    target.secret = None
    db.commit()
    run_id = start(editor, target, [make.photo()])
    batch(engine, settings, run_id)
    assert run_row(db, run_id).error == "immich_key_missing"


def test_the_real_factory_is_registered(
    db: Session, settings: Settings, target: ExportTarget
) -> None:
    assert isinstance(open_target(settings, target), ImmichTarget)


# --- test connection -------------------------------------------------------------------------


@pytest.mark.parametrize("immich", [3, 4], indirect=True)
def test_check_reports_version_and_permissions(
    immich: FakeImmich, admin_client: TestClient, target: ExportTarget
) -> None:
    response = admin_client.post(f"/api/v1/targets/{target.id}/check")
    assert response.status_code == 200
    expected = "3.4.2" if immich.major == 3 else "4.0.2"
    assert response.json() == {
        "ok": True,
        "version": expected,
        "missing_permissions": [],
        "error": None,
    }
    assert KEY not in response.text


def test_check_lists_missing_permissions(
    immich: FakeImmich, admin_client: TestClient, target: ExportTarget
) -> None:
    immich.permissions = ["asset.upload", "album.read"]
    body = admin_client.post(f"/api/v1/targets/{target.id}/check").json()
    assert body["ok"] is False
    assert body["missing_permissions"] == ["album.create", "album.update", "albumAsset.create"]
    assert body["version"] == "4.0.2"
    immich.permissions = ["asset.upload", "album.read", "album.create", "albumAsset.create"]
    body = admin_client.post(f"/api/v1/targets/{target.id}/check").json()
    assert (body["ok"], body["missing_permissions"]) == (False, ["album.update"])
    immich.permissions = [
        "asset.upload",
        "album.read",
        "album.create",
        "album.update",
        "albumAsset.create",
    ]
    assert admin_client.post(f"/api/v1/targets/{target.id}/check").json()["ok"] is True


@pytest.mark.parametrize(
    ("change", "error"),
    [
        (lambda f: setattr(f, "key", "rotated"), "immich_key_rejected"),
        (lambda f: setattr(f, "down", True), "immich_unreachable"),
        (lambda f: setattr(f, "major", 5), "immich_version_unsupported"),
    ],
)
def test_check_reports_what_is_wrong(
    change: Callable[[FakeImmich], None],
    error: str,
    immich: FakeImmich,
    admin_client: TestClient,
    target: ExportTarget,
) -> None:
    change(immich)
    body = admin_client.post(f"/api/v1/targets/{target.id}/check").json()
    assert (body["ok"], body["error"]) == (False, error)


def test_check_is_for_admins_only(
    immich: FakeImmich, editor: TestClient, target: ExportTarget
) -> None:
    assert editor.post(f"/api/v1/targets/{target.id}/check").status_code == 403


def test_check_of_an_unknown_target_is_404(immich: FakeImmich, admin_client: TestClient) -> None:
    assert admin_client.post(f"/api/v1/targets/{uuid.uuid4()}/check").status_code == 404


def test_check_with_an_unreadable_key(
    immich: FakeImmich, admin_client: TestClient, target: ExportTarget, db: Session
) -> None:
    target.secret = b"not a token"
    db.commit()
    body = admin_client.post(f"/api/v1/targets/{target.id}/check").json()
    assert (body["ok"], body["error"]) == (False, "target_key_unreadable")


def test_check_of_a_folder_target(
    admin_client: TestClient, db: Session, settings: Settings, tmp_path: Path
) -> None:
    row = ExportTarget(name="Disk", type="folder", settings={"subfolder": "x"})
    db.add(row)
    db.commit()
    body = admin_client.post(f"/api/v1/targets/{row.id}/check").json()
    assert body["ok"] is False  # the test setup has no export directory
    assert body["error"] == "export_dir_missing"
