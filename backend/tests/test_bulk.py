import threading
import time
from collections.abc import Callable
from datetime import timedelta
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from tests.test_check import (
    LATER,
    PAUSE,
    T0,
    act,
    add_file,
    body,
    flag,
    photo_of,
    seed,
    side,
)
from umseitig.imports import check
from umseitig.imports.sessions import update_session, update_unsessioned
from umseitig.models import Album, ImportSession, Photo, PhotoSide, SourceFile, User

BULK = "/api/v1/pairs/bulk"
DISCARD_ALL = "/api/v1/loads/discard-all"
NINE = list("abcdefghi")  # pairs a-b c-d e-f g-h, and i waits as a back


@pytest.fixture
def api(client: TestClient, login_as: Callable[[str], TestClient]) -> TestClient:
    login_as("editor")
    client.headers["X-Umseitig"] = "1"
    return client


@pytest.fixture
def owner(make_user: Callable[..., User]) -> User:
    return make_user("editor", username="anna")


def waiting(db: Session, name: str) -> dict[str, Any]:
    return {"side_id": str(side(db, name).id)}


def bulk(api: TestClient, action: str, *items: dict[str, Any]) -> Any:
    return api.post(BULK, json={"action": action, "items": list(items)})


def state_of(db: Session, session: ImportSession) -> str:
    db.expire_all()
    return db.get_one(ImportSession, session.id).state


def two_loads(db: Session, owner: User) -> ImportSession:
    """Load 1: a-b and a waiting c. Load 2: x-y."""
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
    for name, seconds in (("a", 0), ("b", 1), ("c", 2), ("x", 300), ("y", 301)):
        add_file(db, session, name, T0 + timedelta(seconds=seconds))
    db.commit()
    update_session(db, session.id, LATER, PAUSE)
    db.commit()
    return session


def test_discard_pairs_and_a_waiting_back(api: TestClient, db: Session, owner: User) -> None:
    session = seed(db, owner, NINE)
    assert state_of(db, session) == "checking"
    items = [body(db, n) for n in "ace"] + [waiting(db, "i")]
    photos = [photo_of(db, n) for n in "ace"]
    response = bulk(api, "discard", *items)
    assert (response.status_code, response.json()) == (200, {"changed": 4})
    for name in "abcdefi":
        one = side(db, name)
        assert one.discarded_at is not None and one.photo_id is None, name
    for photo in photos:
        db.refresh(photo)
        assert photo.deleted_at is not None and photo.version == 2
    assert side(db, "g").photo_id is not None and side(db, "g").discarded_at is None
    assert photo_of(db, "g").deleted_at is None and photo_of(db, "g").version == 1
    assert state_of(db, session) == "closed"
    assert photo_of(db, "g").visible is True


def test_one_stale_version_changes_nothing(api: TestClient, db: Session, owner: User) -> None:
    session = seed(db, owner, NINE)
    items = [body(db, n) for n in "aceg"]
    api.post("/api/v1/pairs/swap", json=items[2])  # e-f changed since the client looked
    response = bulk(api, "discard", *items)
    assert (response.status_code, response.json()) == (409, {"detail": "version_conflict"})
    assert all(side(db, n).discarded_at is None for n in NINE)
    assert all(photo_of(db, n).deleted_at is None for n in "aceg")
    assert [photo_of(db, n).version for n in "acg"] == [1, 1, 1]
    assert state_of(db, session) == "checking"


def test_a_pair_discarded_meanwhile_is_a_conflict(
    api: TestClient, db: Session, owner: User
) -> None:
    seed(db, owner, NINE)
    mine = body(db, "a")
    assert api.post("/api/v1/pairs/discard", json=act(db, "a")).status_code == 200
    response = bulk(api, "discard", mine, body(db, "c"))
    assert (response.status_code, response.json()) == (409, {"detail": "version_conflict"})
    assert side(db, "c").discarded_at is None


def test_an_open_load_is_refused(api: TestClient, db: Session, owner: User) -> None:
    seed(db, owner, ["a", "b", "c"], at=T0 + timedelta(seconds=5), state="active")
    request = body(db, "a")
    for action in ("discard", "no_back", "looks_right"):
        response = bulk(api, action, request, waiting(db, "c"))
        assert (response.status_code, response.json()) == (409, {"detail": "load_open"}), action
    assert photo_of(db, "a").version == request["version"]


def test_no_back_for_pairs_with_and_without_a_back(
    api: TestClient, db: Session, owner: User
) -> None:
    seed(db, owner, list("abcde"))  # a-b, c-d, and e waits
    assert api.post("/api/v1/pairs/no-back", json=body(db, "c")).status_code == 200
    response = bulk(api, "no_back", body(db, "a"), body(db, "c"))
    assert (response.status_code, response.json()) == (200, {"changed": 1})
    assert side(db, "b").kind == "back" and side(db, "b").photo_id is None
    assert side(db, "a").photo_id is not None
    assert photo_of(db, "a").version == 2
    assert photo_of(db, "c").version == 2  # untouched by the bulk call


