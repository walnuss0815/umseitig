import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.modelhelpers import add_reader
from umseitig.ai.origin import set_origin
from umseitig.imports import check
from umseitig.imports.sessions import update_session, update_unsessioned
from umseitig.models import (
    Album,
    AlbumPhoto,
    ChangeLog,
    FieldOrigin,
    ImportLoad,
    ImportSession,
    Job,
    Photo,
    PhotoSide,
    PhotoTag,
    SourceFile,
    Tag,
    User,
)

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
PAUSE = timedelta(seconds=60)
LATER = T0 + timedelta(minutes=10)
FLAGS = {"blank": {"is_blank": True}, "photo": {"looks_like_photo": True}}


def add_file(
    db: Session, session: ImportSession | None, name: str, seen: datetime, pages: int = 1
) -> SourceFile:
    file = SourceFile(
        session_id=session.id if session else None,
        channel="folder",
        original_name=name,
        first_seen_at=seen,
        last_change_at=seen,
        page_count=pages,
        state="imported",
    )
    db.add(file)
    db.flush()
    for page in range(pages):
        db.add(
            PhotoSide(
                source_file_id=file.id,
                page_index=page,
                kind="pending",
                width=100,
                height=100,
                is_blank=False,
                looks_like_photo=False,
            )
        )
    return file


def seed(
    db: Session,
    user: User,
    names: list[str],
    mode: str = "scan_order",
    at: datetime = LATER,
    state: str = "stopping",
) -> ImportSession:
    """One file per name, all in one load; `at` decides whether the load is closed yet."""
    album = Album(name="album")
    db.add(album)
    db.flush()
    session = ImportSession(
        user_id=user.id,
        album_id=album.id,
        kind="folder",
        pairing_mode=mode,
        expects_envelope=False,
        state=state,
    )
    db.add(session)
    db.flush()
    for n, name in enumerate(names):
        add_file(db, session, name, T0 + timedelta(seconds=n))
    db.commit()
    update_session(db, session.id, at, PAUSE)
    db.commit()
    return session


def side(db: Session, name: str) -> PhotoSide:
    db.expire_all()
    return db.scalars(
        select(PhotoSide).join(SourceFile).where(SourceFile.original_name == name)
    ).one()


def photo_of(db: Session, name: str) -> Photo:
    return db.get_one(Photo, side(db, name).photo_id)


def body(db: Session, name: str) -> dict[str, Any]:
    photo = photo_of(db, name)
    return {"photo_id": str(photo.id), "version": photo.version}


def act(db: Session, name: str) -> dict[str, Any]:
    """The body of shift and discard: the side and its photo as the client saw them."""
    one = side(db, name)
    version = db.get_one(Photo, one.photo_id).version if one.photo_id else None
    return {
        "side_id": str(one.id),
        "photo_id": one.photo_id and str(one.photo_id),
        "version": version,
    }


def flag(db: Session, name: str, which: str) -> None:
    for key, value in FLAGS[which].items():
        setattr(side(db, name), key, value)
    db.commit()


@pytest.fixture
def api(client: TestClient, login_as: Callable[[str], TestClient]) -> TestClient:
    login_as("editor")
    client.headers["X-Umseitig"] = "1"
    return client


@pytest.fixture
def owner(make_user: Callable[..., User]) -> User:
    return make_user("editor", username="anna")


def kinds(db: Session, *names: str) -> list[tuple[str, bool]]:
    return [(side(db, n).kind, side(db, n).photo_id is not None) for n in names]


def test_swap(api: TestClient, db: Session, owner: User) -> None:
    session = seed(db, owner, ["a", "b", "c"])  # c waits as a back, so the session stays open
    request = body(db, "a")
    response = api.post("/api/v1/pairs/swap", json=request)
    assert response.status_code == 200
    assert side(db, "a").kind == "back" and side(db, "b").kind == "front"
    assert side(db, "a").photo_id == side(db, "b").photo_id == UUID(request["photo_id"])
    assert photo_of(db, "a").version == request["version"] + 1
    (load,) = response.json()["loads"]
    assert load["pairs"][0]["front"]["file_name"] == "b"
    assert load["pairs"][0]["version"] == request["version"] + 1
    assert db.get_one(ImportSession, session.id).state == "checking"


