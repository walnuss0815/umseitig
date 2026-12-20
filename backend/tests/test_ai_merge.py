from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from tests.test_ai_model import origins, reading, suggestion
from tests.test_duplicates import back_of, merge, restore, two
from tests.test_photos_api import day
from umseitig.ai.origin import set_origin
from umseitig.config import Settings
from umseitig.imports.sessions import delete_photos
from umseitig.library import trash
from umseitig.models import FieldOrigin, Job, Photo, PhotoSide, Reading, Suggestion
from umseitig.models import now as utcnow


@pytest.fixture
def api(client: TestClient, login_as: Callable[[str], TestClient]) -> TestClient:
    return login_as("editor")


def origin_of(db: Session, photo: Photo, field: str) -> str | None:
    row = origins(db, photo).get(field)
    return row.origin if row else None


def test_values_the_keeper_takes_are_merged(api: TestClient, db: Session) -> None:
    keep, lose = two(
        db, {"caption": "mine"}, {"caption": "theirs", "back_text": "text", "date": day(1970)}
    )
    set_origin(db, keep.id, "caption", "auto", None)
    db.commit()

    assert merge(api, db, keep, lose, {"caption": "other"}).status_code == 200

    assert origin_of(db, keep, "caption") == "merged"
    assert origin_of(db, keep, "back_text") == "merged"
    assert origin_of(db, keep, "date") == "merged"
    assert origin_of(db, keep, "place") is None


def test_values_the_keeper_keeps_keep_their_origin(api: TestClient, db: Session) -> None:
    keep, lose = two(db, {"caption": "mine"}, {"caption": "theirs", "back_text": "text"})
    set_origin(db, keep.id, "caption", "auto", None)
    db.commit()

    assert merge(api, db, keep, lose, {"caption": "keep"}).status_code == 200

    assert origin_of(db, keep, "caption") == "auto"
    assert origin_of(db, keep, "back_text") == "merged"


def test_a_taken_value_decides_the_open_suggestions_of_its_field(
    api: TestClient, db: Session
) -> None:
    keep, lose = two(db, {}, {"caption": "theirs"})
    other = suggestion(photo_id=keep.id, field="back_text", value_key="b")
    open_ = suggestion(photo_id=keep.id, field="caption", value_key="c")
    db.add_all([open_, other])
    db.commit()

    assert merge(api, db, keep, lose).status_code == 200

    db.expire_all()
    assert db.get_one(Suggestion, open_.id).state == "ignored"
    assert db.get_one(Suggestion, other.id).state == "open"


def test_a_merge_queues_the_suggestions_of_the_keeper(api: TestClient, db: Session) -> None:
    keep, lose = two(db, {}, {"caption": "theirs"})

    assert merge(api, db, keep, lose).status_code == 200

    payloads = [j.payload for j in db.scalars(select(Job).where(Job.type == "suggest.photo"))]
    assert payloads == [{"photo_id": str(keep.id)}]


def test_the_undo_gives_back_manual_values_and_empties_what_was_taken(
    api: TestClient, db: Session
) -> None:
    keep, lose = two(db, {"caption": "mine"}, {"caption": "theirs", "back_text": "text"})
    set_origin(db, keep.id, "caption", "auto", None)
    db.commit()
    assert merge(api, db, keep, lose, {"caption": "other"}).status_code == 200

    assert restore(api, lose).status_code == 200

    assert origin_of(db, keep, "caption") == "manual"  # the old value has no known origin any more
    assert origin_of(db, keep, "back_text") is None  # empty again
    queued = [j.payload for j in db.scalars(select(Job).where(Job.type == "suggest.photo"))]
    assert {"photo_id": str(lose.id)} in queued


def test_a_moved_back_takes_its_rotation_origin_and_suggestions(
    api: TestClient, db: Session
) -> None:
    keep, lose = two(db, {}, {"back": True})
    back = back_of(db, lose)
    assert back is not None
    set_origin(db, lose.id, "back.rotation", "manual", None)
    found = suggestion(photo_id=lose.id, side_id=back.id, field="back_text", value_key="t")
    db.add_all([found, reading(back)])
    db.commit()

    assert merge(api, db, keep, lose).status_code == 200

    assert origin_of(db, keep, "back.rotation") == "manual"
    assert origin_of(db, lose, "back.rotation") is None
    assert db.get_one(Suggestion, found.id).photo_id == keep.id

    assert restore(api, lose).status_code == 200

    assert origin_of(db, keep, "back.rotation") is None
    assert origin_of(db, lose, "back.rotation") == "manual"
    db.expire_all()
    assert db.get_one(Suggestion, found.id).photo_id == lose.id


def test_exchanged_backs_swap_their_rotation_origins(api: TestClient, db: Session) -> None:
    keep, lose = two(db, {"back": True}, {"back": True})
    set_origin(db, keep.id, "back.rotation", "manual", None)
    set_origin(db, lose.id, "back.rotation", "accepted", None)
    db.commit()

    assert merge(api, db, keep, lose, {"back": "other"}).status_code == 200

    assert origin_of(db, keep, "back.rotation") == "accepted"
    assert origin_of(db, lose, "back.rotation") == "manual"

    assert restore(api, lose).status_code == 200

    assert origin_of(db, keep, "back.rotation") == "manual"
    assert origin_of(db, lose, "back.rotation") == "accepted"


def test_purging_the_merged_photo_deletes_the_ai_rows_before_the_photo(
    api: TestClient, db: Session, settings: Settings
) -> None:
    keep, lose = two(db, {}, {"caption": "theirs", "back": True})
    lose_front = db.scalars(
        select(PhotoSide).where(PhotoSide.photo_id == lose.id, PhotoSide.kind == "front")
    ).one()
    stays = suggestion(photo_id=lose.id, side_id=lose_front.id, field="caption", value_key="x")
    db.add_all([stays, reading(lose_front)])
    db.flush()
    db.add(FieldOrigin(photo_id=lose.id, field="date", origin="accepted", suggestion_id=stays.id))
    db.commit()
    assert merge(api, db, keep, lose).status_code == 200

    assert trash.purge(db, settings.data_dir, utcnow(), [lose.id]) is None

    db.expire_all()
    assert db.get(Photo, lose.id) is None
    assert db.scalars(select(Reading)).all() == []
    assert db.scalars(select(Suggestion)).all() == []
    assert {o.photo_id for o in db.scalars(select(FieldOrigin))} == {keep.id}


def test_deleting_photos_deletes_their_ai_rows_first(db: Session) -> None:
    keep, lose = two(db, {}, {})
    found = suggestion(photo_id=lose.id)
    db.add(found)
    db.flush()
    db.add(
        FieldOrigin(photo_id=lose.id, field="caption", origin="accepted", suggestion_id=found.id)
    )
    set_origin(db, keep.id, "caption", "manual", None)
    db.execute(delete(PhotoSide).where(PhotoSide.photo_id == lose.id))
    db.commit()

    delete_photos(db, [lose.id])
    db.commit()

    assert db.get(Photo, lose.id) is None
    assert db.scalars(select(Suggestion)).all() == []
    assert [o.photo_id for o in db.scalars(select(FieldOrigin))] == [keep.id]
