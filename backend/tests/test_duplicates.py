import uuid
from collections.abc import Callable
from typing import Any, cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tests.test_photos_api import day, seed
from tests.test_trash import first_lock
from umseitig.analysis.pairs import Candidate, delete_pairs, store
from umseitig.library import duplicates as library_duplicates
from umseitig.library import photos as library_photos
from umseitig.library.history import TEXT_FIELDS, field_value
from umseitig.models import (
    Album,
    AlbumPhoto,
    ChangeLog,
    DuplicatePair,
    Photo,
    PhotoSide,
    Tag,
    User,
)
from umseitig.models import now as utcnow

SAMPLES: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {
    "own_description": ({"own_description": "one"}, {"own_description": "two"}),
    "back_text": ({"back_text": "one"}, {"back_text": "two"}),
    "back_names": ({"back_names": "one"}, {"back_names": "two"}),
    "caption": ({"caption": "one"}, {"caption": "two"}),
    "date": (
        {"date": day(1970), "date_text": "14.6.1970"},
        {"date": day(1980), "date_text": "14.6.1980"},
    ),
    "place": (
        {"place_name": "Ulm", "latitude": 48.4, "longitude": 9.99},
        {"place_name": "Bonn", "latitude": 50.7, "longitude": 7.1},
    ),
}
FIELDS = list(SAMPLES)


@pytest.fixture
def api(client: TestClient, login_as: Callable[[str], TestClient]) -> TestClient:
    return login_as("editor")


def pair_of(db: Session, x: Photo, y: Photo, **fields: Any) -> DuplicatePair:
    a, b = sorted((x.id, y.id))
    pair = DuplicatePair(photo_a=a, photo_b=b, kind="similar", distance=3, **fields)
    db.add(pair)
    db.commit()
    return pair


def versions(db: Session, x: Photo, y: Photo) -> dict[str, int]:
    db.expire_all()
    return {"a": db.get_one(Photo, x.id).version, "b": db.get_one(Photo, y.id).version}


def merge(
    api: TestClient,
    db: Session,
    keep: Photo,
    other: Photo,
    choices: dict[str, str] | None = None,
    **body: Any,
) -> Any:
    """Merges as the frontend does: the lower id is `a`."""
    a, b = sorted((keep, other), key=lambda p: p.id)
    sent = {
        "keep": str(keep.id),
        "versions": versions(db, a, b),
        "choices": choices or {},
    } | body
    return api.post(f"/api/v1/duplicates/{a.id}/{b.id}/merge", json=sent)


def two(db: Session, keeper: dict[str, Any], other: dict[str, Any]) -> tuple[Photo, Photo]:
    """A keeper and another photo that is the keeper's duplicate, with the pair in place."""
    keep, lose = seed(db, **keeper), seed(db, **other)
    pair_of(db, keep, lose)
    return keep, lose


def snapshot(db: Session, photo: Photo) -> dict[str, Any]:
    db.expire_all()
    row = db.get_one(Photo, photo.id)
    fields = {f: field_value(row, f) for f in (*TEXT_FIELDS, "date", "place", "tags", "albums")}
    sides = db.execute(select(PhotoSide.kind, PhotoSide.id).where(PhotoSide.photo_id == row.id))
    return {**fields, "sides": {kind: str(i) for kind, i in sides}, "trashed": row.deleted_at}


def state_of(db: Session, x: Photo, y: Photo) -> DuplicatePair:
    db.expire_all()
    a, b = sorted((x.id, y.id))
    return db.get_one(DuplicatePair, (a, b))


def album_with(db: Session, name: str, *photos: Photo) -> Album:
    album = Album(name=name)
    db.add(album)
    db.flush()
    for position, photo in enumerate(photos):
        db.add(AlbumPhoto(album_id=album.id, photo_id=photo.id, position=position))
    db.commit()
    return album


def tag_photo(db: Session, photo: Photo, *names: str) -> None:
    for name in names:
        tag = db.scalar(select(Tag).where(Tag.name_key == name)) or Tag(name=name, name_key=name)
        photo.tags.append(tag)
    db.commit()


def back_of(db: Session, photo: Photo) -> PhotoSide | None:
    return db.scalar(
        select(PhotoSide).where(PhotoSide.photo_id == photo.id, PhotoSide.kind == "back")
    )


def back_id(db: Session, photo: Photo) -> uuid.UUID | None:
    db.expire_all()
    back = back_of(db, photo)
    return back.id if back else None


# --- merge rules -----------------------------------------------------------------------------


@pytest.mark.parametrize("field", FIELDS)
def test_empty_field_of_the_keeper_is_taken_from_the_other(
    api: TestClient, db: Session, field: str
) -> None:
    keep, lose = two(db, {}, SAMPLES[field][0])
    before = snapshot(db, lose)

    response = merge(api, db, keep, lose)

    assert response.status_code == 200, response.text
    after = snapshot(db, keep)
    assert after[field] == before[field]
    assert after[field] != snapshot(db, seed(db))[field]  # it is a real value


@pytest.mark.parametrize("field", FIELDS)
def test_filled_field_of_the_keeper_stays_when_the_other_is_empty(
    api: TestClient, db: Session, field: str
) -> None:
    keep, lose = two(db, SAMPLES[field][0], {})
    before = snapshot(db, keep)

    assert merge(api, db, keep, lose).status_code == 200

    assert snapshot(db, keep)[field] == before[field]


@pytest.mark.parametrize("field", FIELDS)
def test_equal_values_need_no_choice(api: TestClient, db: Session, field: str) -> None:
    keep, lose = two(db, SAMPLES[field][0], SAMPLES[field][0])

    assert merge(api, db, keep, lose).status_code == 200


@pytest.mark.parametrize("field", FIELDS)
def test_both_filled_asks_for_a_choice_and_changes_nothing(
    api: TestClient, db: Session, field: str
) -> None:
    keep, lose = two(db, SAMPLES[field][0], SAMPLES[field][1])
    before = (snapshot(db, keep), snapshot(db, lose), versions(db, keep, lose))

    response = merge(api, db, keep, lose)

    assert response.status_code == 422
    assert response.json() == {"detail": "choice_required", "fields": [field]}
    assert (snapshot(db, keep), snapshot(db, lose), versions(db, keep, lose)) == before
    assert state_of(db, keep, lose).state == "open"
    assert db.scalars(select(ChangeLog)).all() == []