def test_swap_without_back(api: TestClient, db: Session, owner: User) -> None:
    seed(db, owner, ["a", "b", "c"])
    flag(db, "a", "blank")
    api.post("/api/v1/pairs/no-back", json=body(db, "a"))
    response = api.post("/api/v1/pairs/swap", json=body(db, "a"))
    assert (response.status_code, response.json()) == (409, {"detail": "no_back"})


def test_stale_version_conflict(api: TestClient, db: Session, owner: User) -> None:
    seed(db, owner, ["a", "b", "c"])
    request = body(db, "a")
    for path in ("swap", "no-back"):
        stale = {**request, "version": request["version"] - 1}
        response = api.post(f"/api/v1/pairs/{path}", json=stale)
        assert (response.status_code, response.json()) == (409, {"detail": "version_conflict"})
    waiting = side(db, "c")
    stale = {**request, "version": 99, "side_id": str(waiting.id)}
    assert api.post("/api/v1/pairs/attach", json=stale).json() == {"detail": "version_conflict"}
    assert kinds(db, "a", "b", "c") == [("front", True), ("back", True), ("back", False)]
    assert photo_of(db, "a").version == request["version"]


def test_no_back_and_attach_round_trip(api: TestClient, db: Session, owner: User) -> None:
    seed(db, owner, ["a", "b", "c"])
    request = body(db, "a")
    response = api.post("/api/v1/pairs/no-back", json=request)
    assert response.status_code == 200
    assert kinds(db, "b") == [("back", False)]
    (load,) = response.json()["loads"]
    assert {s["file_name"] for s in load["waiting_backs"]} == {"b", "c"}

    again = body(db, "a")
    assert again["version"] == request["version"] + 1
    attach = {**again, "side_id": str(side(db, "b").id)}
    assert api.post("/api/v1/pairs/attach", json=attach).status_code == 200
    assert kinds(db, "a", "b") == [("front", True), ("back", True)]
    assert photo_of(db, "a").version == request["version"] + 2


def test_attach_refusals(api: TestClient, db: Session, owner: User) -> None:
    seed(db, owner, ["a", "b", "c"])
    request = body(db, "a")
    has_back = {**request, "side_id": str(side(db, "c").id)}
    assert api.post("/api/v1/pairs/attach", json=has_back).json() == {"detail": "has_back"}
    api.post("/api/v1/pairs/no-back", json=request)
    not_waiting = {**body(db, "a"), "side_id": str(side(db, "a").id)}
    response = api.post("/api/v1/pairs/attach", json=not_waiting)
    assert (response.status_code, response.json()) == (409, {"detail": "not_waiting"})


def test_shift_fixes_a_missing_back(api: TestClient, db: Session, owner: User) -> None:
    seed(
        db, owner, ["s1", "s2", "s3", "s4", "s5"]
    )  # files s1..s5 are F1 F2 B2 F3 B3, B1 is missing
    assert kinds(db, "s5") == [("back", False)]
    old = {photo_of(db, n).id for n in ("s1", "s3")}
    response = api.post("/api/v1/pairs/shift", json=act(db, "s2"))
    assert response.status_code == 200
    assert kinds(db, "s1", "s2", "s3", "s4", "s5") == [
        ("front", True),
        ("front", True),
        ("back", True),
        ("front", True),
        ("back", True),
    ]
    assert photo_of(db, "s2").id == side(db, "s3").photo_id
    assert photo_of(db, "s4").id == side(db, "s5").photo_id
    assert side(db, "s1").photo_id is not None
    assert [side(db, n).position for n in ("s1", "s2", "s3", "s4", "s5")] == [0, 2, 3, 4, 5]
    assert not old & {p.id for p in db.scalars(select(Photo))}  # the old rows are gone
    assert db.get_one(ImportSession, side_session(db)).state == "closed"
    assert all(p.visible for p in db.scalars(select(Photo)))
    assert len(db.scalars(select(AlbumPhoto)).all()) == 3
    pairs = response.json()["loads"][0]["pairs"]
    assert [(p["front"]["file_name"], p["back"] and p["back"]["file_name"]) for p in pairs] == [
        ("s1", None),
        ("s2", "s3"),
        ("s4", "s5"),
    ]