def test_looks_right_closes_a_session_with_only_flag_warnings(
    api: TestClient, db: Session, owner: User
) -> None:
    session = seed(db, owner, list("abcdef"))
    assert state_of(db, session) == "closed"
    flag(db, "a", "blank")
    flag(db, "d", "photo")
    db.get_one(ImportSession, session.id).state = "checking"
    db.commit()
    response = bulk(api, "looks_right", body(db, "a"), body(db, "c"), body(db, "e"))
    assert (response.status_code, response.json()) == (200, {"changed": 2})
    assert side(db, "a").is_blank is False and side(db, "d").looks_like_photo is False
    assert [photo_of(db, n).version for n in "ace"] == [2, 2, 1]
    assert state_of(db, session) == "closed"


def test_looks_right_for_a_waiting_back(api: TestClient, db: Session, owner: User) -> None:
    session = seed(db, owner, list("abc"))
    flag(db, "c", "photo")
    assert bulk(api, "looks_right", waiting(db, "c")).json() == {"changed": 1}
    assert side(db, "c").looks_like_photo is False
    assert state_of(db, session) == "checking"  # c still waits for a front


def test_unknown_and_unfitting_items(api: TestClient, db: Session, owner: User) -> None:
    seed(db, owner, list("abc"))
    missing = str(UUID(int=1))
    for item in ({"photo_id": missing, "version": 1}, {"side_id": missing}):
        response = bulk(api, "discard", body(db, "a"), item)
        assert (response.status_code, response.json()) == (404, {"detail": "not_found"})
    response = bulk(api, "discard", body(db, "a"), waiting(db, "b"))  # b is a paired back
    assert (response.status_code, response.json()) == (409, {"detail": "not_applicable"})
    assert side(db, "a").discarded_at is None


def test_item_shape_and_size(api: TestClient, db: Session, owner: User) -> None:
    one = {"photo_id": str(UUID(int=1)), "version": 1}
    both = {**one, "side_id": str(UUID(int=2))}
    cases = [
        {"action": "discard", "items": []},
        {"action": "discard", "items": [one] * 1001},
        {"action": "discard", "items": [both]},
        {"action": "discard", "items": [{"photo_id": str(UUID(int=1))}]},
        {"action": "swap", "items": [one]},
    ]
    for case in cases:
        assert api.post(BULK, json=case).status_code == 422, case
    assert api.post(BULK, json={"action": "discard", "items": [one] * 1000}).status_code == 404


def test_files_without_a_session(api: TestClient, db: Session, owner: User) -> None:
    add_file(db, None, "three", T0, pages=3)
    add_file(db, None, "single", T0)
    db.commit()
    for file in db.scalars(select(SourceFile)).all():
        update_unsessioned(db, file.id, LATER)
    db.commit()
    (back,) = api.get("/api/v1/import/check").json()["unsessioned"]["waiting_backs"]
    single = body(db, "single")
    response = bulk(api, "discard", single, {"side_id": back["id"]})
    assert (response.status_code, response.json()) == (200, {"changed": 2})
    db.expire_all()
    assert db.get_one(Photo, UUID(single["photo_id"])).deleted_at is not None
    assert db.scalars(select(Photo).where(Photo.deleted_at.is_(None))).all()  # "three" stays
    assert api.get("/api/v1/import/check").json()["unsessioned"]["waiting_backs"] == []


def run_together(
    api: TestClient, engine: Engine, calls: list[tuple[str, dict[str, Any]]], also: UUID
) -> list[int]:
    codes: dict[int, int] = {}

    def post(n: int) -> None:
        client = TestClient(api.app, base_url="https://testserver", cookies=api.cookies)
        response = client.post(calls[n][0], json=calls[n][1], headers={"X-Umseitig": "1"})
        codes[n] = response.status_code

    def pairing_run() -> None:
        with Session(engine) as other:
            update_session(other, also, LATER, PAUSE)
            other.commit()
        codes[2] = 200

    threads = [threading.Thread(target=post, args=(n,)) for n in (0, 1)]
    threads.append(threading.Thread(target=pairing_run))
    for thread in threads:
        thread.start()
        time.sleep(0.1)
    for thread in threads:
        thread.join(30)
    return [codes[n] for n in sorted(codes)]