@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize("choice", ["keep", "other"])
def test_a_choice_decides_between_two_filled_fields(
    api: TestClient, db: Session, field: str, choice: str
) -> None:
    keep, lose = two(db, SAMPLES[field][0], SAMPLES[field][1])
    mine, theirs = snapshot(db, keep)[field], snapshot(db, lose)[field]

    assert merge(api, db, keep, lose, {field: choice}).status_code == 200

    assert snapshot(db, keep)[field] == (mine if choice == "keep" else theirs)


def test_all_missing_choices_are_listed_together(api: TestClient, db: Session) -> None:
    keeper = {"caption": "k", "own_description": "k", "place_name": "Ulm", "back": True}
    other = {"caption": "o", "own_description": "o", "place_name": "Bonn", "back": True}
    keep, lose = two(
        db,
        keeper | {"latitude": 1.0, "longitude": 2.0},
        other | {"latitude": 3.0, "longitude": 4.0},
    )

    response = merge(api, db, keep, lose, {"caption": "other"})

    assert response.status_code == 422
    assert response.json()["fields"] == ["back", "own_description", "place"]


def test_choices_for_fields_that_need_none_are_ignored(api: TestClient, db: Session) -> None:
    keep, lose = two(db, {"caption": "k"}, {"own_description": "o"})

    response = merge(api, db, keep, lose, {"caption": "other", "back": "other"})

    assert response.status_code == 200
    after = snapshot(db, keep)
    assert (after["caption"], after["own_description"]) == ("k", "o")


def test_unknown_choice_field_or_value_is_refused(api: TestClient, db: Session) -> None:
    keep, lose = two(db, {}, {})

    assert merge(api, db, keep, lose, {"tags": "keep"}).status_code == 422
    assert merge(api, db, keep, lose, {"caption": "both"}).status_code == 422


def test_tags_are_united(api: TestClient, db: Session) -> None:
    keep, lose = two(db, {}, {})
    tag_photo(db, keep, "beach", "family")
    tag_photo(db, lose, "family", "summer")

    assert merge(api, db, keep, lose).status_code == 200

    assert snapshot(db, keep)["tags"] == ["beach", "family", "summer"]
    assert snapshot(db, lose)["tags"] == ["family", "summer"]  # the other keeps its own


def test_albums_are_united_and_appended(api: TestClient, db: Session) -> None:
    keep, lose = two(db, {}, {})
    shared = album_with(db, "shared", keep, lose)
    only_other = album_with(db, "other", seed(db), lose)
    only_keeper = album_with(db, "keeper", keep)

    assert merge(api, db, keep, lose).status_code == 200

    assert snapshot(db, keep)["albums"] == sorted(
        str(a.id) for a in (shared, only_other, only_keeper)
    )
    joined = db.scalar(
        select(AlbumPhoto.position).where(
            AlbumPhoto.album_id == only_other.id, AlbumPhoto.photo_id == keep.id
        )
    )
    assert joined == 2  # after the photo that was there and the one that was added to it first
    assert len(snapshot(db, lose)["albums"]) == 2  # the other stays a member too


def test_the_back_of_the_other_moves_to_a_keeper_without_one(api: TestClient, db: Session) -> None:
    keep, lose = two(db, {}, {"back": True})
    moved = back_of(db, lose)
    assert moved is not None
    moved_id = moved.id

    assert merge(api, db, keep, lose).status_code == 200

    assert back_id(db, keep) == moved_id
    assert back_id(db, lose) is None
    db.expire_all()
    pair = state_of(db, keep, lose)
    assert (pair.merged_back_side_id, pair.merged_displaced_back_side_id) == (moved_id, None)


def test_the_back_of_the_keeper_stays_when_the_other_has_none(api: TestClient, db: Session) -> None:
    keep, lose = two(db, {"back": True}, {})
    mine = back_of(db, keep)
    assert mine is not None
    mine_id = mine.id

    assert merge(api, db, keep, lose).status_code == 200

    assert back_id(db, keep) == mine_id
    db.expire_all()
    pair = state_of(db, keep, lose)
    assert (pair.merged_back_side_id, pair.merged_displaced_back_side_id) == (None, None)


@pytest.mark.parametrize("choice", ["keep", "other"])
def test_two_backs_need_a_choice_and_the_loser_stays_with_the_other(
    api: TestClient, db: Session, choice: str
) -> None:
    keep, lose = two(db, {"back": True}, {"back": True})
    mine, theirs = back_of(db, keep), back_of(db, lose)
    assert mine is not None and theirs is not None
    mine_id, their_id = mine.id, theirs.id
    assert merge(api, db, keep, lose).json() == {"detail": "choice_required", "fields": ["back"]}

    assert merge(api, db, keep, lose, {"back": choice}).status_code == 200

    stays, goes = (mine_id, their_id) if choice == "keep" else (their_id, mine_id)
    assert (back_id(db, keep), back_id(db, lose)) == (stays, goes)
    pair = state_of(db, keep, lose)
    if choice == "other":  # recorded for the undo
        assert (pair.merged_back_side_id, pair.merged_displaced_back_side_id) == (their_id, mine_id)
    else:
        assert (pair.merged_back_side_id, pair.merged_displaced_back_side_id) == (None, None)


def test_the_merge_is_one_batch_and_trashes_the_other(api: TestClient, db: Session) -> None:
    keep, lose = two(db, {"caption": "k"}, {"own_description": "o", "date": day(1970)})
    tag_photo(db, lose, "beach")
    before = versions(db, keep, lose)

    response = merge(api, db, keep, lose)

    assert response.status_code == 200
    data = response.json()
    assert data["photo"]["id"] == str(keep.id)
    assert data["photo"]["own_description"] == "o"
    assert data["trashed_id"] == str(lose.id)
    changes = db.scalars(select(ChangeLog)).all()
    assert {c.photo_id for c in changes} == {keep.id}
    assert {c.field for c in changes} == {"own_description", "date", "tags"}
    assert {str(c.batch_id) for c in changes} == {data["batch_id"]}
    assert {c.changed_by for c in changes} == {db.scalar(select(User.id))}
    pair = state_of(db, keep, lose)
    assert pair.state == "merged" and str(pair.merged_batch_id) == data["batch_id"]
    assert pair.merged_keep == keep.id
    assert pair.merged_at is not None
    db.expire_all()
    trashed = db.get_one(Photo, lose.id)
    assert trashed.deleted_at == pair.merged_at and trashed.deleted_by is not None
    now = versions(db, keep, lose)
    assert now["a"] > before["a"] or now["b"] > before["b"]
    assert db.get_one(Photo, keep.id).deleted_at is None