def test_shift_refuses_to_delete_edited_photos(api: TestClient, db: Session, owner: User) -> None:
    seed(db, owner, ["s1", "s2", "s3", "s4", "s5"])
    edited = photo_of(db, "s2")
    tag = Tag(name="x", name_key="x")
    db.add(tag)
    db.flush()
    edited.tags = [tag]
    db.add(ChangeLog(photo_id=edited.id, field="caption", old_value=None, new_value="c"))
    db.commit()
    edited_id = edited.id
    positions = [side(db, n).position for n in ("s1", "s2", "s3", "s4", "s5")]
    response = api.post("/api/v1/pairs/shift", json=act(db, "s2"))
    assert (response.status_code, response.json()) == (409, {"detail": "photos_edited"})
    db.expire_all()
    assert db.get(Photo, edited_id) is not None
    assert len(db.scalars(select(ChangeLog)).all()) == 1
    assert len(db.scalars(select(PhotoTag)).all()) == 1
    assert side(db, "s2").photo_id == edited_id
    assert [side(db, n).position for n in ("s1", "s2", "s3", "s4", "s5")] == positions


def test_shift_clears_the_covers_of_the_sides_it_resets(
    api: TestClient, db: Session, owner: User
) -> None:
    seed(db, owner, ["s1", "s2", "s3", "s4", "s5"])
    album = db.scalars(select(Album)).one()
    album.cover_side_id = side(db, "s2").id
    db.commit()
    album_id, version = album.id, album.version
    assert api.post("/api/v1/pairs/shift", json=act(db, "s2")).status_code == 200
    db.expire_all()
    album = db.get_one(Album, album_id)
    assert (album.cover_side_id, album.version) == (None, version + 1)


def test_swap_keeps_parity_for_a_shift(api: TestClient, db: Session, owner: User) -> None:
    seed(db, owner, ["s1", "s2", "s3", "s4", "s5", "s6"])
    api.post("/api/v1/pairs/swap", json=body(db, "s3"))
    assert [side(db, n).position for n in ("s3", "s4")] == [3, 2]
    response = api.post("/api/v1/pairs/shift", json=act(db, "s4"))
    assert response.status_code == 200
    # s4 and s3 move together, so the back s3 never becomes a photo of its own
    assert side(db, "s4").kind == "back" and side(db, "s4").photo_id is None
    assert side(db, "s3").kind == "front" and side(db, "s5").kind == "back"
    assert side(db, "s3").photo_id == side(db, "s5").photo_id


def test_discard_after_a_concurrent_swap(api: TestClient, db: Session, owner: User) -> None:
    seed(db, owner, ["a", "b", "c"])
    mine = act(db, "a")  # what this client saw
    assert api.post("/api/v1/pairs/swap", json=body(db, "a")).status_code == 200
    response = api.post("/api/v1/pairs/discard", json=mine)
    assert (response.status_code, response.json()) == (409, {"detail": "version_conflict"})
    assert photo_of(db, "a").deleted_at is None
    assert side(db, "a").discarded_at is None


def test_shift_twice_is_refused(api: TestClient, db: Session, owner: User) -> None:
    seed(db, owner, ["s1", "s2", "s3", "s4", "s5"])
    first, other = act(db, "s2"), act(db, "s5")
    assert api.post("/api/v1/pairs/shift", json=first).status_code == 200
    positions = [side(db, n).position for n in ("s1", "s2", "s3", "s4", "s5")]
    for stale in (first, other):  # a double click, and a client that saw the old photos
        response = api.post("/api/v1/pairs/shift", json=stale)
        assert (response.status_code, response.json()) == (409, {"detail": "version_conflict"})
    assert [side(db, n).position for n in ("s1", "s2", "s3", "s4", "s5")] == positions
    assert len(db.scalars(select(AlbumPhoto)).all()) == len(db.scalars(select(Photo)).all())


