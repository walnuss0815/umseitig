import base64
import datetime as dt
import json
import uuid
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tests.test_import_models import make_side, make_source
from umseitig.config import Settings
from umseitig.library import history as library_history
from umseitig.library import photo_routes, photos
from umseitig.models import (
    Album,
    AlbumPhoto,
    ChangeLog,
    Job,
    Photo,
    PhotoSide,
    PhotoTag,
    Tag,
)
from umseitig.storage.previews import preview_relpaths

T0 = dt.datetime(2026, 1, 1, tzinfo=dt.UTC)


@pytest.fixture
def api(client: TestClient, login_as: Callable[[str], TestClient]) -> TestClient:
    return login_as("editor")


def seed(
    db: Session,
    *,
    date: dt.datetime | None = None,
    minutes: int = 0,
    back: bool = False,
    visible: bool = True,
    deleted: bool = False,
    crop_origin: str = "none",
    back_crop_origin: str = "none",
    **fields: Any,
) -> Photo:
    photo = Photo(
        visible=visible,
        scanned_at=T0 + dt.timedelta(minutes=minutes),
        date_value=date,
        date_precision="day" if date else None,
        deleted_at=T0 if deleted else None,
        **fields,
    )
    db.add(photo)
    db.flush()
    source = make_source(db)
    source.stored_relpath = "originals/seed.jpg"  # renders need a stored original
    db.add(make_side(source, 0, kind="front", photo_id=photo.id, crop_origin=crop_origin))
    if back:
        db.add(make_side(source, 1, kind="back", photo_id=photo.id, crop_origin=back_crop_origin))
    db.commit()
    return photo


def day(year: int, month: int = 6, number: int = 14) -> dt.datetime:
    return dt.datetime(year, month, number, 12)


def page(api: TestClient, **params: Any) -> dict[str, Any]:
    response = api.get("/api/v1/photos", params=params)
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


def ids(items: list[dict[str, Any]]) -> list[str]:
    return [i["id"] for i in items]


def walk(api: TestClient, **params: Any) -> list[str]:
    found: list[str] = []
    cursor = None
    while True:
        data = page(api, cursor=cursor, **params) if cursor else page(api, **params)
        found += ids(data["items"])
        cursor = data["next_cursor"]
        if cursor is None:
            return found


# --- grid ------------------------------------------------------------------------------------


def test_grid_orders_by_date_and_undated_last_by_scan_time(api: TestClient, db: Session) -> None:
    late = seed(db, date=day(1990), minutes=1)
    early = seed(db, date=day(1970), minutes=2)
    second = seed(db, minutes=4)
    first = seed(db, minutes=3)
    items = page(api)["items"]
    assert ids(items) == [str(p.id) for p in (early, late, first, second)]
    assert items[0]["front_edit_version"] == 0
    assert items[0]["version"] == 1
    assert items[0]["date_precision"] == "day"
    assert items[3]["date_value"] is None


def test_grid_reports_a_back(api: TestClient, db: Session) -> None:
    seed(db, back=True, date=day(1970))
    seed(db, date=day(1971))
    assert [i["has_back"] for i in page(api)["items"]] == [True, False]


def test_keyset_is_stable_under_inserts(api: TestClient, db: Session) -> None:
    original = [seed(db, date=day(1960 + n), minutes=n) for n in range(5)]
    original += [seed(db, minutes=10 + n) for n in range(3)]
    first = page(api, limit=3)
    assert first["next_cursor"]
    # one photo sorts before the cursor, one after it, one among the undated
    before = seed(db, date=day(1950))
    after = seed(db, date=day(1970))
    undated = seed(db, minutes=-5)
    rest: list[str] = []
    cursor = first["next_cursor"]
    while cursor:
        data = page(api, limit=3, cursor=cursor)
        rest += ids(data["items"])
        cursor = data["next_cursor"]
    seen = ids(first["items"]) + rest
    assert len(seen) == len(set(seen))
    assert [str(p.id) for p in original] == [i for i in seen if i in {str(p.id) for p in original}]
    assert str(before.id) not in seen
    assert {str(after.id), str(undated.id)} <= set(seen)
    # the undated come last
    assert seen[-4:] == [str(undated.id), *(str(p.id) for p in original[5:])]