def test_a_merge_without_changes_has_no_batch(api: TestClient, db: Session) -> None:
    keep, lose = two(db, {"caption": "k"}, {})

    data = merge(api, db, keep, lose).json()

    assert data["batch_id"] is None
    assert state_of(db, keep, lose).merged_batch_id is None
    assert db.scalars(select(ChangeLog)).all() == []


def test_the_url_order_does_not_matter_and_the_keeper_may_be_either(
    api: TestClient, db: Session
) -> None:
    keep, lose = two(db, {}, {"caption": "o"})
    a, b = sorted((keep, lose), key=lambda p: p.id)
    current = versions(db, a, b)
    body = {
        "keep": str(keep.id),
        "versions": {"a": current["b"], "b": current["a"]},  # a is now the higher id
        "choices": {},
    }

    response = api.post(f"/api/v1/duplicates/{b.id}/{a.id}/merge", json=body)

    assert response.status_code == 200, response.text
    assert snapshot(db, keep)["caption"] == "o"


def test_the_keeper_must_be_one_of_the_pair(api: TestClient, db: Session) -> None:
    keep, lose = two(db, {}, {})

    a, b = sorted((keep.id, lose.id))
    body = {"keep": str(uuid.uuid4()), "versions": versions(db, keep, lose), "choices": {}}
    response = api.post(f"/api/v1/duplicates/{a}/{b}/merge", json=body)

    assert response.status_code == 422
    assert state_of(db, keep, lose).state == "open"


def test_unknown_pair_is_not_found(api: TestClient, db: Session) -> None:
    one, other = seed(db), seed(db)

    assert merge(api, db, one, other).status_code == 404
    a, b = sorted((one.id, other.id))
    assert api.post(f"/api/v1/duplicates/{a}/{b}/not-duplicate").status_code == 404


@pytest.mark.parametrize("stale", ["a", "b", "both"])
def test_stale_versions_are_a_conflict_and_change_nothing(
    api: TestClient, db: Session, stale: str
) -> None:
    keep, lose = two(db, {"caption": "k"}, {"own_description": "o"})
    a, b = sorted((keep, lose), key=lambda p: p.id)
    current = versions(db, a, b)
    sent = {k: v - (stale in (k, "both")) for k, v in current.items()}
    before = (snapshot(db, keep), snapshot(db, lose))

    response = api.post(
        f"/api/v1/duplicates/{a.id}/{b.id}/merge",
        json={"keep": str(keep.id), "versions": sent, "choices": {}},
    )

    assert response.status_code == 409
    expected = {"a": a.id, "b": b.id}
    stale_ids = sorted(str(expected[k]) for k in ("a", "b") if stale in (k, "both"))
    assert response.json() == {"detail": "version_conflict", "photo_ids": stale_ids}
    assert (snapshot(db, keep), snapshot(db, lose)) == before
    assert versions(db, a, b) == current
    assert state_of(db, keep, lose).state == "open"
    assert db.scalars(select(ChangeLog)).all() == []


def test_a_trashed_photo_cannot_be_merged(api: TestClient, db: Session) -> None:
    keep, lose = two(db, {}, {})
    lose.deleted_at = utcnow()
    db.commit()

    assert merge(api, db, keep, lose).status_code == 404


def test_a_pair_is_merged_once(api: TestClient, db: Session) -> None:
    keep, lose = two(db, {}, {})
    assert merge(api, db, keep, lose).status_code == 200

    response = merge(api, db, keep, lose)

    assert response.status_code == 409
    assert response.json()["detail"] == "not_open"


# --- not a duplicate -------------------------------------------------------------------------


def test_not_a_duplicate_hides_the_pair_and_blocks_a_merge(api: TestClient, db: Session) -> None:
    keep, lose = two(db, {}, {})
    a, b = sorted((keep.id, lose.id))

    assert api.post(f"/api/v1/duplicates/{b}/{a}/not-duplicate").status_code == 204

    assert state_of(db, keep, lose).state == "not_duplicate"
    assert api.get("/api/v1/duplicates").json()["items"] == []
    assert merge(api, db, keep, lose).status_code == 409
    assert api.post(f"/api/v1/duplicates/{a}/{b}/not-duplicate").status_code == 204  # again


def test_a_merged_pair_is_no_longer_a_duplicate_to_mark(api: TestClient, db: Session) -> None:
    keep, lose = two(db, {}, {})
    assert merge(api, db, keep, lose).status_code == 200
    a, b = sorted((keep.id, lose.id))

    assert api.post(f"/api/v1/duplicates/{a}/{b}/not-duplicate").status_code == 409
    assert state_of(db, keep, lose).state == "merged"


def test_a_pair_marked_not_a_duplicate_is_not_created_again(db: Session) -> None:
    keep, lose = seed(db), seed(db)
    pair_of(db, keep, lose, state="not_duplicate")
    a, b = sorted((keep.id, lose.id))
    found = [Candidate(i, utcnow(), False, None, None, 0, None, i, None) for i in (a, b)]

    store(db, found, {(a, b): ("similar", 0, 0)})

    assert state_of(db, keep, lose).state == "not_duplicate"
    assert db.scalars(select(DuplicatePair)).all() != []


def test_a_pair_marked_by_mistake_can_be_reopened(api: TestClient, db: Session) -> None:
    keep, lose = two(db, {}, {})
    a, b = sorted((keep.id, lose.id))
    assert api.post(f"/api/v1/duplicates/{a}/{b}/not-duplicate").status_code == 204
    assert api.get("/api/v1/duplicates").json()["items"] == []

    assert api.post(f"/api/v1/duplicates/{b}/{a}/reopen").status_code == 204

    assert state_of(db, keep, lose).state == "open"
    assert len(api.get("/api/v1/duplicates").json()["items"]) == 1
    assert merge(api, db, keep, lose).status_code == 200
    assert api.post(f"/api/v1/duplicates/{a}/{b}/reopen").status_code == 409  # merged now