def test_attach_stays_inside_one_load(api: TestClient, db: Session, owner: User) -> None:
    album = Album(name="two loads")
    db.add(album)
    db.flush()
    session = ImportSession(
        user_id=owner.id,
        album_id=album.id,
        kind="folder",
        pairing_mode="scan_order",
        expects_envelope=False,
        state="stopping",
    )
    db.add(session)
    db.flush()
    for name, seconds in (("a", 0), ("b", 1), ("c", 2), ("x", 300)):
        add_file(db, session, name, T0 + timedelta(seconds=seconds))
    db.commit()
    update_session(db, session.id, LATER, PAUSE)
    db.commit()
    assert side(db, "x").photo_id is None
    request = {**body(db, "a"), "side_id": str(side(db, "x").id)}
    response = api.post("/api/v1/pairs/attach", json=request)
    assert (response.status_code, response.json()) == (409, {"detail": "not_applicable"})
    assert side(db, "x").photo_id is None


def side_session(db: Session) -> UUID:
    return db.scalars(select(ImportSession.id)).one()


def test_shift_not_applicable(api: TestClient, db: Session, owner: User) -> None:
    seed(db, owner, ["a", "b"], mode="fronts_only")
    response = api.post("/api/v1/pairs/shift", json=act(db, "a"))
    assert (response.status_code, response.json()) == (409, {"detail": "not_applicable"})


def test_discard_front_trashes_the_photo(api: TestClient, db: Session, owner: User) -> None:
    seed(db, owner, ["a", "b", "c"])
    editor = db.scalars(select(User).where(User.username == "editor")).one()
    photo = photo_of(db, "a")
    response = api.post("/api/v1/pairs/discard", json=act(db, "a"))
    assert response.status_code == 200
    db.expire_all()
    db.refresh(photo)
    assert photo.deleted_at is not None and photo.deleted_by == editor.id
    assert photo.version == 2
    discarded = side(db, "a")
    assert discarded.discarded_at is not None and discarded.discarded_by == editor.id
    assert discarded.photo_id is None
    assert kinds(db, "b") == [("back", False)]
    (load,) = response.json()["loads"]
    assert load["pairs"] == []
    assert {s["file_name"] for s in load["waiting_backs"]} == {"b", "c"}


def test_discard_back_keeps_the_photo(api: TestClient, db: Session, owner: User) -> None:
    seed(db, owner, ["a", "b", "c"])
    photo = photo_of(db, "a")
    api.post("/api/v1/pairs/discard", json=act(db, "b"))
    db.refresh(photo)
    assert photo.deleted_at is None and photo.version == 2
    assert side(db, "b").discarded_at is not None and side(db, "b").photo_id is None


def test_last_fix_closes_the_session(api: TestClient, db: Session, owner: User) -> None:
    session = seed(db, owner, ["a", "b", "c"])
    assert session.state == "checking"
    assert not any(p.visible for p in db.scalars(select(Photo)))
    response = api.post("/api/v1/pairs/discard", json=act(db, "c"))
    assert response.json()["state"] == "closed"
    db.refresh(session)
    assert session.state == "closed"
    assert all(p.visible for p in db.scalars(select(Photo)))


def test_confirm_load(api: TestClient, db: Session, owner: User) -> None:
    session = seed(db, owner, ["a", "b", "c"])
    request = {"session_id": str(session.id), "number": 1}
    response = api.post("/api/v1/loads/confirm", json=request)
    assert response.status_code == 200
    assert response.json()["state"] == "closed"
    assert response.json()["loads"][0]["confirmed"] is True
    db.expire_all()
    load = db.get_one(ImportLoad, (session.id, 1))
    assert load.confirmed_by is not None and load.confirmed_at is not None
    assert all(p.visible for p in db.scalars(select(Photo)))
    assert api.post("/api/v1/loads/confirm", json={**request, "number": 7}).status_code == 404


