import uuid
from collections.abc import Callable, Iterable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, insert, select
from sqlalchemy.orm import Session

from tests.test_albums import add_photo, assert_locked_before, statements
from umseitig.db import lock_rows
from umseitig.library import tags as library_tags
from umseitig.models import ChangeLog, Photo, PhotoTag, Tag


@pytest.fixture
def editor(login_as: Callable[[str], TestClient]) -> TestClient:
    return login_as("editor")


def test_create_and_list_with_counts(editor: TestClient, db: Session) -> None:
    oma = editor.post("/api/v1/tags", json={"name": " Oma "})
    assert oma.status_code == 201
    assert oma.json()["name"] == "Oma"
    zoo = editor.post("/api/v1/tags", json={"name": "zoo"}).json()
    photo, _ = add_photo(db)
    hidden, _ = add_photo(db, visible=False)
    trashed, _ = add_photo(db, deleted=True)
    for p in (photo, hidden, trashed):
        db.add(PhotoTag(photo_id=p.id, tag_id=uuid.UUID(oma.json()["id"])))
    db.commit()
    tags = editor.get("/api/v1/tags").json()
    assert [(t["name"], t["photo_count"]) for t in tags] == [("Oma", 1), ("zoo", 0)]
    assert tags[1]["id"] == zoo["id"]


def test_names_are_unique_ignoring_case(editor: TestClient) -> None:
    assert editor.post("/api/v1/tags", json={"name": "Strasse"}).status_code == 201
    for name in ("strasse", "  STRASSE ", "Straße"):
        response = editor.post("/api/v1/tags", json={"name": name})
        assert (response.status_code, response.json()["detail"]) == (409, "tag_exists")
    assert editor.post("/api/v1/tags", json={"name": "  "}).status_code == 422
    assert len(editor.get("/api/v1/tags").json()) == 1


def test_rename(editor: TestClient, db: Session) -> None:
    first = editor.post("/api/v1/tags", json={"name": "Alt"}).json()
    other = editor.post("/api/v1/tags", json={"name": "Anders"}).json()
    photo, _ = add_photo(db)
    db.add(PhotoTag(photo_id=photo.id, tag_id=uuid.UUID(first["id"])))
    db.commit()
    assert editor.patch(f"/api/v1/tags/{first['id']}", json={"name": "alt"}).json()["name"] == "alt"
    response = editor.patch(f"/api/v1/tags/{first['id']}", json={"name": "ANDERS"})
    assert (response.status_code, response.json()["detail"]) == (409, "tag_exists")
    assert editor.patch(f"/api/v1/tags/{uuid.uuid4()}", json={"name": "x"}).status_code == 404
    db.expire_all()
    assert db.get_one(Tag, uuid.UUID(first["id"])).name_key == "alt"
    assert db.get_one(Tag, uuid.UUID(other["id"])).name == "Anders"
    [change] = db.scalars(select(ChangeLog))
    assert (change.old_value, change.new_value) == (["Alt"], ["alt"])
    assert db.get_one(Photo, photo.id).version == 2


def test_rename_logs_and_bumps_every_tagged_photo(editor: TestClient, db: Session) -> None:
    anna = uuid.UUID(editor.post("/api/v1/tags", json={"name": "Anna"}).json()["id"])
    mid = uuid.UUID(editor.post("/api/v1/tags", json={"name": "Mid"}).json()["id"])
    both, _ = add_photo(db)
    trashed, _ = add_photo(db, deleted=True)
    outsider, _ = add_photo(db)
    db.add_all([PhotoTag(photo_id=both.id, tag_id=t) for t in (anna, mid)])
    db.add_all(
        [PhotoTag(photo_id=trashed.id, tag_id=anna), PhotoTag(photo_id=outsider.id, tag_id=mid)]
    )
    db.commit()
    assert editor.patch(f"/api/v1/tags/{anna}", json={"name": "Anna"}).status_code == 200
    assert editor.patch(f"/api/v1/tags/{anna}", json={"name": "Zed"}).status_code == 200
    db.expire_all()
    assert [p.version for p in (both, trashed, outsider)] == [2, 2, 1]
    changes = {
        c.photo_id: c for c in db.scalars(select(ChangeLog).where(ChangeLog.field == "tags"))
    }
    assert set(changes) == {both.id, trashed.id}
    assert (changes[both.id].old_value, changes[both.id].new_value) == (
        ["Anna", "Mid"],
        ["Mid", "Zed"],
    )
    assert (changes[trashed.id].old_value, changes[trashed.id].new_value) == (["Anna"], ["Zed"])
    assert changes[both.id].batch_id is not None
    assert changes[both.id].batch_id == changes[trashed.id].batch_id