def test_reopening_an_open_pair_changes_nothing(api: TestClient, db: Session) -> None:
    keep, lose = two(db, {}, {})
    a, b = sorted((keep.id, lose.id))

    assert api.post(f"/api/v1/duplicates/{a}/{b}/reopen").status_code == 204

    assert state_of(db, keep, lose).state == "open"


def test_reopening_an_unknown_pair_is_not_found(api: TestClient, db: Session) -> None:
    one, other = seed(db), seed(db)
    a, b = sorted((one.id, other.id))

    assert api.post(f"/api/v1/duplicates/{a}/{b}/reopen").status_code == 404


def test_the_count_is_the_number_of_visible_open_pairs(api: TestClient, db: Session) -> None:
    assert api.get("/api/v1/duplicates/count").json() == {"open_count": 0}
    keep, lose = two(db, {}, {})
    two(db, {}, {})
    hidden_a, hidden_b = seed(db), seed(db)
    pair_of(db, hidden_a, hidden_b, state="not_duplicate")
    gone = seed(db)
    pair_of(db, seed(db), gone)
    gone.deleted_at = utcnow()
    db.commit()

    counted = api.get("/api/v1/duplicates/count").json()

    assert counted == {"open_count": 2}
    assert counted["open_count"] == api.get("/api/v1/duplicates").json()["open_count"]


# --- undo from the trash ---------------------------------------------------------------------


def restore(api: TestClient, *photos: Photo) -> Any:
    return api.post("/api/v1/trash/restore", json={"photo_ids": [str(p.id) for p in photos]})


def rich(db: Session) -> tuple[Photo, Photo]:
    """Both photos filled in every way a merge touches."""
    keep, lose = two(
        db,
        {"caption": "k", "back": True, "date": day(1970), "date_text": "1970"},
        {
            "caption": "o",
            "own_description": "o",
            "back": True,
            "place_name": "Bonn",
            "latitude": 50.7,
            "longitude": 7.1,
        },
    )
    tag_photo(db, keep, "beach")
    tag_photo(db, lose, "summer", "beach")
    album_with(db, "keeper", keep)
    album_with(db, "other", lose)
    album_with(db, "shared", keep, lose)
    return keep, lose


@pytest.mark.parametrize(
    "choices", [{"caption": "other", "back": "other"}, {"caption": "keep", "back": "keep"}]
)
def test_restoring_the_merged_photo_restores_both_exactly(
    api: TestClient, db: Session, choices: dict[str, str]
) -> None:
    keep, lose = rich(db)
    before = (snapshot(db, keep), snapshot(db, lose))
    assert merge(api, db, keep, lose, choices).status_code == 200
    assert snapshot(db, keep) != before[0]

    response = restore(api, lose)

    assert response.status_code == 200, response.text
    assert response.json() == {"photos": 1, "sides": 0, "kept_changes": []}
    assert (snapshot(db, keep), snapshot(db, lose)) == before
    pair = state_of(db, keep, lose)
    assert pair.state == "open"
    assert (pair.merged_batch_id, pair.merged_back_side_id, pair.merged_at) == (None, None, None)
    assert pair.merged_keep is None
    assert pair.merged_displaced_back_side_id is None
    listed = api.get("/api/v1/duplicates").json()["items"]
    assert len(listed) == 1


def test_a_moved_back_goes_back(api: TestClient, db: Session) -> None:
    keep, lose = two(db, {}, {"back": True})
    before = snapshot(db, lose)
    assert merge(api, db, keep, lose).status_code == 200
    assert snapshot(db, lose)["sides"].get("back") is None

    assert restore(api, lose).status_code == 200

    assert snapshot(db, lose) == before
    assert "back" not in snapshot(db, keep)["sides"]


def test_the_merge_can_be_repeated_after_the_undo(api: TestClient, db: Session) -> None:
    keep, lose = rich(db)
    choices = {"caption": "other", "back": "other"}
    assert merge(api, db, keep, lose, choices).status_code == 200
    assert restore(api, lose).status_code == 200

    assert merge(api, db, keep, lose, choices).status_code == 200


def test_changes_made_to_the_keeper_since_are_kept_and_reported(
    api: TestClient, db: Session
) -> None:
    keep, lose = rich(db)
    before = snapshot(db, lose)
    assert merge(api, db, keep, lose, {"caption": "other", "back": "keep"}).status_code == 200
    version = versions(db, keep, lose)
    edited = api.patch(
        f"/api/v1/photos/{keep.id}",
        json={"version": version["a"], "caption": "later"},
    )
    assert edited.status_code == 200

    response = restore(api, lose)

    assert response.status_code == 200
    assert response.json()["kept_changes"] == [{"photo_id": str(keep.id), "fields": ["caption"]}]
    after = snapshot(db, keep)
    assert after["caption"] == "later"  # kept
    assert after["own_description"] is None  # undone
    assert after["tags"] == ["beach"]
    assert snapshot(db, lose) == before
    assert state_of(db, keep, lose).state == "open"


def test_a_back_that_was_moved_again_stays_and_is_reported(api: TestClient, db: Session) -> None:
    keep, lose = two(db, {}, {"back": True})
    third = seed(db)
    assert merge(api, db, keep, lose).status_code == 200
    moved = back_of(db, keep)
    assert moved is not None
    moved.photo_id = third.id
    db.commit()

    response = restore(api, lose)

    assert response.status_code == 200
    assert response.json()["kept_changes"] == [{"photo_id": str(keep.id), "fields": ["back"]}]
    assert back_of(db, third) is not None
    assert back_of(db, lose) is None
    assert state_of(db, keep, lose).state == "open"


def test_restoring_the_keeper_does_not_undo_the_merge(api: TestClient, db: Session) -> None:
    keep, lose = two(db, {}, {"caption": "o"})
    assert merge(api, db, keep, lose).status_code == 200
    keeper = db.get_one(Photo, keep.id)
    keeper.deleted_at = utcnow()  # trashed later, at another time
    db.commit()

    assert restore(api, keep).status_code == 200

    assert snapshot(db, keep)["caption"] == "o"
    assert state_of(db, keep, lose).state == "merged"


