from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.modelhelpers import add_photo, add_reader, add_side
from umseitig.config import Settings
from umseitig.library.history import join_album
from umseitig.models import Album, Job, Reading

URL = "/api/v1/ai/analyse"


@pytest.fixture
def editor(login_as: Callable[[str], TestClient]) -> TestClient:
    return login_as("editor")


def types(db: Session) -> list[str]:
    db.expire_all()
    return sorted(db.scalars(select(Job.type).where(Job.type.like("ai.%"))))


def test_analyse_photos(editor: TestClient, db: Session, settings: Settings) -> None:
    photo, _, _ = add_photo(db, settings)
    other, _, _ = add_photo(db, settings)
    add_reader(db)
    response = editor.post(URL, json={"photo_ids": [str(photo.id)]})
    assert response.status_code == 200
    assert response.json() == {"queued": 2}
    assert types(db) == ["ai.read_back", "ai.read_front"]
    assert other.id != photo.id


def test_analyse_again_reads_what_was_read_before(
    editor: TestClient, db: Session, settings: Settings
) -> None:
    photo, front, back = add_photo(db, settings)
    add_reader(db)
    db.add(
        Reading(
            side_id=back.id,
            task="back",
            reader_slot="reader_1",
            model="m",
            prompt_version="back-1",
            edit_version=0,
        )
    )
    db.commit()
    assert editor.post(URL, json={"photo_ids": [str(photo.id)]}).json() == {"queued": 2}
    assert editor.post(URL, json={"photo_ids": [str(photo.id)]}).json() == {"queued": 2}
    assert len(types(db)) == 2  # still queued: the same jobs


def test_analyse_album_with_its_envelope(
    editor: TestClient, db: Session, settings: Settings
) -> None:
    album = Album(name="A")
    db.add(album)
    db.flush()
    photo, _, _ = add_photo(db, settings)
    add_photo(db, settings)  # not in the album
    join_album(db, album.id, [photo.id])
    album.envelope_side_id = add_side(db, settings, "envelope", None).id
    db.commit()
    add_reader(db)
    assert editor.post(URL, json={"album_id": str(album.id)}).json() == {"queued": 3}
    assert types(db) == ["ai.read_back", "ai.read_envelope", "ai.read_front"]


def test_analyse_all(editor: TestClient, db: Session, settings: Settings) -> None:
    add_photo(db, settings)
    add_photo(db, settings)
    add_photo(db, settings, visible=False)
    add_reader(db)
    assert editor.post(URL, json={"all": True}).json() == {"queued": 4}


def test_analyse_needs_exactly_one_target(editor: TestClient) -> None:
    for body in (
        {},
        {"all": False},
        {"all": True, "album_id": "00000000-0000-0000-0000-000000000001"},
    ):
        assert editor.post(URL, json=body).status_code == 422


def test_unknown_album(editor: TestClient) -> None:
    body: dict[str, Any] = {"album_id": "00000000-0000-0000-0000-000000000001"}
    assert editor.post(URL, json=body).status_code == 404


def test_analyse_without_reader_queues_nothing(
    editor: TestClient, db: Session, settings: Settings
) -> None:
    add_photo(db, settings)
    assert editor.post(URL, json={"all": True}).json() == {"queued": 0}


def test_analyse_is_for_editors(login_as: Callable[[str], TestClient]) -> None:
    assert login_as("viewer").post(URL, json={"all": True}).status_code == 403
