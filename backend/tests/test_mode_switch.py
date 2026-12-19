import threading
import time
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.photos.generate import generate_files
from tests.test_check import LATER, PAUSE, T0, act, add_file, seed, side
from umseitig.imports import importer, sessions, upload_routes
from umseitig.imports.sessions import update_session
from umseitig.models import (
    Album,
    AlbumPhoto,
    ImportLoad,
    ImportSession,
    Photo,
    PhotoSide,
    SourceFile,
    User,
)

NAMES = [f"f{n}" for n in range(1, 9)]


@pytest.fixture
def api(client: TestClient, login_as: Callable[[str], TestClient]) -> TestClient:
    login_as("editor")
    return client


@pytest.fixture(scope="session")
def files(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    return generate_files(tmp_path_factory.mktemp("files"))


@pytest.fixture
def me(api: TestClient, db: Session) -> User:
    return db.scalars(select(User).where(User.username == "editor")).one()


def stuck(db: Session, owner: User, state: str = "stopping") -> ImportSession:
    """What the scanner did: one file per side, but the session expects two pages per file."""
    return seed(db, owner, NAMES, mode="two_page", state=state)


def switch(api: TestClient, session: ImportSession, mode: str = "scan_order") -> Any:
    return api.post(f"/api/v1/sessions/{session.id}/mode", json={"pairing_mode": mode})


def photos(db: Session) -> list[Photo]:
    db.expire_all()
    return list(db.scalars(select(Photo)))


def with_envelope(db: Session, owner: User, names: list[str]) -> tuple[ImportSession, Album]:
    """Two pages per file, `names[0]` is the envelope; single-page files leave it in checking."""
    album = Album(name="album")
    db.add(album)
    db.flush()
    session = ImportSession(
        user_id=owner.id,
        album_id=album.id,
        kind="folder",
        pairing_mode="two_page",
        expects_envelope=True,
        state="stopping",
    )
    db.add(session)
    db.flush()
    for n, name in enumerate(names):
        add_file(db, session, name, T0 + timedelta(seconds=n))
    db.commit()
    update_session(db, session.id, LATER, PAUSE)
    db.commit()
    return session, album


def add_back(api: TestClient, db: Session, front: str, name: str, content: bytes) -> Any:
    return api.post(
        f"/api/v1/photos/{side(db, front).photo_id}/back", files={"file": (name, content)}
    )


def test_switch_repairs_a_stuck_session(api: TestClient, db: Session, me: User) -> None:
    session = stuck(db, me)
    assert session.state == "checking"
    old = {p.id for p in photos(db)}
    assert len(old) == 8 and not any(p.visible for p in photos(db))

    response = switch(api, session)

    assert response.status_code == 200
    out = response.json()
    assert (out["state"], out["pairing_mode"], out["mode_hint"]) == ("closed", "scan_order", None)
    (load,) = out["loads"]
    assert [p["front"]["file_name"] for p in load["pairs"]] == ["f1", "f3", "f5", "f7"]
    assert [p["back"]["file_name"] for p in load["pairs"]] == ["f2", "f4", "f6", "f8"]
    now = photos(db)
    assert len(now) == 4 and all(p.visible for p in now) and not old & {p.id for p in now}
    assert len(db.scalars(select(AlbumPhoto)).all()) == 4
    assert db.get_one(ImportSession, session.id).state == "closed"


def test_switch_clears_confirmations(api: TestClient, db: Session, me: User) -> None:
    session = stuck(db, me)
    load = db.scalars(select(ImportLoad)).one()
    load.confirmed_by, load.confirmed_at = me.id, LATER
    db.commit()
    switch(api, session, "fronts_only")
    db.expire_all()
    assert load.confirmed_by is None
    assert load.confirmed_at is None
    assert len(photos(db)) == 8


@pytest.mark.parametrize("state", ["active", "closed"])
def test_only_a_checking_session_switches(
    api: TestClient, db: Session, me: User, state: str
) -> None:
    if state == "active":
        session = stuck(db, me, state="active")
    else:
        session = seed(db, me, ["a", "b"], mode="scan_order")
    assert db.get_one(ImportSession, session.id).state == state
    mode, before = session.pairing_mode, {p.id for p in photos(db)}
    response = switch(api, session, "fronts_only")
    assert (response.status_code, response.json()) == (409, {"detail": "not_applicable"})
    assert {p.id for p in photos(db)} == before
    assert db.get_one(ImportSession, session.id).pairing_mode == mode


def test_unknown_session(api: TestClient) -> None:
    response = api.post(f"/api/v1/sessions/{UUID(int=7)}/mode", json={"pairing_mode": "two_page"})
    assert response.status_code == 404


def test_invalid_mode(api: TestClient, db: Session, me: User) -> None:
    session = stuck(db, me)
    assert switch(api, session, "nonsense").status_code == 422


def test_owner_or_admin_only(
    api: TestClient,
    db: Session,
    me: User,
    make_user: Callable[..., User],
    login_as: Callable[[str], TestClient],
) -> None:
    other = make_user("editor", username="anna")
    session = stuck(db, other)
    response = switch(api, session)
    assert (response.status_code, response.json()) == (403, {"detail": "not_owner"})
    assert db.get_one(ImportSession, session.id).pairing_mode == "two_page"
    login_as("admin")
    assert switch(api, session).status_code == 200


def test_envelope_is_kept(api: TestClient, db: Session, me: User) -> None:
    session, album = with_envelope(db, me, ["0-envelope", *NAMES])
    envelope = side(db, "0-envelope")
    assert (envelope.kind, db.get_one(Album, album.id).envelope_side_id) == (
        "envelope",
        envelope.id,
    )

    assert switch(api, session).status_code == 200

    db.expire_all()
    assert (envelope.kind, envelope.position) == ("envelope", 0)
    assert db.get_one(Album, album.id).envelope_side_id == envelope.id
    assert len(photos(db)) == 4
    assert db.get_one(ImportSession, session.id).state == "closed"


def test_added_back_waits_and_the_envelope_stays(
    api: TestClient, db: Session, me: User, test_photos: dict[str, list[Path]]
) -> None:
    names = [f"scan-{n}" for n in range(5)]
    session, album = with_envelope(db, me, names)
    assert add_back(
        api, db, "scan-1", "IMG_0001.jpg", test_photos["back"][0].read_bytes()
    ).is_success
    envelope = side(db, "scan-0")
    assert db.get_one(Album, album.id).envelope_side_id == envelope.id

    response = switch(api, session)

    assert response.status_code == 200
    db.expire_all()
    assert (envelope.kind, db.get_one(Album, album.id).envelope_side_id) == (
        "envelope",
        envelope.id,
    )
    added = side(db, "IMG_0001.jpg")
    assert (added.kind, added.photo_id) == ("back", None)
    (load,) = response.json()["loads"]
    assert [(p["front"]["file_name"], p["back"]["file_name"]) for p in load["pairs"]] == [
        ("scan-1", "scan-2"),
        ("scan-3", "scan-4"),
    ]
    assert [s["file_name"] for s in load["waiting_backs"]] == ["IMG_0001.jpg"]
    assert [w["code"] for w in load["warnings"]] == ["odd_count"]
    assert len(photos(db)) == 2
    assert response.json()["state"] == "checking"


def test_added_back_is_no_part_of_the_scan_order(
    api: TestClient, db: Session, me: User, test_photos: dict[str, list[Path]]
) -> None:
    session = seed(db, me, ["s1", "s2", "s3", "s4"], mode="two_page")
    assert add_back(api, db, "s1", "IMG_0001.jpg", test_photos["back"][0].read_bytes()).is_success

    response = switch(api, session)

    (load,) = response.json()["loads"]
    assert [(p["front"]["file_name"], p["back"]["file_name"]) for p in load["pairs"]] == [
        ("s1", "s2"),
        ("s3", "s4"),
    ]
    assert [s["file_name"] for s in load["waiting_backs"]] == ["IMG_0001.jpg"]


def test_discarded_sides_stay_discarded(api: TestClient, db: Session, me: User) -> None:
    session = stuck(db, me)
    assert api.post("/api/v1/pairs/discard", json=act(db, "f8")).status_code == 200
    gone = side(db, "f8")
    before = (gone.kind, gone.photo_id, gone.position, gone.discarded_at)
    assert gone.discarded_at is not None

    response = switch(api, session)

    assert response.status_code == 200
    db.expire_all()
    assert (gone.kind, gone.photo_id, gone.position, gone.discarded_at) == before
    # three new photos, and the trashed one stays in the trash
    assert sorted(p.deleted_at is not None for p in photos(db)) == [False] * 3 + [True]
    (load,) = response.json()["loads"]
    assert [w["code"] for w in load["warnings"]] == ["odd_count"]
    assert response.json()["state"] == "checking"


def test_mode_hint(api: TestClient, db: Session, me: User) -> None:
    session = stuck(db, me)
    assert api.get(f"/api/v1/sessions/{session.id}").json()["mode_hint"] == "single_page_files"
    assert switch(api, session).json()["mode_hint"] is None

    pdf = seed(db, me, ["only"], mode="two_page")
    add_file(db, pdf, "scan.pdf", T0 + timedelta(seconds=30), pages=2)
    db.commit()
    assert api.get(f"/api/v1/sessions/{pdf.id}").json()["mode_hint"] is None

    empty = seed(db, me, [], mode="two_page")
    assert api.get(f"/api/v1/sessions/{empty.id}").json()["mode_hint"] is None


def test_mode_hint_needs_two_files(api: TestClient, db: Session, me: User) -> None:
    one = seed(db, me, ["only"], mode="two_page")
    assert api.get(f"/api/v1/sessions/{one.id}").json()["mode_hint"] is None
    add_file(db, one, "second", T0 + timedelta(seconds=30))
    db.commit()
    assert api.get(f"/api/v1/sessions/{one.id}").json()["mode_hint"] == "single_page_files"


def test_mode_hint_ignores_the_envelope_file(api: TestClient, db: Session, me: User) -> None:
    session = ImportSession(
        user_id=me.id, kind="folder", pairing_mode="two_page", expects_envelope=True
    )
    db.add(session)
    db.flush()
    add_file(db, session, "0-envelope", T0, pages=2)
    add_file(db, session, "f1", T0 + timedelta(seconds=1))
    add_file(db, session, "f2", T0 + timedelta(seconds=2))
    db.commit()
    update_session(db, session.id, LATER, PAUSE)
    db.commit()
    assert api.get(f"/api/v1/sessions/{session.id}").json()["mode_hint"] == "single_page_files"


def race(
    api: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    where: tuple[Any, str],
    first: Callable[[TestClient], Any],
    second: Callable[[TestClient], Any],
    *,
    after: bool = False,
) -> tuple[Any, Any]:
    """Runs two requests; `first` is held at `where` until `second` is under way."""
    module, name = where
    real = getattr(module, name)
    locked, started = threading.Event(), threading.Event()
    arrived: list[int] = []

    def hold() -> None:
        locked.set()
        started.wait(10)
        time.sleep(0.5)  # the second request is now waiting for the session lock, or reads late

    def hooked(*args: Any, **kwargs: Any) -> Any:
        mine = len(arrived)  # requests run in worker threads, so count arrivals instead
        arrived.append(mine)
        if mine == 0 and not after:
            hold()
        result = real(*args, **kwargs)
        if mine == 0 and after:
            hold()
        return result

    monkeypatch.setattr(module, name, hooked)
    results: dict[str, Any] = {}

    def run(key: str, call: Callable[[TestClient], Any]) -> None:
        client = TestClient(api.app, base_url="https://testserver", cookies=api.cookies)
        client.headers["X-Umseitig"] = "1"
        response = call(client)
        results[key] = (response.status_code, response.json())

    one = threading.Thread(target=run, args=("first", first))
    two = threading.Thread(target=run, args=("second", second))
    one.start()
    assert locked.wait(10)
    two.start()
    started.set()
    one.join(30)
    two.join(30)
    return results["first"], results["second"]


def test_switch_holds_the_session_lock(
    api: TestClient, db: Session, me: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = stuck(db, me)
    photo = side(db, "f1").photo_id
    swap = {"photo_id": str(photo), "version": 1}
    first, second = race(
        api,
        monkeypatch,
        (sessions, "_lock_session"),
        lambda c: c.post(
            f"/api/v1/sessions/{session.id}/mode", json={"pairing_mode": "scan_order"}
        ),
        lambda c: c.post("/api/v1/pairs/swap", json=swap),
        after=True,
    )
    # the swap waits for the switch, then finds the photo gone; without the lock it would win
    assert first[0] == 200
    assert second == (404, {"detail": "not_found"})
    fronts = db.scalars(select(PhotoSide).where(PhotoSide.kind == "front")).all()
    assert len(photos(db)) == len(fronts) == 4
    assert {p.id for p in photos(db)} == {s.photo_id for s in fronts}
    assert all(p.visible for p in photos(db))
    assert db.get_one(ImportSession, session.id).state == "closed"


def test_add_back_during_a_switch_is_refused(
    api: TestClient,
    db: Session,
    me: User,
    monkeypatch: pytest.MonkeyPatch,
    test_photos: dict[str, list[Path]],
) -> None:
    session = stuck(db, me)
    content = test_photos["back"][0].read_bytes()
    photo = side(db, "f1").photo_id
    first, second = race(
        api,
        monkeypatch,
        (sessions, "_lock_session"),
        lambda c: c.post(
            f"/api/v1/sessions/{session.id}/mode", json={"pairing_mode": "scan_order"}
        ),
        lambda c: c.post(f"/api/v1/photos/{photo}/back", files={"file": ("late.jpg", content)}),
        after=True,
    )
    assert first[0] == 200
    assert second == (409, {"detail": "version_conflict"})
    db.expire_all()
    fronts = db.scalars(select(PhotoSide).where(PhotoSide.kind == "front")).all()
    assert len(photos(db)) == len(fronts) == 4
    late = side(db, "late.jpg")
    assert late.discarded_at is not None and late.photo_id is None
    assert db.get_one(ImportSession, session.id).state == "closed"


def test_switch_after_a_racing_add_back_frees_the_new_back(
    api: TestClient,
    db: Session,
    me: User,
    monkeypatch: pytest.MonkeyPatch,
    test_photos: dict[str, list[Path]],
) -> None:
    session = stuck(db, me)
    content = test_photos["back"][0].read_bytes()
    photo = side(db, "f1").photo_id
    first, second = race(
        api,
        monkeypatch,
        (upload_routes, "_lock_session"),
        lambda c: c.post(f"/api/v1/photos/{photo}/back", files={"file": ("late.jpg", content)}),
        lambda c: c.post(
            f"/api/v1/sessions/{session.id}/mode", json={"pairing_mode": "scan_order"}
        ),
        after=True,
    )
    assert (first[0], second[0]) == (200, 200)
    late = side(db, "late.jpg")
    assert (late.kind, late.photo_id, late.discarded_at) == ("back", None, None)
    fronts = db.scalars(select(PhotoSide).where(PhotoSide.kind == "front")).all()
    assert len(photos(db)) == len(fronts) == 4
    assert {p.id for p in photos(db)} == {s.photo_id for s in fronts}
    assert db.get_one(ImportSession, session.id).state == "checking"


def test_mode_hint_ignores_added_backs(api: TestClient, db: Session, me: User) -> None:
    session = seed(db, me, ["a", "b", "c"], mode="two_page")
    hint = api.get(f"/api/v1/sessions/{session.id}").json()["mode_hint"]
    assert hint == "single_page_files"
    files = db.scalars(select(SourceFile).order_by(SourceFile.original_name)).all()
    files[0].added_back = True
    db.commit()
    assert api.get(f"/api/v1/sessions/{session.id}").json()["mode_hint"] == "single_page_files"
    files[1].added_back = True  # a single file left proves nothing
    db.commit()
    assert api.get(f"/api/v1/sessions/{session.id}").json()["mode_hint"] is None


def test_rejected_add_back_settles_the_session(
    api: TestClient,
    db: Session,
    me: User,
    monkeypatch: pytest.MonkeyPatch,
    files: dict[str, Path],
) -> None:
    session = stuck(db, me)
    photo = side(db, "f1").photo_id
    real = importer.import_path

    def import_then_switch(*args: Any, **kwargs: Any) -> Any:
        result = real(*args, **kwargs)
        # the switch finds the two-page file as waiting backs and keeps the session in checking
        client = TestClient(api.app, base_url="https://testserver", cookies=api.cookies)
        client.headers["X-Umseitig"] = "1"
        mode = client.post(
            f"/api/v1/sessions/{session.id}/mode", json={"pairing_mode": "scan_order"}
        )
        assert mode.json()["state"] == "checking"
        return result

    monkeypatch.setattr(upload_routes, "import_path", import_then_switch)
    response = api.post(
        f"/api/v1/photos/{photo}/back",
        files={"file": ("two.tif", files["tiff_2page"].read_bytes())},
    )

    assert (response.status_code, response.json()) == (422, {"detail": "one_page_only"})
    db.expire_all()
    assert db.get_one(ImportSession, session.id).state == "closed"
    assert all(p.visible for p in photos(db))