def test_keyset_breaks_ties_by_scan_time_and_id(api: TestClient, db: Session) -> None:
    same = [seed(db, date=day(1970), minutes=n // 2) for n in range(6)]
    expected = [str(p.id) for p in sorted(same, key=lambda p: (p.scanned_at, p.id))]
    assert walk(api, limit=1) == expected


def test_limit_and_cursor_are_validated(api: TestClient, db: Session) -> None:
    assert api.get("/api/v1/photos", params={"limit": 501}).status_code == 422
    assert api.get("/api/v1/photos", params={"limit": 0}).status_code == 422
    response = api.get("/api/v1/photos", params={"cursor": "###"})
    assert (response.status_code, response.json()) == (422, {"detail": "invalid_cursor"})


def test_default_page_is_120(api: TestClient, db: Session) -> None:
    db.add_all(Photo(visible=True, scanned_at=T0 + dt.timedelta(minutes=n)) for n in range(121))
    db.flush()
    for photo in db.scalars(select(Photo)):
        db.add(make_side(make_source(db), 0, kind="front", photo_id=photo.id))
    db.commit()
    data = page(api)
    assert len(data["items"]) == 120
    assert len(page(api, cursor=data["next_cursor"])["items"]) == 1


def test_filters(api: TestClient, db: Session) -> None:
    dated = seed(db, date=day(1970))
    undated = seed(db)
    unsure = seed(db, date=day(1971), crop_origin="unsure")
    unsure_back = seed(db, date=day(1972), back=True, back_crop_origin="unsure")
    album = Album(name="A")
    tag = Tag(name="Sea", name_key="sea")
    db.add_all([album, tag])
    db.flush()
    db.add(AlbumPhoto(album_id=album.id, photo_id=dated.id, position=0))
    db.add(PhotoTag(photo_id=undated.id, tag_id=tag.id))
    db.commit()
    assert ids(page(api, album_id=str(album.id))["items"]) == [str(dated.id)]
    assert ids(page(api, tag_id=str(tag.id))["items"]) == [str(undated.id)]
    assert ids(page(api, undated=True)["items"]) == [str(undated.id)]
    assert ids(page(api, crop_check=True)["items"]) == [str(unsure.id), str(unsure_back.id)]
    assert len(page(api)["items"]) == 4


def neighbours(api: TestClient, photo: str, **params: Any) -> dict[str, Any]:
    response = api.get(f"/api/v1/photos/{photo}/neighbours", params=params)
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


def test_neighbours_follow_the_grid_order(api: TestClient, db: Session) -> None:
    for n in range(3):
        seed(db, date=day(1970), minutes=n // 2)  # ties on the date, then on scan time and id
    for n in range(2):
        seed(db, date=day(1960 + n), minutes=n)
    for n in range(3):
        seed(db, minutes=n // 2)
    order = walk(api)
    assert len(order) == 8
    for at, photo in enumerate(order):
        assert neighbours(api, photo) == {
            "prev": order[at - 1] if at else None,
            "next": order[at + 1] if at + 1 < len(order) else None,
        }


def test_neighbours_keep_the_filters(api: TestClient, db: Session) -> None:
    album = Album(name="A")
    db.add(album)
    db.flush()
    mine = [seed(db, date=day(1970 + n)) for n in range(3)]
    seed(db, date=day(1971, 7))  # between two of mine, not in the album
    for photo in mine:
        db.add(AlbumPhoto(album_id=album.id, photo_id=photo.id, position=0))
    db.commit()
    middle = str(mine[1].id)
    assert neighbours(api, middle, album_id=str(album.id)) == {
        "prev": str(mine[0].id),
        "next": str(mine[2].id),
    }
    assert neighbours(api, middle)["next"] != str(mine[2].id)


def test_neighbours_keep_the_crop_check_filter(api: TestClient, db: Session) -> None:
    first = seed(db, date=day(1970), crop_origin="unsure")
    seed(db, date=day(1971))
    middle = seed(db, date=day(1972), back=True, back_crop_origin="unsure")
    seed(db, date=day(1973))
    last = seed(db, date=day(1974), crop_origin="unsure")
    assert neighbours(api, str(middle.id), crop_check=1) == {
        "prev": str(first.id),
        "next": str(last.id),
    }


def test_neighbours_of_a_missing_or_hidden_photo(
    api: TestClient, login_as: Callable[[str], TestClient], db: Session
) -> None:
    trashed = seed(db, deleted=True)
    assert api.get(f"/api/v1/photos/{uuid.uuid4()}/neighbours").status_code == 404
    login_as("viewer")
    assert api.get(f"/api/v1/photos/{trashed.id}/neighbours").status_code == 404


def test_grid_hides_invisible_and_trashed_photos(api: TestClient, db: Session) -> None:
    seen = seed(db)
    seed(db, visible=False)
    seed(db, deleted=True)
    assert ids(page(api)["items"]) == [str(seen.id)]


def test_viewer_cannot_see_invisible_or_trashed_photos(
    client: TestClient, login_as: Callable[[str], TestClient], db: Session, settings: Settings
) -> None:
    shown, hidden, trashed = seed(db), seed(db, visible=False), seed(db, deleted=True)
    for photo in (shown, hidden, trashed):
        front = db.scalars(select(PhotoSide).where(PhotoSide.photo_id == photo.id)).one()
        path = settings.data_dir / preview_relpaths(front.id, 0)["full"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"jpeg")
    login_as("viewer")
    assert client.get(f"/api/v1/photos/{shown.id}").status_code == 200
    assert client.get(f"/api/v1/photos/{shown.id}/download").status_code == 200
    for photo in (hidden, trashed):
        assert client.get(f"/api/v1/photos/{photo.id}").status_code == 404
        assert client.get(f"/api/v1/photos/{photo.id}/download").status_code == 404
    assert ids(page(client)["items"]) == [str(shown.id)]
    login_as("editor")
    assert client.get(f"/api/v1/photos/{trashed.id}").json()["deleted_at"] is not None
    assert client.get(f"/api/v1/photos/{hidden.id}").status_code == 200


def test_photo_out(api: TestClient, db: Session) -> None:
    photo = seed(db, back=True, caption="Beach", latitude=1.5, longitude=2.5, place_name="Rome")
    album, tag = Album(name="Italy"), Tag(name="Sea", name_key="sea")
    db.add_all([album, tag])
    db.flush()
    db.add(AlbumPhoto(album_id=album.id, photo_id=photo.id, position=0))
    db.add(PhotoTag(photo_id=photo.id, tag_id=tag.id))
    photo.origin_album_id = album.id
    db.commit()
    data = api.get(f"/api/v1/photos/{photo.id}").json()
    assert data["origin_album_id"] == str(album.id)
    assert data["caption"] == "Beach"
    assert (data["place_name"], data["latitude"], data["longitude"]) == ("Rome", 1.5, 2.5)
    assert data["albums"] == [{"id": str(album.id), "name": "Italy"}]
    assert data["tags"] == [{"id": str(tag.id), "name": "Sea"}]
    assert data["front"]["rotation"] == 0
    assert data["front"]["crop_origin"] == "none"
    assert data["back"]["edit_version"] == 0
    assert data["version"] == 1
    assert data["deleted_at"] is None
    assert api.get(f"/api/v1/photos/{uuid.uuid4()}").status_code == 404


# --- patch -----------------------------------------------------------------------------------


def patch(api: TestClient, photo: Photo, version: int = 1, **body: Any) -> Any:
    return api.patch(f"/api/v1/photos/{photo.id}", json={"version": version, **body})


def test_patch_writes_only_what_is_sent(api: TestClient, db: Session) -> None:
    photo = seed(db, caption="Beach", back_text="old", date_text="1974")
    response = patch(api, photo, own_description="  Anna and Bo  ", back_names="")
    assert response.status_code == 200, response.text
    data = response.json()
    assert (data["own_description"], data["caption"], data["back_text"]) == (
        "Anna and Bo",
        "Beach",
        "old",
    )
    assert data["date_text"] == "1974"
    assert data["version"] == 2
    fields = {c.field for c in db.scalars(select(ChangeLog))}
    assert fields == {"own_description"}  # back_names was already empty


def test_patch_without_a_change_keeps_the_version(api: TestClient, db: Session) -> None:
    photo = seed(db, caption="Beach")
    assert patch(api, photo, caption="Beach").json()["version"] == 1
    assert db.scalars(select(ChangeLog)).first() is None


def test_patch_bumps_the_version_once(api: TestClient, db: Session) -> None:
    photo = seed(db)
    data = patch(api, photo, caption="a", back_text="b", date_text="1974").json()
    assert data["version"] == 2
    assert len(list(db.scalars(select(ChangeLog)))) == 3


def test_patch_date(api: TestClient, db: Session) -> None:
    photo = seed(db)
    data = patch(api, photo, date_text="Sommer 74").json()
    assert data["date_value"] == "1974-06-01T12:00:00"
    assert (data["date_precision"], data["date_approximate"]) == ("season", True)
    assert data["date_text"] == "Sommer 74"
    cleared = patch(api, photo, version=2, date_text="").json()
    assert cleared["date_value"] is None
    assert (cleared["date_precision"], cleared["date_approximate"]) == (None, False)
    assert cleared["date_text"] is None


def test_a_part_of_day_is_saved(api: TestClient, db: Session) -> None:
    photo = seed(db, date=day(1980), date_text="1980")
    data = patch(api, photo, date_text="14.6.1974 abends").json()
    assert data["date_value"] == "1974-06-14T19:00:00"
    assert (data["date_precision"], data["date_approximate"]) == ("part_of_day", False)
    response = patch(api, photo, version=2, date_text="Juni 1974 abends")
    assert (response.status_code, response.json()) == (422, {"detail": "part_of_day_needs_day"})
    db.expire_all()
    kept = db.get_one(Photo, photo.id)
    assert (kept.date_value, kept.date_precision) == (dt.datetime(1974, 6, 14, 19), "part_of_day")


@pytest.mark.parametrize(
    ("text", "code"),
    [("31.2.1970", "invalid_date"), ("3.6.2999", "future"), ("whenever", "unrecognised")],
)
def test_rejected_date_saves_nothing(api: TestClient, db: Session, text: str, code: str) -> None:
    photo = seed(db, caption="keep")
    response = patch(api, photo, caption="changed", date_text=text, tags=["new"])
    assert (response.status_code, response.json()) == (422, {"detail": code})
    db.expire_all()
    assert db.get_one(Photo, photo.id).caption == "keep"
    assert db.get_one(Photo, photo.id).version == 1
    assert list(db.scalars(select(ChangeLog))) == []
    assert list(db.scalars(select(Tag))) == []


def test_date_without_a_year_keeps_only_the_text(api: TestClient, db: Session) -> None:
    photo = seed(db, date=day(1970))
    data = patch(api, photo, date_text="13.5.").json()
    assert data["date_value"] is None
    assert data["date_text"] == "13.5."


def test_date_uses_the_album_period_of_the_photo(api: TestClient, db: Session) -> None:
    album = Album(name="A", period_start=dt.date(2005, 1, 1), period_end=dt.date(2006, 12, 31))
    db.add(album)
    db.flush()
    in_album = seed(db)
    db.add(AlbumPhoto(album_id=album.id, photo_id=in_album.id, position=0))
    db.commit()
    assert patch(api, in_album, date_text="5.6.05").json()["date_value"] == "2005-06-05T12:00:00"
    elsewhere = seed(db)
    assert patch(api, elsewhere, date_text="5.6.05").json()["date_value"] == "1905-06-05T12:00:00"


def test_patch_place(api: TestClient, db: Session) -> None:
    photo = seed(db)
    place = {"name": "Rome", "latitude": 41.9, "longitude": 12.5}
    data = patch(api, photo, place=place).json()
    assert (data["place_name"], data["latitude"], data["longitude"]) == ("Rome", 41.9, 12.5)
    data = patch(api, photo, version=2, place={"name": "Paris"}).json()
    assert (data["place_name"], data["latitude"], data["longitude"]) == ("Paris", None, None)
    data = patch(api, photo, version=3, place=None).json()
    assert (data["place_name"], data["latitude"]) == (None, None)


@pytest.mark.parametrize(
    "place",
    [
        {"latitude": 1.0},
        {"longitude": 1.0},
        {"latitude": 91, "longitude": 0},
        {"latitude": 0, "longitude": 181},
    ],
)
def test_place_is_checked(api: TestClient, db: Session, place: dict[str, Any]) -> None:
    photo = seed(db)
    assert patch(api, photo, place=place).status_code == 422
    assert db.get_one(Photo, photo.id).version == 1


def test_tags_are_created_case_insensitively(api: TestClient, db: Session) -> None:
    first, second = seed(db), seed(db)
    data = patch(api, first, tags=["Urlaub", " urlaub ", "Sea"]).json()
    assert [t["name"] for t in data["tags"]] == ["Sea", "Urlaub"]
    data = patch(api, second, tags=["URLAUB"]).json()
    assert [t["name"] for t in data["tags"]] == ["Urlaub"]
    tags = {t.name_key: t.name for t in db.scalars(select(Tag))}
    assert tags == {"urlaub": "Urlaub", "sea": "Sea"}
    cleared = patch(api, second, version=2, tags=[]).json()
    assert cleared["tags"] == []
    changes = db.scalars(select(ChangeLog).where(ChangeLog.field == "tags")).all()
    assert sorted((c.old_value, c.new_value) for c in changes if c.photo_id == second.id) == [
        ([], ["Urlaub"]),
        (["Urlaub"], []),
    ]


def test_albums_are_a_full_set(api: TestClient, db: Session) -> None:
    one, two = Album(name="One"), Album(name="Two")
    db.add_all([one, two])
    other = seed(db)
    photo = seed(db)
    db.flush()
    db.add(AlbumPhoto(album_id=two.id, photo_id=other.id, position=4))
    db.commit()
    data = patch(api, photo, albums=[str(one.id), str(two.id)]).json()
    assert [a["name"] for a in data["albums"]] == ["One", "Two"]
    row = db.get_one(AlbumPhoto, (two.id, photo.id))
    assert row.position == 5
    data = patch(api, photo, version=2, albums=[str(two.id)]).json()
    assert [a["name"] for a in data["albums"]] == ["Two"]
    missing = patch(api, photo, version=3, albums=[str(uuid.uuid4())])
    assert (missing.status_code, missing.json()) == (
        422,
        {"detail": "album_not_found", "album_ids": [missing.json()["album_ids"][0]]},
    )


def test_removing_a_photo_from_an_album_clears_its_cover(api: TestClient, db: Session) -> None:
    album = Album(name="A")
    photo = seed(db)
    db.add(album)
    db.flush()
    db.add(AlbumPhoto(album_id=album.id, photo_id=photo.id, position=0))
    front = db.scalars(select(PhotoSide).where(PhotoSide.photo_id == photo.id)).one()
    album.cover_side_id = front.id
    db.commit()
    patch(api, photo, albums=[])
    db.expire_all()
    assert db.get_one(Album, album.id).cover_side_id is None


def test_stale_version_is_a_conflict_with_the_current_photo(api: TestClient, db: Session) -> None:
    photo = seed(db, caption="a")
    assert patch(api, photo, caption="mine").status_code == 200
    response = patch(api, photo, caption="theirs")
    assert response.status_code == 409
    body = response.json()
    assert body["detail"] == "version_conflict"
    assert (body["current"]["caption"], body["current"]["version"]) == ("mine", 2)
    db.expire_all()
    assert db.get_one(Photo, photo.id).caption == "mine"


def test_patch_of_a_trashed_photo_is_not_found(api: TestClient, db: Session) -> None:
    photo = seed(db, deleted=True)
    assert patch(api, photo, caption="x").status_code == 404
    unknown = api.patch(f"/api/v1/photos/{uuid.uuid4()}", json={"version": 1, "caption": "x"})
    assert unknown.status_code == 404


# --- history and undo ------------------------------------------------------------------------


def history(api: TestClient, photo: Photo) -> list[dict[str, Any]]:
    response = api.get(f"/api/v1/photos/{photo.id}/history")
    assert response.status_code == 200
    return response.json()  # type: ignore[no-any-return]


def test_history_lists_changes_newest_first(api: TestClient, db: Session) -> None:
    photo = seed(db)
    patch(api, photo, caption="one")
    patch(api, photo, version=2, caption="two")
    entries = history(api, photo)
    assert [(e["field"], e["old_value"], e["new_value"]) for e in entries] == [
        ("caption", "one", "two"),
        ("caption", None, "one"),
    ]
    assert entries[0]["changed_by"]["display_name"] == "Editor"
    assert entries[0]["batch_id"] is None


def test_undo_of_a_date_restores_all_four_columns(api: TestClient, db: Session) -> None:
    photo = seed(db, date=day(1980), date_text="1980", date_approximate=False)
    patch(api, photo, date_text="Sommer 74")
    change = history(api, photo)[0]
    response = api.post(f"/api/v1/photos/{photo.id}/undo", json={"change_id": change["id"]})
    assert response.status_code == 200, response.text
    assert response.json()["version"] == 3
    db.expire_all()
    restored = db.get_one(Photo, photo.id)
    assert (
        restored.date_value,
        restored.date_precision,
        restored.date_approximate,
        restored.date_text,
    ) == (day(1980), "day", False, "1980")
    undo = history(api, photo)[0]
    assert (undo["field"], undo["old_value"]["text"], undo["new_value"]["text"]) == (
        "date",
        "Sommer 74",
        "1980",
    )


def test_undo_after_a_later_change_is_refused(api: TestClient, db: Session) -> None:
    photo = seed(db)
    patch(api, photo, caption="one")
    patch(api, photo, version=2, caption="two")
    first = history(api, photo)[1]
    response = api.post(f"/api/v1/photos/{photo.id}/undo", json={"change_id": first["id"]})
    assert (response.status_code, response.json()) == (409, {"detail": "changed_since"})
    db.expire_all()
    assert db.get_one(Photo, photo.id).caption == "two"
    assert db.get_one(Photo, photo.id).version == 3


def test_undo_of_tags_and_albums(api: TestClient, db: Session) -> None:
    album = Album(name="A")
    db.add(album)
    photo = seed(db)
    patch(api, photo, tags=["Sea"], albums=[str(album.id)])
    for change in history(api, photo):
        version = api.get(f"/api/v1/photos/{photo.id}").json()["version"]
        assert version >= 2
        response = api.post(f"/api/v1/photos/{photo.id}/undo", json={"change_id": change["id"]})
        assert response.status_code == 200, response.text
    data = api.get(f"/api/v1/photos/{photo.id}").json()
    assert (data["tags"], data["albums"]) == ([], [])


def test_undo_of_unknown_change_is_not_found(api: TestClient, db: Session) -> None:
    photo, other = seed(db), seed(db)
    patch(api, other, caption="x")
    change = history(api, other)[0]
    for change_id in (uuid.uuid4(), change["id"]):
        response = api.post(f"/api/v1/photos/{photo.id}/undo", json={"change_id": str(change_id)})
        assert response.status_code == 404


# --- bulk ------------------------------------------------------------------------------------


def items(photos: list[Photo], version: int = 1) -> list[dict[str, Any]]:
    return [{"photo_id": str(p.id), "version": version} for p in photos]


def bulk(api: TestClient, photos: list[Photo], **ops: Any) -> Any:
    return api.post("/api/v1/photos/bulk", json={"items": items(photos), "set": ops})


def test_bulk_date_on_30_photos_in_one_request(api: TestClient, db: Session) -> None:
    photos = [seed(db, minutes=n) for n in range(30)]
    response = bulk(api, photos, date_text="Sommer 74")
    assert response.status_code == 200, response.text
    body = response.json()
    assert [i["version"] for i in body["items"]] == [2] * 30
    assert {i["photo_id"] for i in body["items"]} == {str(p.id) for p in photos}
    db.expire_all()
    rows = list(db.scalars(select(Photo)))
    assert {p.date_value for p in rows} == {dt.datetime(1974, 6, 1, 12)}
    changes = list(db.scalars(select(ChangeLog)))
    assert len(changes) == 30
    assert {str(c.batch_id) for c in changes} == {body["batch_id"]}


def test_bulk_trash_30_photos(api: TestClient, db: Session) -> None:
    photos = [seed(db, minutes=n) for n in range(30)]
    keep = seed(db, minutes=99)
    assert bulk(api, photos, trash=True).status_code == 200
    assert ids(page(api)["items"]) == [str(keep.id)]
    db.expire_all()
    trashed = db.get_one(Photo, photos[0].id)
    assert trashed.deleted_at is not None
    assert trashed.deleted_by is not None
    assert list(db.scalars(select(ChangeLog))) == []


def test_bulk_with_one_stale_version_changes_nothing(api: TestClient, db: Session) -> None:
    photos = [seed(db, minutes=n) for n in range(5)]
    assert patch(api, photos[3], caption="x").status_code == 200
    response = bulk(api, photos, date_text="1974", add_tags=["Sea"], trash=True)
    assert response.status_code == 409
    assert response.json() == {
        "detail": "version_conflict",
        "photo_ids": [str(photos[3].id)],
    }
    db.expire_all()
    assert all(p.date_value is None and p.deleted_at is None for p in db.scalars(select(Photo)))
    assert list(db.scalars(select(Tag))) == []
    assert {c.field for c in db.scalars(select(ChangeLog))} == {"caption"}


def test_bulk_rejected_date_changes_nothing(api: TestClient, db: Session) -> None:
    photos = [seed(db) for _ in range(3)]
    response = bulk(api, photos, date_text="whenever", add_tags=["Sea"])
    assert (response.status_code, response.json()) == (422, {"detail": "unrecognised"})
    assert list(db.scalars(select(Tag))) == []


def test_bulk_tags_and_albums(api: TestClient, db: Session) -> None:
    album, other = Album(name="A"), Album(name="B")
    db.add_all([album, other])
    one, two = seed(db), seed(db)
    db.flush()
    db.add(AlbumPhoto(album_id=other.id, photo_id=one.id, position=0))
    db.commit()
    assert (
        bulk(api, [one, two], add_tags=["Sea", "sun"], add_album=str(album.id)).status_code == 200
    )
    assert bulk_version(api, [one, two], remove_tags=["SEA"], remove_album=str(other.id)) == 200
    data = api.get(f"/api/v1/photos/{one.id}").json()
    assert [t["name"] for t in data["tags"]] == ["sun"]
    assert [a["name"] for a in data["albums"]] == ["A"]
    assert [a["name"] for a in api.get(f"/api/v1/photos/{two.id}").json()["albums"]] == ["A"]
    missing = bulk_version(api, [one], 3, add_album=str(uuid.uuid4()))
    assert missing == 422


def bulk_version(api: TestClient, photos: list[Photo], version: int = 2, **ops: Any) -> int:
    body = {"items": items(photos, version), "set": ops}
    return api.post("/api/v1/photos/bulk", json=body).status_code


def test_bulk_rotation_turns_fronts_and_renders_again(api: TestClient, db: Session) -> None:
    photo = seed(db, back=True)
    assert bulk(api, [photo], rotation_delta=270).status_code == 200
    assert bulk_version(api, [photo], rotation_delta=180) == 200
    db.expire_all()
    sides = {s.kind: s for s in db.scalars(select(PhotoSide))}
    assert (sides["front"].rotation, sides["front"].edit_version) == (90, 2)
    assert (sides["back"].rotation, sides["back"].edit_version) == (0, 0)
    jobs = list(db.scalars(select(Job).where(Job.type == "previews.render")))
    assert sorted(j.payload["edit_version"] for j in jobs) == [1, 2]
    assert {j.payload["side_id"] for j in jobs} == {str(sides["front"].id)}
    assert sorted(j.payload["rotation"] for j in jobs) == [90, 270]
    assert all("crop" in j.payload for j in jobs)
    assert {j.dedupe_key for j in jobs} == {f"preview:{sides['front'].id}:{n}" for n in (1, 2)}


@pytest.mark.parametrize(
    "body",
    [
        {"items": [], "set": {"trash": True}},
        {"items": [{"photo_id": str(uuid.uuid4()), "version": 1}], "set": {}},
        {"items": [{"photo_id": str(uuid.uuid4()), "version": 1}], "set": {"rotation_delta": 45}},
        {"items": [{"photo_id": str(uuid.uuid4()), "version": 1}], "set": {"trash": False}},
    ],
)
def test_bulk_body_is_validated(api: TestClient, body: dict[str, Any]) -> None:
    assert api.post("/api/v1/photos/bulk", json=body).status_code == 422


def test_bulk_refuses_a_photo_twice(api: TestClient, db: Session) -> None:
    photo = seed(db)
    body = {"items": items([photo, photo]), "set": {"trash": True}}
    assert api.post("/api/v1/photos/bulk", json=body).status_code == 422


def test_bulk_with_unknown_photo_is_a_conflict(api: TestClient, db: Session) -> None:
    gone = uuid.uuid4()
    body = {"items": [{"photo_id": str(gone), "version": 1}], "set": {"trash": True}}
    response = api.post("/api/v1/photos/bulk", json=body)
    assert (response.status_code, response.json()["photo_ids"]) == (409, [str(gone)])


def test_batch_undo(api: TestClient, db: Session) -> None:
    photos = [seed(db, caption="c") for _ in range(4)]
    batch = bulk(api, photos, date_text="1974", place={"name": "Rome"}).json()["batch_id"]
    response = api.post(f"/api/v1/changes/{batch}/undo")
    assert response.status_code == 200, response.text
    assert [i["version"] for i in response.json()["items"]] == [3] * 4
    db.expire_all()
    for photo in db.scalars(select(Photo)):
        assert (photo.date_value, photo.date_text, photo.place_name) == (None, None, None)
    assert api.post(f"/api/v1/changes/{uuid.uuid4()}/undo").status_code == 404


def test_batch_undo_is_all_or_nothing(api: TestClient, db: Session) -> None:
    photos = [seed(db) for _ in range(3)]
    batch = bulk(api, photos, date_text="1974").json()["batch_id"]
    assert patch(api, photos[1], version=2, date_text="1980").status_code == 200
    response = api.post(f"/api/v1/changes/{batch}/undo")
    assert response.status_code == 409
    assert response.json() == {"detail": "changed_since", "photo_ids": [str(photos[1].id)]}
    db.expire_all()
    assert {p.date_text for p in db.scalars(select(Photo))} == {"1974", "1980"}


def test_batch_undo_of_a_trashed_photo_is_refused(api: TestClient, db: Session) -> None:
    photos = [seed(db) for _ in range(2)]
    batch = bulk(api, photos, date_text="1974").json()["batch_id"]
    assert bulk_version(api, photos[:1], trash=True) == 200
    response = api.post(f"/api/v1/changes/{batch}/undo")
    assert (response.status_code, response.json()["photo_ids"]) == (409, [str(photos[0].id)])


# --- download --------------------------------------------------------------------------------


def test_download_names_the_file_after_date_and_id(
    api: TestClient, db: Session, settings: Settings
) -> None:
    dated, undated = seed(db, date=day(1974, 6, 1)), seed(db)
    missing = seed(db)
    for photo in (dated, undated):
        front = db.scalars(select(PhotoSide).where(PhotoSide.photo_id == photo.id)).one()
        path = settings.data_dir / preview_relpaths(front.id, 0)["full"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"jpeg bytes")
    response = api.get(f"/api/v1/photos/{dated.id}/download")
    assert response.status_code == 200
    assert response.content == b"jpeg bytes"
    assert response.headers["content-type"] == "image/jpeg"
    assert response.headers["content-disposition"] == (
        f'attachment; filename="1974-06-01_{dated.id.hex[-8:]}.jpg"'
    )
    response = api.get(f"/api/v1/photos/{undated.id}/download")
    assert (
        f'filename="undated_{undated.id.hex[-8:]}.jpg"' in response.headers["content-disposition"]
    )
    assert api.get(f"/api/v1/photos/{missing.id}/download").status_code == 404


def test_a_failing_pending_write_is_not_reported_as_a_deleted_tag(db: Session) -> None:
    photo = seed(db)
    photo.origin_album_id = uuid.uuid4()  # no such album: its flush fails
    with pytest.raises(IntegrityError):
        library_history.set_tags(photo, ["Sea"])


def test_photo_tag_rows_follow_the_relationship(api: TestClient, db: Session) -> None:
    photo = seed(db)
    patch(api, photo, tags=["a", "b"])
    patch(api, photo, version=2, tags=["b"])
    assert [r.tag_id for r in db.scalars(select(PhotoTag))] == [
        t.id for t in db.scalars(select(Tag).where(Tag.name_key == "b"))
    ]


def test_invisible_photos_cannot_be_edited(api: TestClient, db: Session) -> None:
    hidden = seed(db, visible=False)
    assert patch(api, hidden, caption="x").status_code == 404
    response = bulk(api, [hidden], trash=True)
    assert (response.status_code, response.json()["photo_ids"]) == (409, [str(hidden.id)])


def test_album_errors_name_the_ids(api: TestClient, db: Session) -> None:
    photo, gone = seed(db), uuid.uuid4()
    response = patch(api, photo, albums=[str(gone)])
    assert (response.status_code, response.json()) == (
        422,
        {"detail": "album_not_found", "album_ids": [str(gone)]},
    )
    response = bulk(api, [photo], add_album=str(gone))
    assert response.json() == {"detail": "album_not_found", "album_ids": [str(gone)]}


def test_undo_of_albums_that_no_longer_exist_is_refused(api: TestClient, db: Session) -> None:
    album = Album(name="A")
    db.add(album)
    photo = seed(db)
    patch(api, photo, albums=[str(album.id)])
    patch(api, photo, version=2, albums=[])
    change = history(api, photo)[0]  # removing the album: undo would put it back
    db.delete(db.get_one(Album, album.id))
    db.commit()
    response = api.post(f"/api/v1/photos/{photo.id}/undo", json={"change_id": change["id"]})
    assert (response.status_code, response.json()) == (409, {"detail": "changed_since"})


def test_undo_of_tags_recreates_a_deleted_tag(api: TestClient, db: Session) -> None:
    photo = seed(db)
    patch(api, photo, tags=["Sea"])
    patch(api, photo, version=2, tags=[])
    change = history(api, photo)[0]
    db.query(Tag).delete()
    db.commit()
    response = api.post(f"/api/v1/photos/{photo.id}/undo", json={"change_id": change["id"]})
    assert response.status_code == 200, response.text
    assert [t["name"] for t in response.json()["tags"]] == ["Sea"]


# --- fix round 1 ------------------------------------------------------------------------------


def encode(value: Any) -> str:
    return base64.urlsafe_b64encode(json.dumps(value).encode()).decode()


@pytest.mark.parametrize(
    "shape",
    [
        [False, None, "2026-01-01T00:00:00+00:00", 5],
        {"a": 1, "b": 2, "c": 3, "d": 4},
        [],
        [False, None, "2026-01-01T00:00:00+00:00"],
        [False, 7, "2026-01-01T00:00:00+00:00", str(uuid.uuid4())],
        [False, None, None, str(uuid.uuid4())],
        ["no", None, "2026-01-01T00:00:00+00:00", str(uuid.uuid4())],
        "text",
        None,
    ],
)
def test_tampered_cursor_is_refused(api: TestClient, db: Session, shape: Any) -> None:
    response = api.get("/api/v1/photos", params={"cursor": encode(shape)})
    assert (response.status_code, response.json()) == (422, {"detail": "invalid_cursor"})


def test_unknown_fields_are_refused(api: TestClient, db: Session) -> None:
    photo = seed(db)
    for body in (
        {"caption": "x", "caption_": "y"},
        {"place": {"name": "Rome", "altitude": 3}},
    ):
        assert patch(api, photo, **body).status_code == 422
    for ops in ({"trash": True, "delete": True}, {"place": {"nme": "Rome"}}):
        assert bulk(api, [photo], **ops).status_code == 422
    odd_item = {
        "items": [{"photo_id": str(photo.id), "version": 1, "x": 1}],
        "set": {"trash": True},
    }
    odd_body = {"items": items([photo]), "set": {"trash": True}, "extra": 1}
    for odd in (odd_item, odd_body):
        assert api.post("/api/v1/photos/bulk", json=odd).status_code == 422
    assert db.get_one(Photo, photo.id).version == 1


def test_resolve_tags_reuses_a_tag_created_in_between(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    db.add(Tag(name="Sea", name_key="sea"))
    db.commit()
    real = library_history._existing
    calls: list[int] = []

    def stale(session: Session, keys: Any) -> Any:
        calls.append(1)  # the first look is blind to the tag, as if it was created just after
        return {} if len(calls) == 1 else real(session, keys)

    monkeypatch.setattr(library_history, "_existing", stale)
    tags = library_history.resolve_tags(db, ["SEA", "Zoo", "sea"])
    db.commit()
    assert sorted(t.name for t in tags) == ["Sea", "Zoo"]
    assert sorted(t.name for t in db.scalars(select(Tag))) == ["Sea", "Zoo"]


def test_resolve_tags_creates_missing_tags_once(db: Session) -> None:
    first = library_history.resolve_tags(db, ["Zoo", "ant", "zoo"])
    again = library_history.resolve_tags(db, ["ANT", "Zoo"])
    db.commit()
    assert {t.id for t in first} == {t.id for t in again}
    assert sorted(t.name for t in db.scalars(select(Tag))) == ["Zoo", "ant"]


def test_attaching_a_tag_deleted_meanwhile_is_a_conflict(
    api: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    photo = seed(db)
    db.add(Tag(name="Sea", name_key="sea"))
    db.commit()
    real = library_history._existing

    def deleted_after_the_read(session: Session, keys: Any) -> Any:
        found = real(session, keys)
        session.execute(delete(Tag).execution_options(synchronize_session=False))
        return found

    monkeypatch.setattr(library_history, "_existing", deleted_after_the_read)
    response = patch(api, photo, tags=["Sea"])
    assert (response.status_code, response.json()) == (409, {"detail": "tag_gone"})
    db.expire_all()
    assert db.get_one(Photo, photo.id).version == 1
    assert db.scalars(select(PhotoTag)).all() == []


def test_single_undo_is_not_a_batch(api: TestClient, db: Session) -> None:
    photo = seed(db)
    patch(api, photo, caption="one")
    change = history(api, photo)[0]
    response = api.post(f"/api/v1/photos/{photo.id}/undo", json={"change_id": change["id"]})
    assert response.status_code == 200
    assert history(api, photo)[0]["batch_id"] is None


def test_undo_reads_the_change_under_the_lock(
    api: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    photo = seed(db)
    patch(api, photo, caption="one")
    change = history(api, photo)[0]
    real = photos.lock_photos

    def lock_then_lose_the_change(session: Session, wanted: Any) -> Any:
        db.query(ChangeLog).delete()  # gone before the lock is granted
        db.commit()
        return real(session, wanted)

    monkeypatch.setattr(photos, "lock_photos", lock_then_lose_the_change)
    response = api.post(f"/api/v1/photos/{photo.id}/undo", json={"change_id": change["id"]})
    assert response.status_code == 404
    db.expire_all()
    assert db.get_one(Photo, photo.id).caption == "one"


def test_clearing_a_cover_bumps_the_album_version(api: TestClient, db: Session) -> None:
    album, other = Album(name="A"), Album(name="B")
    photo = seed(db)
    db.add_all([album, other])
    db.flush()
    db.add_all(
        [
            AlbumPhoto(album_id=album.id, photo_id=photo.id, position=0),
            AlbumPhoto(album_id=other.id, photo_id=photo.id, position=0),
        ]
    )
    front = db.scalars(select(PhotoSide).where(PhotoSide.photo_id == photo.id)).one()
    album.cover_side_id = front.id
    db.commit()
    patch(api, photo, albums=[str(other.id)])
    db.expire_all()
    assert (db.get_one(Album, album.id).cover_side_id, db.get_one(Album, album.id).version) == (
        None,
        2,
    )
    assert db.get_one(Album, other.id).version == 1


def test_undo_of_a_crop_renders_again(api: TestClient, db: Session) -> None:
    photo = seed(db)
    front = db.scalars(select(PhotoSide).where(PhotoSide.photo_id == photo.id)).one()
    quad = [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]]
    assert side_edit(api, front, crop=quad, version=1).status_code == 200
    change = history(api, photo)[0]
    response = api.post(f"/api/v1/photos/{photo.id}/undo", json={"change_id": change["id"]})
    assert response.status_code == 200, response.text
    db.expire_all()
    front = db.get_one(PhotoSide, front.id)
    assert (front.crop, front.edit_version, front.crop_origin) == (None, 2, "manual")
    jobs = {j.payload["edit_version"]: j for j in db.scalars(select(Job))}
    assert jobs[2].payload["crop"] is None and jobs[2].payload["rotation"] == 0
    assert jobs[1].payload["crop"] == quad
    assert {j.dedupe_key for j in jobs.values()} == {f"preview:{front.id}:{n}" for n in (1, 2)}


def test_bulk_leaving_an_album_clears_its_cover(api: TestClient, db: Session) -> None:
    album, photo = Album(name="A"), seed(db)
    db.add(album)
    db.flush()
    db.add(AlbumPhoto(album_id=album.id, photo_id=photo.id, position=0))
    front = db.scalars(select(PhotoSide).where(PhotoSide.photo_id == photo.id)).one()
    album.cover_side_id = front.id
    db.commit()
    assert bulk(api, [photo], remove_album=str(album.id)).status_code == 200
    db.expire_all()
    assert (db.get_one(Album, album.id).cover_side_id, db.get_one(Album, album.id).version) == (
        None,
        2,
    )


# --- download of an edited side ----------------------------------------------------------------


def side_edit(api: TestClient, side: PhotoSide, **body: Any) -> Any:
    return api.patch(f"/api/v1/sides/{side.id}", json=body)


def put_full(settings: Settings, side: PhotoSide, version: int, content: bytes) -> None:
    path = settings.data_dir / preview_relpaths(side.id, version)["full"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def test_download_serves_the_last_render_while_the_new_one_is_queued(
    api: TestClient, db: Session, settings: Settings
) -> None:
    photo = seed(db)
    front = db.scalars(select(PhotoSide).where(PhotoSide.photo_id == photo.id)).one()
    put_full(settings, front, 0, b"before")
    assert side_edit(api, front, rotation=90, version=1).status_code == 200
    response = api.get(f"/api/v1/photos/{photo.id}/download")
    assert (response.status_code, response.content) == (200, b"before")
    assert response.headers["content-length"] == str(len(b"before"))
    cached = api.get(
        f"/api/v1/photos/{photo.id}/download", headers={"If-None-Match": response.headers["etag"]}
    )
    assert (cached.status_code, cached.content) == (304, b"")
    put_full(settings, front, 1, b"after")
    assert api.get(f"/api/v1/photos/{photo.id}/download").content == b"after"


def test_download_skips_a_file_that_vanished(
    api: TestClient, db: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    photo = seed(db)
    front = db.scalars(select(PhotoSide).where(PhotoSide.photo_id == photo.id)).one()
    put_full(settings, front, 0, b"kept")
    gone = settings.data_dir / "gone.jpg"
    real = settings.data_dir / preview_relpaths(front.id, 0)["full"]
    monkeypatch.setattr(photo_routes, "candidates", lambda *_: iter([gone, real]))
    response = api.get(f"/api/v1/photos/{photo.id}/download")
    assert (response.status_code, response.content) == (200, b"kept")