def test_open_load_refuses_every_action(api: TestClient, db: Session, owner: User) -> None:
    session = seed(db, owner, ["a", "b", "c"], at=T0 + timedelta(seconds=5), state="active")
    assert db.get_one(ImportLoad, (session.id, 1)).closed_at is None
    request = body(db, "a")
    waiting = str(side(db, "c").id)
    calls = [
        ("swap", request),
        ("no-back", request),
        ("attach", {**request, "side_id": waiting}),
        ("shift", act(db, "c")),
        ("discard", act(db, "c")),
    ]
    for path, payload in calls:
        response = api.post(f"/api/v1/pairs/{path}", json=payload)
        assert (response.status_code, response.json()) == (409, {"detail": "load_open"}), path
    confirm = api.post("/api/v1/loads/confirm", json={"session_id": str(session.id), "number": 1})
    assert confirm.json() == {"detail": "load_open"}
    assert photo_of(db, "a").version == request["version"]


def test_unknown_ids_are_404(api: TestClient) -> None:
    missing = str(UUID(int=1))
    assert (
        api.post("/api/v1/pairs/swap", json={"photo_id": missing, "version": 1}).status_code == 404
    )
    assert (
        api.post(
            "/api/v1/pairs/shift", json={"side_id": missing, "photo_id": None, "version": None}
        ).status_code
        == 404
    )
    assert (
        api.post(
            "/api/v1/pairs/discard", json={"side_id": missing, "photo_id": None, "version": None}
        ).status_code
        == 404
    )


def test_unsessioned_files(api: TestClient, db: Session, owner: User) -> None:
    odd = add_file(db, None, "three", T0, pages=3)
    add_file(db, None, "single", T0)
    db.commit()
    for file in db.scalars(select(SourceFile)).all():
        update_unsessioned(db, file.id, LATER)
    db.commit()
    assert {p.visible for p in db.scalars(select(Photo))} == {True, False}

    check = api.get("/api/v1/import/check").json()
    (waiting,) = check["unsessioned"]["waiting_backs"]
    assert waiting["file_name"] == "three" and check["sessions"] == []
    assert [w["code"] for w in check["unsessioned"]["warnings"]] == ["odd_pages"]
    assert check["unsessioned"]["warnings"][0]["side_id"] == waiting["id"]

    response = api.post(
        "/api/v1/pairs/discard", json={"side_id": waiting["id"], "photo_id": None, "version": None}
    )
    assert response.status_code == 200
    assert response.json()["unsessioned"] == {"waiting_backs": [], "warnings": []}
    assert all(p.visible for p in db.scalars(select(Photo).where(Photo.deleted_at.is_(None))))
    assert db.get_one(SourceFile, odd.id).session_id is None


def test_looks_right_for_a_file_without_session(api: TestClient, db: Session, owner: User) -> None:
    file = add_file(db, None, "white", T0)
    side(db, "white").is_blank = True
    db.commit()
    update_unsessioned(db, file.id, LATER)
    db.commit()
    assert [p.visible for p in db.scalars(select(Photo))] == [False]

    (warning,) = api.get("/api/v1/import/check").json()["unsessioned"]["warnings"]
    assert (warning["code"], warning["file_id"]) == ("blank_front", str(file.id))

    response = api.post("/api/v1/loads/confirm", json={"file_id": warning["file_id"]})
    assert response.status_code == 200
    assert response.json()["unsessioned"] == {"waiting_backs": [], "warnings": []}
    assert [p.visible for p in db.scalars(select(Photo))] == [True]
    assert side(db, "white").is_blank is False


def test_confirm_needs_one_target(api: TestClient, db: Session, owner: User) -> None:
    file = add_file(db, None, "white", T0)
    db.commit()
    both = {"file_id": str(file.id), "session_id": str(UUID(int=1)), "number": 1}
    for payload in ({}, both, {"session_id": str(UUID(int=1))}):
        assert api.post("/api/v1/loads/confirm", json=payload).status_code == 422
    session = seed(db, owner, ["a", "b", "c"])
    other = {
        "file_id": str(
            db.scalars(select(SourceFile.id).where(SourceFile.session_id == session.id)).first()
        )
    }
    assert api.post("/api/v1/loads/confirm", json=other).json() == {"detail": "not_applicable"}