def test_delete_locks_the_tag_row_before_reading_its_links(editor: TestClient, db: Session) -> None:
    tag = editor.post("/api/v1/tags", json={"name": "Weg"}).json()
    seen = statements(editor, "DELETE", f"/api/v1/tags/{tag['id']}")
    assert_locked_before(seen, "FROM tag ", "FROM photo_tag")
    # a lock that lets photo_tag inserts through, or a request attaching the tag and holding a
    # photo lock would deadlock with the one that wants that photo
    assert any("FROM tag " in s and s.rstrip().endswith("FOR NO KEY UPDATE") for s in seen)


def test_delete_removes_the_links_only(editor: TestClient, db: Session) -> None:
    tag = editor.post("/api/v1/tags", json={"name": "Weg"}).json()
    photo, _ = add_photo(db)
    db.add(PhotoTag(photo_id=photo.id, tag_id=uuid.UUID(tag["id"])))
    db.commit()
    assert editor.delete(f"/api/v1/tags/{tag['id']}").status_code == 204
    db.expire_all()
    assert db.scalars(select(Tag)).all() == []
    assert db.scalars(select(PhotoTag)).all() == []
    assert db.get(Photo, photo.id) is not None
    assert editor.delete(f"/api/v1/tags/{tag['id']}").status_code == 404


def test_viewer_reads_and_editor_writes(
    client: TestClient, login_as: Callable[[str], TestClient], db: Session
) -> None:
    tag = Tag(name="T", name_key="t")
    db.add(tag)
    db.commit()
    login_as("viewer")
    assert client.get("/api/v1/tags").status_code == 200
    assert client.post("/api/v1/tags", json={"name": "x"}).status_code == 403
    assert client.patch(f"/api/v1/tags/{tag.id}", json={"name": "x"}).status_code == 403
    assert client.delete(f"/api/v1/tags/{tag.id}").status_code == 403


def test_delete_logs_and_bumps_every_tagged_photo(editor: TestClient, db: Session) -> None:
    gone = uuid.UUID(editor.post("/api/v1/tags", json={"name": "Oma"}).json()["id"])
    stays = uuid.UUID(editor.post("/api/v1/tags", json={"name": "Zoo"}).json()["id"])
    both, _ = add_photo(db)
    trashed, _ = add_photo(db, deleted=True)
    outsider, _ = add_photo(db)
    db.add_all([PhotoTag(photo_id=both.id, tag_id=t) for t in (gone, stays)])
    db.add(PhotoTag(photo_id=trashed.id, tag_id=gone))
    db.add(PhotoTag(photo_id=outsider.id, tag_id=stays))
    db.commit()
    assert editor.delete(f"/api/v1/tags/{gone}").status_code == 204
    db.expire_all()
    assert [p.version for p in (both, trashed, outsider)] == [2, 2, 1]
    changes = {
        c.photo_id: c for c in db.scalars(select(ChangeLog).where(ChangeLog.field == "tags"))
    }
    assert set(changes) == {both.id, trashed.id}
    assert (changes[both.id].old_value, changes[both.id].new_value) == (["Oma", "Zoo"], ["Zoo"])
    assert (changes[trashed.id].old_value, changes[trashed.id].new_value) == (["Oma"], [])
    assert changes[both.id].batch_id is not None
    assert changes[both.id].batch_id == changes[trashed.id].batch_id


def test_delete_logs_a_photo_tagged_while_the_first_ones_were_locked(
    editor: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    tag = uuid.UUID(editor.post("/api/v1/tags", json={"name": "Oma"}).json()["id"])
    early, _ = add_photo(db)
    late, _ = add_photo(db)
    db.add(PhotoTag(photo_id=early.id, tag_id=tag))
    db.commit()
    real, calls = lock_rows, 0

    def tagged_meanwhile(session: Session, model: Any, ids: Iterable[uuid.UUID]) -> list[Any]:
        nonlocal calls
        found = real(session, model, ids)
        if not calls:
            session.execute(insert(PhotoTag).values(photo_id=late.id, tag_id=tag))
        calls += 1
        return found

    monkeypatch.setattr(library_tags, "lock_rows", tagged_meanwhile)
    assert editor.delete(f"/api/v1/tags/{tag}").status_code == 204
    db.expire_all()
    assert [p.version for p in (early, late)] == [2, 2]
    assert {c.photo_id for c in db.scalars(select(ChangeLog))} == {early.id, late.id}


def test_delete_of_a_tag_attached_meanwhile_is_a_conflict(editor: TestClient, db: Session) -> None:
    tag = uuid.UUID(editor.post("/api/v1/tags", json={"name": "Oma"}).json()["id"])
    photo, _ = add_photo(db)
    db.commit()

    attached = False

    def attach(session: Session, *_: object) -> None:
        nonlocal attached
        if not attached:
            attached = True
            session.execute(insert(PhotoTag).values(photo_id=photo.id, tag_id=tag))

    event.listen(Session, "before_flush", attach)
    try:
        response = editor.delete(f"/api/v1/tags/{tag}")
    finally:
        event.remove(Session, "before_flush", attach)
    assert (response.status_code, response.json()) == (409, {"detail": "tag_in_use_retry"})
    assert db.get(Tag, tag) is not None