def test_restoring_a_photo_trashed_by_hand_is_unchanged(api: TestClient, db: Session) -> None:
    keep, lose = two(db, {}, {})
    lose.deleted_at = utcnow()
    db.commit()

    response = restore(api, lose)

    assert response.json() == {"photos": 1, "sides": 0, "kept_changes": []}
    assert state_of(db, keep, lose).state == "open"


def test_the_trash_names_the_photo_a_photo_was_merged_into(api: TestClient, db: Session) -> None:
    keep, lose = two(db, {}, {})
    assert merge(api, db, keep, lose).status_code == 200

    (listed,) = api.get("/api/v1/trash").json()["photos"]

    assert (listed["photo_id"], listed["merged_into"]) == (str(lose.id), str(keep.id))


def test_other_trashed_photos_are_not_merged_into_anything(api: TestClient, db: Session) -> None:
    lone = seed(db, deleted=True)

    (listed,) = api.get("/api/v1/trash").json()["photos"]

    assert (listed["photo_id"], listed["merged_into"]) == (str(lone.id), None)


# --- lock order ------------------------------------------------------------------------------


def record(api: TestClient) -> tuple[list[str], Callable[[], None]]:
    engine = cast(FastAPI, api.app).state.engine
    seen: list[str] = []

    def listener(_c: object, _cur: object, statement: str, *_a: object) -> None:
        seen.append(statement)

    event.listen(engine, "before_cursor_execute", listener)
    return seen, lambda: event.remove(engine, "before_cursor_execute", listener)


def test_merge_locks_albums_before_photos(api: TestClient, db: Session) -> None:
    keep, lose = two(db, {}, {})
    album_with(db, "joined", lose)
    seen, stop = record(api)

    try:
        assert merge(api, db, keep, lose).status_code == 200
    finally:
        stop()

    assert first_lock(seen, "album") < first_lock(seen, "photo")
    join = next(i for i, sql in enumerate(seen) if "INSERT INTO album_photo" in sql)
    assert first_lock(seen, "album") < join


def test_undo_locks_albums_before_photos(api: TestClient, db: Session) -> None:
    keep, lose = two(db, {}, {})
    album_with(db, "joined", lose)
    assert merge(api, db, keep, lose).status_code == 200
    seen, stop = record(api)

    try:
        assert restore(api, lose).status_code == 200
    finally:
        stop()

    assert first_lock(seen, "album") < first_lock(seen, "photo")


# --- list ------------------------------------------------------------------------------------


def test_the_list_shows_both_photos_of_a_pair(api: TestClient, db: Session) -> None:
    keep, lose = two(db, {"caption": "k"}, {"back": True, "caption": "o"})
    pair = state_of(db, keep, lose)
    pair.suggested_keep, pair.rotation, pair.kind, pair.distance = lose.id, 90, "identical", 0
    tag_photo(db, lose, "beach")
    front = db.scalar(
        select(PhotoSide).where(PhotoSide.photo_id == lose.id, PhotoSide.kind == "front")
    )
    assert front is not None
    front.quality_sharpness, front.quality_exposure = 70.0, 80.0
    front.quality_resolution, front.quality_total = 90.0, 75.0
    db.commit()

    data = api.get("/api/v1/duplicates?state=open").json()

    assert data["open_count"] == 1 and data["next_cursor"] is None
    (item,) = data["items"]
    a, b = sorted((keep.id, lose.id))
    assert (item["a"]["id"], item["b"]["id"]) == (str(a), str(b))
    assert (item["kind"], item["distance"], item["rotation"]) == ("identical", 0, 90)
    assert item["suggested_keep"] == str(lose.id)
    mine, theirs = (item["a"], item["b"]) if a == lose.id else (item["b"], item["a"])
    assert theirs["caption"] == "k" and theirs["back"] is None
    assert mine["caption"] == "o" and mine["back"]["id"] == str(back_id(db, lose))
    assert mine["front"]["id"] == str(front.id) and mine["front"]["edit_version"] == 0
    assert mine["tags"][0]["name"] == "beach" and mine["version"] == 1
    assert mine["quality"] == {
        "sharpness": 70.0,
        "exposure": 80.0,
        "resolution": 90.0,
        "total": 75.0,
    }
    assert theirs["quality"] is None


def test_the_list_hides_pairs_with_a_trashed_or_hidden_photo(api: TestClient, db: Session) -> None:
    shown = two(db, {}, {})
    trashed = two(db, {}, {"deleted": True})
    hidden = two(db, {"visible": False}, {})
    merged = two(db, {}, {})
    merged_pair = state_of(db, *merged)
    merged_pair.state, merged_pair.merged_keep = "merged", merged_pair.photo_a
    db.commit()

    items = api.get("/api/v1/duplicates").json()["items"]

    assert [{i["a"]["id"], i["b"]["id"]} for i in items] == [{str(p.id) for p in shown}]
    assert trashed and hidden


def test_the_list_pages_by_key(api: TestClient, db: Session) -> None:
    made = [two(db, {}, {}) for _ in range(5)]
    first = api.get("/api/v1/duplicates", params={"limit": 2}).json()
    assert len(first["items"]) == 2 and first["next_cursor"] and first["open_count"] == 5
    found = []
    cursor = None
    while True:
        params: dict[str, Any] = {"limit": 2} | ({"cursor": cursor} if cursor else {})
        data = api.get("/api/v1/duplicates", params=params).json()
        found += [(i["a"]["id"], i["b"]["id"]) for i in data["items"]]
        cursor = data["next_cursor"]
        if cursor is None:
            break

    expected = sorted(tuple(str(i) for i in sorted((x.id, y.id))) for x, y in made)
    assert found == expected
    assert api.get("/api/v1/duplicates", params={"cursor": "x"}).status_code == 422
    assert api.get("/api/v1/duplicates", params={"limit": 0}).status_code == 422
    assert api.get("/api/v1/duplicates", params={"state": "merged"}).status_code == 422


def test_the_default_page_is_fifty(api: TestClient, db: Session) -> None:
    for _ in range(51):
        two(db, {}, {})

    data = api.get("/api/v1/duplicates").json()

    assert len(data["items"]) == 50 and data["next_cursor"] is not None