def test_check_lists_checking_sessions(api: TestClient, db: Session, owner: User) -> None:
    checking = seed(db, owner, ["a", "b", "c"])
    other = seed(db, owner, ["x", "y"])
    assert other.state == "closed"
    sessions = api.get("/api/v1/import/check").json()["sessions"]
    assert [s["id"] for s in sessions] == [str(checking.id)]
    assert sessions[0]["state"] == "checking"


WAITING = {"side_id": str(UUID(int=2)), "photo_id": None, "version": None}
ACTIONS = [
    ("/api/v1/pairs/swap", {"photo_id": str(UUID(int=1)), "version": 1}),
    ("/api/v1/pairs/no-back", {"photo_id": str(UUID(int=1)), "version": 1}),
    (
        "/api/v1/pairs/attach",
        {"photo_id": str(UUID(int=1)), "version": 1, "side_id": str(UUID(int=2))},
    ),
    ("/api/v1/pairs/shift", WAITING),
    ("/api/v1/pairs/discard", WAITING),
    ("/api/v1/loads/confirm", {"session_id": str(UUID(int=3)), "number": 1}),
]


@pytest.mark.parametrize(("path", "payload"), ACTIONS)
@pytest.mark.parametrize("actor", ["anonymous", "viewer", "editor"])
def test_action_roles(
    client: TestClient,
    login_as: Callable[[str], TestClient],
    path: str,
    payload: dict[str, Any],
    actor: str,
) -> None:
    if actor != "anonymous":
        login_as(actor)
    response = client.post(path, json=payload, headers={"X-Umseitig": "1"})
    assert response.status_code == {"anonymous": 401, "viewer": 403, "editor": 404}[actor]


def race(
    api: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    first: tuple[str, dict[str, Any]],
    second: tuple[str, dict[str, Any]],
) -> list[tuple[int, Any]]:
    """Two clients act on one load; the second starts once the first holds the lock."""
    locked, started = threading.Event(), threading.Event()
    arrived: list[int] = []
    real = check._lock

    def hooked(db: Session, side: PhotoSide) -> None:
        mine = len(arrived)  # requests run in worker threads, so count arrivals instead
        arrived.append(mine)
        real(db, side)
        if mine == 0:
            locked.set()
            started.wait(10)
            time.sleep(0.5)  # the second request is now waiting for the lock, or reads late

    monkeypatch.setattr(check, "_lock", hooked)
    results: dict[str, tuple[int, Any]] = {}

    def run(name: str, call: tuple[str, dict[str, Any]]) -> None:
        client = TestClient(api.app, base_url="https://testserver", cookies=api.cookies)
        response = client.post(call[0], json=call[1], headers={"X-Umseitig": "1"})
        results[name] = (response.status_code, response.json())

    one = threading.Thread(target=run, args=("first", first))
    two = threading.Thread(target=run, args=("second", second))
    one.start()
    assert locked.wait(10)
    two.start()
    started.set()
    one.join(30)
    two.join(30)
    return [results["first"], results["second"]]


