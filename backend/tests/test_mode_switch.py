import threading
import time
from collections.abc import Callable
from datetime import timedelta
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.test_check import LATER, PAUSE, T0, add_file, seed, side
from umseitig.imports import sessions
from umseitig.imports.sessions import update_session
from umseitig.models import (
    Album,
    AlbumPhoto,
    ImportLoad,
    ImportSession,
    Photo,
    PhotoSide,
    User,
)

NAMES = [f"f{n}" for n in range(1, 9)]


@pytest.fixture
def api(client: TestClient, login_as: Callable[[str], TestClient]) -> TestClient:
    login_as("editor")
    return client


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
    album = Album(name="album")
    db.add(album)
    db.flush()
    session = ImportSession(
        user_id=me.id,
        album_id=album.id,
        kind="folder",
        pairing_mode="two_page",
        expects_envelope=True,
        state="stopping",
    )
    db.add(session)
    db.flush()
    for n, name in enumerate(["0-envelope", *NAMES]):
        add_file(db, session, name, T0 + timedelta(seconds=n))
    db.commit()
    update_session(db, session.id, LATER, PAUSE)
    db.commit()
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


def test_discarded_sides_stay_discarded(api: TestClient, db: Session, me: User) -> None:
    session = stuck(db, me)
    gone = side(db, "f8")
    gone.discarded_at, gone.discarded_by = LATER, me.id
    db.commit()

    response = switch(api, session)

    assert response.status_code == 200
    db.expire_all()
    assert (gone.kind, gone.photo_id, gone.discarded_at is not None) == ("pending", None, True)
    assert len(photos(db)) == 3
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


def test_mode_hint_ignores_the_envelope_file(api: TestClient, db: Session, me: User) -> None:
    session = ImportSession(
        user_id=me.id, kind="folder", pairing_mode="two_page", expects_envelope=True
    )
    db.add(session)
    db.flush()
    add_file(db, session, "0-envelope", T0, pages=2)
    add_file(db, session, "f1", T0 + timedelta(seconds=1))
    db.commit()
    update_session(db, session.id, LATER, PAUSE)
    db.commit()
    assert api.get(f"/api/v1/sessions/{session.id}").json()["mode_hint"] == "single_page_files"


def test_switch_serialised_with_pairing(
    api: TestClient, db: Session, me: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = stuck(db, me)
    locked, started = threading.Event(), threading.Event()
    arrived: list[int] = []
    real = sessions._reset

    def hooked(db: Session, file_ids: Any) -> None:
        mine = len(arrived)
        arrived.append(mine)
        real(db, file_ids)
        if mine == 0:
            locked.set()
            started.wait(10)
            time.sleep(0.5)  # the pairing job is now waiting for the session lock

    monkeypatch.setattr(sessions, "_reset", hooked)
    results: dict[str, Any] = {}

    def run_switch() -> None:
        client = TestClient(api.app, base_url="https://testserver", cookies=api.cookies)
        results["switch"] = client.post(
            f"/api/v1/sessions/{session.id}/mode",
            json={"pairing_mode": "scan_order"},
            headers={"X-Umseitig": "1"},
        ).status_code

    def run_pairing() -> None:
        with Session(db.get_bind()) as other, other.begin():
            results["pairing"] = update_session(other, session.id, LATER, PAUSE)

    one = threading.Thread(target=run_switch)
    two = threading.Thread(target=run_pairing)
    one.start()
    assert locked.wait(10)
    two.start()
    started.set()
    one.join(30)
    two.join(30)

    assert results == {"switch": 200, "pairing": None}
    now = photos(db)
    fronts = db.scalars(select(PhotoSide).where(PhotoSide.kind == "front")).all()
    assert len(now) == len(fronts) == 4
    assert {p.id for p in now} == {s.photo_id for s in fronts}
    assert all(p.visible for p in now)
    assert db.get_one(ImportSession, session.id).state == "closed"