# --- quality in the photo detail -------------------------------------------------------------


def test_editors_see_the_quality_and_viewers_do_not(
    api: TestClient, db: Session, make_user: Callable[..., User]
) -> None:
    photo = seed(db)
    front = db.scalar(select(PhotoSide).where(PhotoSide.photo_id == photo.id))
    assert front is not None
    front.quality_sharpness, front.quality_exposure = 10.0, 20.0
    front.quality_resolution, front.quality_total = 30.0, 15.0
    db.commit()
    quality = {"sharpness": 10.0, "exposure": 20.0, "resolution": 30.0, "total": 15.0}

    assert api.get(f"/api/v1/photos/{photo.id}").json()["quality"] == quality
    assert api.patch(f"/api/v1/photos/{photo.id}", json={"version": 1}).json()["quality"] == quality
    api.post("/api/v1/auth/logout")
    viewer = make_user("viewer")
    login = api.post(
        "/api/v1/auth/login", json={"username": viewer.username, "password": "password123"}
    )
    assert login.status_code == 200
    assert api.get(f"/api/v1/photos/{photo.id}").json()["quality"] is None


def test_a_front_that_was_not_analysed_has_no_quality(api: TestClient, db: Session) -> None:
    photo = seed(db)

    assert api.get(f"/api/v1/photos/{photo.id}").json()["quality"] is None


# --- roles -----------------------------------------------------------------------------------


@pytest.mark.parametrize("actor", ["anonymous", "viewer", "editor", "admin"])
@pytest.mark.parametrize("route", ["not-duplicate", "merge", "reopen"])
def test_roles(
    client: TestClient,
    login_as: Callable[[str], TestClient],
    db: Session,
    actor: str,
    route: str,
) -> None:
    keep, lose = two(db, {}, {})
    a, b = sorted((keep.id, lose.id))
    if actor != "anonymous":
        login_as(actor)
    body = {"keep": str(keep.id), "versions": {"a": 1, "b": 1}} if route == "merge" else None

    response = client.post(
        f"/api/v1/duplicates/{a}/{b}/{route}", json=body, headers={"X-Umseitig": "1"}
    )

    expected = {"anonymous": 401, "viewer": 403}.get(actor, 200 if route == "merge" else 204)
    assert response.status_code == expected


# --- fix round 1 -----------------------------------------------------------------------------


def chain(db: Session, api: TestClient) -> tuple[Photo, Photo, Photo, tuple[dict[str, Any], ...]]:
    """One keeper with two merges: first `l1`, then `l2` whose back replaced the one of `l1`."""
    keep, l1, l2 = seed(db), seed(db, back=True), seed(db, back=True)
    pair_of(db, keep, l1)
    pair_of(db, keep, l2)
    before = (snapshot(db, keep), snapshot(db, l1), snapshot(db, l2))
    assert merge(api, db, keep, l1).status_code == 200
    assert merge(api, db, keep, l2, {"back": "other"}).status_code == 200
    return keep, l1, l2, before


def test_a_merge_without_a_batch_leaves_the_keepers_own_edits_alone(
    api: TestClient, db: Session
) -> None:
    keep, lose = seed(db), seed(db, back=True)
    pair_of(db, keep, lose)
    for text in ("first", "second"):
        version = versions(db, keep, keep)["a"]
        edit = api.patch(f"/api/v1/photos/{keep.id}", json={"version": version, "caption": text})
        assert edit.status_code == 200
    before = snapshot(db, lose)
    merged = merge(api, db, keep, lose)
    assert merged.status_code == 200 and merged.json()["batch_id"] is None

    response = restore(api, lose)

    assert response.status_code == 200
    assert response.json()["kept_changes"] == []
    assert snapshot(db, keep)["caption"] == "second"
    assert snapshot(db, lose) == before
    assert state_of(db, keep, lose).state == "open"


def test_two_merges_into_one_keeper_are_undone_newest_first(api: TestClient, db: Session) -> None:
    keep, l1, l2, before = chain(db, api)

    response = restore(api, l1, l2)

    assert response.status_code == 200, response.text
    assert response.json()["kept_changes"] == []
    assert (snapshot(db, keep), snapshot(db, l1), snapshot(db, l2)) == before


def test_the_older_merge_waits_for_the_newer_one(api: TestClient, db: Session) -> None:
    keep, l1, l2, before = chain(db, api)
    merged = (snapshot(db, keep), snapshot(db, l1), snapshot(db, l2))

    response = restore(api, l1)

    assert response.status_code == 409
    assert response.json() == {"detail": "merged_since", "photo_ids": [str(l2.id)], "side_ids": []}
    assert (snapshot(db, keep), snapshot(db, l1), snapshot(db, l2)) == merged
    assert state_of(db, keep, l1).state == "merged"
    assert state_of(db, keep, l2).state == "merged"

    assert restore(api, l2).status_code == 200
    second = restore(api, l1)
    assert second.status_code == 200 and second.json()["kept_changes"] == []
    assert (snapshot(db, keep), snapshot(db, l1), snapshot(db, l2)) == before


def test_a_keeper_that_was_merged_away_blocks_the_older_undo(api: TestClient, db: Session) -> None:
    keep, lose, bigger = seed(db), seed(db, back=True), seed(db)
    pair_of(db, keep, lose)
    pair_of(db, keep, bigger)
    assert merge(api, db, keep, lose).status_code == 200
    assert merge(api, db, bigger, keep).status_code == 200
    merged = (snapshot(db, keep), snapshot(db, lose), snapshot(db, bigger))

    response = restore(api, lose)

    assert response.status_code == 409
    assert response.json() == {
        "detail": "merged_since",
        "photo_ids": [str(keep.id)],
        "side_ids": [],
    }
    assert (snapshot(db, keep), snapshot(db, lose), snapshot(db, bigger)) == merged
    assert restore(api, keep).status_code == 200
    assert restore(api, lose).status_code == 200
    assert back_id(db, lose) is not None and back_id(db, keep) is None