def record_locks(monkeypatch: pytest.MonkeyPatch) -> dict[int, list[UUID]]:
    """Notes per request thread which rows it locks, and holds each lock for a moment."""
    taken: dict[int, list[UUID]] = {}

    def hook(name: str) -> None:
        real = getattr(check, name)

        def hooked(db: Session, row_id: UUID) -> Any:
            found = real(db, row_id)
            taken.setdefault(threading.get_ident(), []).append(row_id)
            time.sleep(0.3)  # long enough for the other request to want the next row
            return found

        monkeypatch.setattr(check, name, hooked)

    hook("_lock_session")
    hook("_lock_file")
    return taken


def test_sessions_are_locked_in_id_order(
    api: TestClient,
    db: Session,
    engine: Engine,
    owner: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = seed(db, owner, [f"a{n}" for n in range(5)])
    second = seed(db, owner, [f"b{n}" for n in range(5)])
    calls = [
        (BULK, {"action": "discard", "items": [body(db, "a0"), body(db, "b0")]}),
        (BULK, {"action": "discard", "items": [body(db, "b2"), body(db, "a2")]}),
    ]
    taken = record_locks(monkeypatch)
    codes = run_together(api, engine, calls, first.id)
    assert codes == [200, 200, 200]
    assert len(taken) == 2
    for order in taken.values():
        assert order == sorted([first.id, second.id])
    db.expire_all()
    assert all(side(db, n).discarded_at is not None for n in ("a0", "a1", "b0", "b1", "a2", "b3"))
    assert side(db, "a4").discarded_at is None and side(db, "b4").discarded_at is None


def test_sessions_and_loose_files_are_locked_in_one_order(
    api: TestClient,
    db: Session,
    engine: Engine,
    owner: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = seed(db, owner, [f"a{n}" for n in range(5)])
    seed(db, owner, [f"b{n}" for n in range(5)])
    for name in ("u1", "u2", "u3", "u4"):
        add_file(db, None, name, T0)
    db.commit()
    for file in db.scalars(select(SourceFile).where(SourceFile.session_id.is_(None))).all():
        update_unsessioned(db, file.id, LATER)
    db.commit()
    calls = [
        (BULK, {"action": "discard", "items": [body(db, n) for n in ("a0", "u1", "b0", "u2")]}),
        (BULK, {"action": "discard", "items": [body(db, n) for n in ("u4", "b2", "u3", "a2")]}),
    ]
    taken = record_locks(monkeypatch)
    assert run_together(api, engine, calls, first.id) == [200, 200, 200]
    assert len(taken) == 2
    for order in taken.values():
        assert len(order) == 4 and order == sorted(order)
    db.expire_all()
    names = ("a0", "a1", "b0", "b1", "a2", "b3", "u1", "u2", "u3", "u4")
    assert all(side(db, n).discarded_at is not None for n in names)


def test_discard_all_of_a_load(api: TestClient, db: Session, owner: User) -> None:
    session = two_loads(db, owner)
    response = api.post(DISCARD_ALL, json={"session_id": str(session.id), "number": 1})
    assert response.status_code == 200
    assert response.json()["id"] == str(session.id)
    assert all(side(db, n).discarded_at is not None for n in "abc")
    assert all(side(db, n).discarded_at is None for n in "xy")
    assert photo_of(db, "x").deleted_at is None
    assert state_of(db, session) == "closed"
    assert [len(load["pairs"]) for load in response.json()["loads"]] == [0, 1]


def test_discard_all_of_a_session(api: TestClient, db: Session, owner: User) -> None:
    session = two_loads(db, owner)
    photos = [photo_of(db, n) for n in "ax"]
    response = api.post(DISCARD_ALL, json={"session_id": str(session.id)})
    assert response.status_code == 200
    assert all(side(db, n).discarded_at is not None for n in "abcxy")
    for photo in photos:
        db.refresh(photo)
        assert photo.deleted_at is not None and photo.version == 2
    assert response.json()["state"] == "closed"


def test_discard_all_keeps_the_envelope(api: TestClient, db: Session, owner: User) -> None:
    album = Album(name="with envelope")
    db.add(album)
    db.flush()
    session = ImportSession(
        user_id=owner.id,
        album_id=album.id,
        kind="folder",
        pairing_mode="scan_order",
        expects_envelope=True,
        state="stopping",
    )
    db.add(session)
    db.flush()
    for n, name in enumerate(["0env", "a", "b", "c"]):
        add_file(db, session, name, T0 + timedelta(seconds=n))
    db.commit()
    update_session(db, session.id, LATER, PAUSE)
    db.commit()
    envelope = side(db, "0env")
    assert envelope.kind == "envelope"
    assert db.get_one(Album, album.id).envelope_side_id == envelope.id

    response = api.post(DISCARD_ALL, json={"session_id": str(session.id)})
    assert response.status_code == 200
    assert all(side(db, n).discarded_at is not None for n in "abc")
    assert envelope.discarded_at is None and side(db, "0env").kind == "envelope"
    assert db.get_one(Album, album.id).envelope_side_id == envelope.id
    assert [s["file_name"] for s in response.json()["envelope"]] == ["0env"]
    assert response.json()["state"] == "closed"


def add_back(db: Session, session: ImportSession, name: str, photo: Photo | None) -> None:
    """A file added as a back in load 1: the back of `photo`, or a waiting back."""
    file = add_file(db, session, name, T0 + timedelta(seconds=1))
    file.load_number, file.added_back = 1, True
    db.flush()
    (one,) = db.scalars(select(PhotoSide).where(PhotoSide.source_file_id == file.id)).all()
    one.kind, one.photo_id = "back", photo.id if photo else None
    db.commit()


def with_added_backs(api: TestClient, db: Session, owner: User) -> ImportSession:
    """a has the added back "extra" (b waits), "lone" waits too, c-d is a plain pair."""
    session = seed(db, owner, list("abcd"))
    assert api.post("/api/v1/pairs/no-back", json=body(db, "a")).status_code == 200
    add_back(db, session, "extra", photo_of(db, "a"))
    add_back(db, session, "lone", None)
    return session


def test_added_backs_go_with_their_pair(api: TestClient, db: Session, owner: User) -> None:
    with_added_backs(api, db, owner)
    response = bulk(api, "discard", body(db, "a"), waiting(db, "lone"))
    assert (response.status_code, response.json()) == (200, {"changed": 2})
    assert all(side(db, n).discarded_at is not None for n in ("a", "extra", "lone"))
    assert all(side(db, n).discarded_at is None for n in "bcd")  # b still waits


def test_discard_all_takes_added_backs(api: TestClient, db: Session, owner: User) -> None:
    session = with_added_backs(api, db, owner)
    response = api.post(DISCARD_ALL, json={"session_id": str(session.id), "number": 1})
    assert response.status_code == 200
    assert all(side(db, n).discarded_at is not None for n in ("a", "b", "c", "d", "extra", "lone"))
    assert all(p.deleted_at is not None for p in db.scalars(select(Photo)))


def test_identical_duplicates_count_once(api: TestClient, db: Session, owner: User) -> None:
    seed(db, owner, NINE)
    one = body(db, "a")
    response = bulk(api, "discard", one, body(db, "c"), one)
    assert (response.status_code, response.json()) == (200, {"changed": 2})
    assert photo_of_deleted_versions(db) == [2, 2]


def photo_of_deleted_versions(db: Session) -> list[int]:
    db.expire_all()
    return [p.version for p in db.scalars(select(Photo).where(Photo.deleted_at.is_not(None)))]


def test_duplicates_with_different_versions_are_stale(
    api: TestClient, db: Session, owner: User
) -> None:
    seed(db, owner, NINE)
    one = body(db, "a")
    stale = {**one, "version": one["version"] - 1}
    for items in ([one, body(db, "c"), stale], [stale, one]):
        response = bulk(api, "discard", *items)
        assert (response.status_code, response.json()) == (409, {"detail": "version_conflict"})
    assert all(side(db, n).discarded_at is None for n in NINE)
    assert photo_of(db, "a").version == one["version"]


def test_an_item_that_does_not_fit_is_decided_under_the_lock(
    api: TestClient, db: Session, owner: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = seed(db, owner, list("abc"))
    taken = record_locks(monkeypatch)
    response = bulk(api, "discard", waiting(db, "b"))  # b is a paired back
    assert (response.status_code, response.json()) == (409, {"detail": "not_applicable"})
    assert list(taken.values()) == [[session.id]]


def test_discard_all_refusals(api: TestClient, db: Session, owner: User) -> None:
    session = seed(db, owner, ["a", "b", "c"], at=T0 + timedelta(seconds=5), state="active")
    for number in (1, None):
        response = api.post(DISCARD_ALL, json={"session_id": str(session.id), "number": number})
        assert (response.status_code, response.json()) == (409, {"detail": "load_open"})
    assert side(db, "a").discarded_at is None
    for request in (
        {"session_id": str(UUID(int=1))},
        {"session_id": str(session.id), "number": 7},
    ):
        assert api.post(DISCARD_ALL, json=request).status_code == 404


UNKNOWN = str(UUID(int=1))
BULK_CALLS = [
    (BULK, {"action": "discard", "items": [{"photo_id": UNKNOWN, "version": 1}]}),
    (DISCARD_ALL, {"session_id": UNKNOWN}),
]


@pytest.mark.parametrize(("path", "payload"), BULK_CALLS)
@pytest.mark.parametrize("actor", ["anonymous", "viewer", "editor"])
def test_bulk_roles(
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