def test_swap_races_discard(
    api: TestClient, db: Session, owner: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(db, owner, ["a", "b", "c"])
    swap = ("/api/v1/pairs/swap", body(db, "a"))
    discard = ("/api/v1/pairs/discard", act(db, "a"))
    first, second = race(api, monkeypatch, swap, discard)
    assert first[0] == 200
    assert second == (409, {"detail": "version_conflict"})
    assert photo_of(db, "a").deleted_at is None and photo_of(db, "a").version == 2


def test_two_discards_race(
    api: TestClient, db: Session, owner: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(db, owner, ["a", "b", "c"])
    discard = ("/api/v1/pairs/discard", act(db, "a"))
    first, second = race(api, monkeypatch, discard, discard)
    assert first[0] == 200
    assert second == (409, {"detail": "version_conflict"})
    assert photo_of_deleted(db).version == 2


def photo_of_deleted(db: Session) -> Photo:
    db.expire_all()
    return db.scalars(select(Photo).where(Photo.deleted_at.is_not(None))).one()


def test_two_shifts_race(
    api: TestClient, db: Session, owner: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(db, owner, ["s1", "s2", "s3", "s4", "s5"])
    shift = ("/api/v1/pairs/shift", act(db, "s2"))
    first, second = race(api, monkeypatch, shift, shift)
    assert first[0] == 200
    assert second == (409, {"detail": "version_conflict"})
    assert len(db.scalars(select(AlbumPhoto)).all()) == len(db.scalars(select(Photo)).all()) == 3


def ai_types(db: Session) -> list[str]:
    db.expire_all()
    return sorted(db.scalars(select(Job.type).where(Job.type.like("ai.%"))))


def test_swap_in_a_closed_session_reads_the_sides_as_what_they_now_are(
    api: TestClient, db: Session, owner: User
) -> None:
    session = seed(db, owner, ["a", "b"])
    assert db.get_one(ImportSession, session.id).state == "closed"
    add_reader(db)
    assert api.post("/api/v1/pairs/swap", json=body(db, "a")).status_code == 200
    assert ai_types(db) == ["ai.read_back", "ai.read_front"]


def test_attach_in_a_closed_session_reads_the_back(
    api: TestClient, db: Session, owner: User
) -> None:
    seed(db, owner, ["a", "b"])
    add_reader(db)
    assert api.post("/api/v1/pairs/no-back", json=body(db, "a")).status_code == 200
    assert ai_types(db) == ["ai.read_front"]
    attach = {**body(db, "a"), "side_id": str(side(db, "b").id)}
    assert api.post("/api/v1/pairs/attach", json=attach).status_code == 200
    assert ai_types(db) == ["ai.read_back", "ai.read_front"]


def rotation_origins(db: Session, name: str) -> dict[str, str]:
    db.expire_all()
    rows = db.scalars(select(FieldOrigin).where(FieldOrigin.photo_id == side(db, name).photo_id))
    return {row.field: row.origin for row in rows if row.field.endswith(".rotation")}


def test_swap_moves_the_rotation_origins_with_the_sides(
    api: TestClient, db: Session, owner: User
) -> None:
    seed(db, owner, ["a", "b", "c"])
    photo = photo_of(db, "a")
    set_origin(db, photo.id, "front.rotation", "manual", None)
    set_origin(db, photo.id, "back.rotation", "accepted", None)
    db.commit()

    assert api.post("/api/v1/pairs/swap", json=body(db, "a")).status_code == 200

    assert rotation_origins(db, "a") == {"front.rotation": "accepted", "back.rotation": "manual"}


def test_a_back_that_leaves_takes_its_rotation_origin_and_the_next_one_starts_clean(
    api: TestClient, db: Session, owner: User
) -> None:
    seed(db, owner, ["a", "b", "c"])
    set_origin(db, photo_of(db, "a").id, "back.rotation", "manual", None)
    db.commit()

    assert api.post("/api/v1/pairs/no-back", json=body(db, "a")).status_code == 200
    assert rotation_origins(db, "a") == {}

    attach = {**body(db, "a"), "side_id": str(side(db, "c").id)}
    assert api.post("/api/v1/pairs/attach", json=attach).status_code == 200
    assert rotation_origins(db, "a") == {}


def test_shift_keeps_the_rotation_origins_with_the_sides(
    api: TestClient, db: Session, owner: User
) -> None:
    seed(db, owner, ["s1", "s2", "s3", "s4", "s5"])  # photos s1+s2 and s3+s4, s5 waits as a back
    first, second = photo_of(db, "s1"), photo_of(db, "s3")
    set_origin(db, first.id, "front.rotation", "manual", None)
    set_origin(db, first.id, "back.rotation", "accepted", None)
    set_origin(db, second.id, "front.rotation", "merged", None)
    set_origin(db, second.id, "back.rotation", "manual", None)
    db.commit()

    assert api.post("/api/v1/pairs/shift", json=act(db, "s2")).status_code == 200

    # now s1 alone, s2+s3 and s4+s5: every side keeps what was decided about its rotation
    assert rotation_origins(db, "s1") == {"front.rotation": "manual"}
    assert rotation_origins(db, "s2") == {"front.rotation": "accepted", "back.rotation": "merged"}
    assert rotation_origins(db, "s4") == {"front.rotation": "manual"}