def test_a_field_that_already_has_the_old_value_is_not_reported(
    api: TestClient, db: Session
) -> None:
    keep, lose = two(db, {}, {"caption": "o"})
    assert merge(api, db, keep, lose).status_code == 200
    version = versions(db, keep, keep)["a"]
    assert api.patch(f"/api/v1/photos/{keep.id}", json={"version": version}).status_code == 200
    cleared = api.patch(f"/api/v1/photos/{keep.id}", json={"version": version, "caption": None})
    assert cleared.status_code == 200

    response = restore(api, lose)

    assert response.json()["kept_changes"] == []
    assert snapshot(db, keep)["caption"] is None


def test_tags_added_since_the_merge_stay_and_the_merged_ones_go(
    api: TestClient, db: Session
) -> None:
    keep, lose = two(db, {}, {})
    tag_photo(db, keep, "beach")
    tag_photo(db, lose, "summer")
    assert merge(api, db, keep, lose).status_code == 200
    version = versions(db, keep, keep)["a"]
    added = api.patch(
        f"/api/v1/photos/{keep.id}", json={"version": version, "tags": ["beach", "summer", "new"]}
    )
    assert added.status_code == 200

    response = restore(api, lose)

    assert response.json()["kept_changes"] == []
    assert snapshot(db, keep)["tags"] == ["beach", "new"]
    assert snapshot(db, lose)["tags"] == ["summer"]


def test_albums_joined_since_the_merge_stay_and_the_merged_ones_go(
    api: TestClient, db: Session
) -> None:
    keep, lose = two(db, {}, {})
    mine = album_with(db, "mine", keep)
    theirs = album_with(db, "theirs", lose)
    later = album_with(db, "later")
    assert merge(api, db, keep, lose).status_code == 200
    version = versions(db, keep, keep)["a"]
    ids = [str(mine.id), str(theirs.id), str(later.id)]
    joined = api.patch(f"/api/v1/photos/{keep.id}", json={"version": version, "albums": ids})
    assert joined.status_code == 200

    response = restore(api, lose)

    assert response.json()["kept_changes"] == []
    assert snapshot(db, keep)["albums"] == sorted([str(mine.id), str(later.id)])
    assert snapshot(db, lose)["albums"] == [str(theirs.id)]


def test_an_album_that_is_gone_is_dropped_from_the_undo(api: TestClient, db: Session) -> None:
    keep, lose = two(db, {}, {})
    stamp, batch, gone = utcnow(), uuid.uuid4(), uuid.uuid4()
    lose.deleted_at = stamp
    db.commit()
    pair = state_of(db, keep, lose)
    pair.state, pair.merged_at, pair.merged_batch_id = "merged", stamp, batch
    pair.merged_keep = keep.id
    db.add(
        ChangeLog(
            photo_id=keep.id, field="albums", old_value=[str(gone)], new_value=[], batch_id=batch
        )
    )
    db.commit()

    response = restore(api, lose)

    assert response.status_code == 200, response.text
    assert response.json()["kept_changes"] == []
    assert snapshot(db, keep)["albums"] == []
    assert state_of(db, keep, lose).state == "open"


def test_the_merge_is_recorded_with_its_keeper_in_the_database(db: Session) -> None:
    one, other = seed(db), seed(db)
    low, high = sorted((one.id, other.id))

    def add(**fields: Any) -> None:
        db.add(DuplicatePair(photo_a=low, photo_b=high, kind="similar", distance=0, **fields))
        db.flush()

    for fields in (
        {"state": "merged"},  # a merge has a keeper
        {"state": "open", "merged_keep": low},  # only a merge has one
        {"state": "merged", "merged_keep": uuid.uuid4()},  # not in the pair, and no such photo
        {"state": "merged", "merged_keep": seed(db).id},  # a photo, but not of the pair
    ):
        with pytest.raises(IntegrityError):
            add(**fields)
        db.rollback()
    add(state="merged", merged_keep=high)
    assert db.get_one(DuplicatePair, (low, high)).merged_keep == high


def test_the_keeper_is_not_merged_into_anything_when_it_is_trashed_later(
    api: TestClient, db: Session
) -> None:
    keep, lose = two(db, {}, {})
    assert merge(api, db, keep, lose).status_code == 200
    keeper = db.get_one(Photo, keep.id)
    keeper.deleted_at = utcnow()
    db.commit()

    listed = {p["photo_id"]: p["merged_into"] for p in api.get("/api/v1/trash").json()["photos"]}

    assert listed == {str(lose.id): str(keep.id), str(keep.id): None}


def test_restore_notices_a_merge_that_appeared_while_it_waited(
    api: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    keep, lose = two(db, {}, {"caption": "o"})
    assert merge(api, db, keep, lose).status_code == 200
    real = library_duplicates.merged_into
    calls: list[int] = []

    def gone_after_the_lock(*args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        return real(*args, **kwargs) if len(calls) == 1 else {}

    monkeypatch.setattr(library_duplicates, "merged_into", gone_after_the_lock)

    response = restore(api, lose)

    assert response.status_code == 409
    assert response.json() == {
        "detail": "version_conflict",
        "photo_ids": [str(lose.id)],
        "side_ids": [],
    }
    assert snapshot(db, lose)["trashed"] is not None
    assert state_of(db, keep, lose).state == "merged"


def test_the_trash_warns_about_a_keeper_that_holds_a_moved_back(
    api: TestClient, db: Session
) -> None:
    keep, lose = two(db, {}, {"back": True})
    plain_keep, plain_lose = two(db, {}, {})
    assert merge(api, db, keep, lose).status_code == 200
    assert merge(api, db, plain_keep, plain_lose).status_code == 200
    for photo in (keep, plain_keep):
        db.get_one(Photo, photo.id).deleted_at = utcnow()
    db.commit()

    listed = {p["photo_id"]: p for p in api.get("/api/v1/trash").json()["photos"]}

    assert listed[str(keep.id)]["merged_back_pending"] == [str(lose.id)]
    assert listed[str(plain_keep.id)]["merged_back_pending"] == []
    assert listed[str(lose.id)]["merged_back_pending"] == []
    moved = back_of(db, keep)
    assert moved is not None
    moved.photo_id = None  # the back left the keeper some other way
    db.commit()
    again = {p["photo_id"]: p for p in api.get("/api/v1/trash").json()["photos"]}
    assert again[str(keep.id)]["merged_back_pending"] == []


def test_a_pair_that_is_not_open_is_not_open_even_if_a_photo_is_trashed(
    api: TestClient, db: Session
) -> None:
    keep, lose = two(db, {}, {})
    a, b = sorted((keep.id, lose.id))
    assert api.post(f"/api/v1/duplicates/{a}/{b}/not-duplicate").status_code == 204
    lose.deleted_at = utcnow()
    db.commit()

    response = merge(api, db, keep, lose)

    assert response.status_code == 409
    assert response.json()["detail"] == "not_open"


def test_the_quality_is_only_in_the_answers_that_ask_for_it(db: Session) -> None:
    photo = seed(db)
    front = db.scalars(select(PhotoSide).where(PhotoSide.photo_id == photo.id)).one()
    front.quality_sharpness = front.quality_exposure = 1.0
    front.quality_resolution = front.quality_total = 1.0
    db.commit()

    assert library_photos.photo_out(db, photo).quality is None
    assert library_photos.photo_out(db, photo, quality=True).quality is not None


def test_a_stale_edit_shows_the_editor_the_quality(api: TestClient, db: Session) -> None:
    photo = seed(db)
    front = db.scalars(select(PhotoSide).where(PhotoSide.photo_id == photo.id)).one()
    front.quality_sharpness = front.quality_exposure = 1.0
    front.quality_resolution = front.quality_total = 1.0
    db.commit()

    response = api.patch(f"/api/v1/photos/{photo.id}", json={"version": 99, "caption": "x"})

    assert response.status_code == 409
    assert response.json()["current"]["quality"]["total"] == 1.0


def test_the_list_takes_the_same_queries_for_any_number_of_pairs(
    api: TestClient, db: Session
) -> None:
    def queries() -> int:
        seen, stop = record(api)
        try:
            assert api.get("/api/v1/duplicates").status_code == 200
        finally:
            stop()
        return len(seen)

    for _ in range(2):
        keep, lose = two(db, {}, {"back": True})
        album_with(db, "a", keep, lose)
        tag_photo(db, lose, "t")
    few = queries()
    for _ in range(8):
        keep, lose = two(db, {}, {"back": True})
        album_with(db, "a", keep, lose)
        tag_photo(db, lose, "t")

    assert queries() == few
    assert few <= 12


def test_pair_rows_are_read_and_locked_in_key_order(api: TestClient, db: Session) -> None:
    pairs = [two(db, {}, {}) for _ in range(2)]
    for keep, lose in pairs:
        assert merge(api, db, keep, lose).status_code == 200
    seen, stop = record(api)
    try:
        assert restore(api, *(lose for _, lose in pairs)).status_code == 200
    finally:
        stop()

    ordered = [
        s
        for s in seen
        if "FROM duplicate_pair" in s
        and "ORDER BY duplicate_pair.photo_a, duplicate_pair.photo_b" in s
    ]
    assert ordered
    if cast(FastAPI, api.app).state.engine.dialect.name == "postgresql":
        assert any(s.rstrip().endswith("FOR UPDATE") for s in ordered)


def test_the_search_updates_pairs_in_key_order(db: Session, engine: Any) -> None:
    keep, lose = two(db, {}, {})
    a, b = sorted((keep.id, lose.id))
    found = [Candidate(i, utcnow(), False, None, None, 0, None, i, None) for i in (a, b)]
    seen: list[str] = []

    def listener(_c: object, _cur: object, statement: str, *_a: object) -> None:
        seen.append(statement)

    event.listen(engine, "before_cursor_execute", listener)
    try:
        store(db, found, {})
    finally:
        event.remove(engine, "before_cursor_execute", listener)

    reads = [s for s in seen if "FROM duplicate_pair" in s and "duplicate_pair.state" in s]
    assert reads
    assert all("ORDER BY duplicate_pair.photo_a, duplicate_pair.photo_b" in s for s in reads)


# --- fix round 2 -----------------------------------------------------------------------------


def test_deleting_pairs_locks_them_in_key_order_first(db: Session, engine: Any) -> None:
    photos = [seed(db) for _ in range(3)]
    pair_of(db, photos[0], photos[1])
    pair_of(db, photos[1], photos[2])
    pair_of(db, photos[0], photos[2])
    seen: list[str] = []

    def listener(_c: object, _cur: object, statement: str, *_a: object) -> None:
        seen.append(statement)

    event.listen(engine, "before_cursor_execute", listener)
    try:
        delete_pairs(db, [photos[1].id])
    finally:
        event.remove(engine, "before_cursor_execute", listener)

    read = next(
        i
        for i, s in enumerate(seen)
        if "FROM duplicate_pair" in s
        and s.lstrip().startswith("SELECT")
        and "ORDER BY duplicate_pair.photo_a, duplicate_pair.photo_b" in s
    )
    gone = next(i for i, s in enumerate(seen) if "DELETE FROM duplicate_pair" in s)
    assert read < gone
    if engine.dialect.name == "postgresql":
        assert seen[read].rstrip().endswith("FOR UPDATE")
    assert len(db.scalars(select(DuplicatePair)).all()) == 1


def test_the_order_of_undos_reads_the_later_pairs_once(
    api: TestClient, db: Session, engine: Any
) -> None:
    keep, l1, l2, _ = chain(db, api)
    third = seed(db, back=True)
    pair_of(db, keep, third)
    assert merge(api, db, keep, third, {"back": "keep"}).status_code == 200
    losers = list(db.scalars(select(Photo).where(Photo.id.in_([l1.id, l2.id, third.id]))))
    merges = library_duplicates.merged_into(db, losers)
    seen: list[str] = []

    def listener(_c: object, _cur: object, statement: str, *_a: object) -> None:
        seen.append(statement)

    event.listen(engine, "before_cursor_execute", listener)
    try:
        ordered, waiting = library_duplicates.order_undo(db, merges, {p.id for p in losers})
    finally:
        event.remove(engine, "before_cursor_execute", listener)

    stamps = {i: p.merged_at for i, p in merges.items()}
    assert [i for i, _ in ordered] == sorted(stamps, key=lambda i: stamps[i], reverse=True)  # type: ignore[arg-type,return-value]
    assert waiting == []
    assert len([s for s in seen if "FROM duplicate_pair" in s]) == 1
