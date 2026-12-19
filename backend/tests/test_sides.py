import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid7

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from umseitig.config import Settings
from umseitig.jobs.queue import Priority
from umseitig.library import sides
from umseitig.library.sides import validate_quad
from umseitig.models import Album, ChangeLog, Job, Photo, PhotoSide, SourceFile
from umseitig.storage import previews
from umseitig.storage.originals import store_original
from umseitig.storage.previews import preview_relpaths, raw_relpath, render_previews

PIXELS = 200_000_000
SIZE = (400, 300)
RECT = [[0.1, 0.2], [0.9, 0.2], [0.9, 0.8], [0.1, 0.8]]
RIGHT_HALF = [[0.5, 0.0], [1.0, 0.0], [1.0, 1.0], [0.5, 1.0]]
TRAPEZOID = [[0.2, 0.0], [0.8, 0.0], [1.0, 1.0], [0.0, 1.0]]


@dataclass
class Scene:
    settings: Settings
    db: Session
    root: Path

    def source(self, kind: str = "png") -> SourceFile:
        path = self.root / f"{uuid7()}.{kind}"
        image = Image.new("RGB", SIZE, (255, 0, 0))  # left half red, right half blue
        image.paste((0, 0, 255), (SIZE[0] // 2, 0, SIZE[0], SIZE[1]))
        media_type = "image/png"
        if kind == "jpg":
            # stored portrait with orientation 6: shown turned clockwise, so landscape again,
            # with the red top half on the right
            media_type = "image/jpeg"
            image = Image.new("RGB", (SIZE[1], SIZE[0]), (0, 0, 255))
            image.paste((255, 0, 0), (0, 0, SIZE[1], SIZE[0] // 2))
            exif = Image.Exif()
            exif[0x0112] = 6
            image.save(path, quality=100, subsampling=0, exif=exif)
        elif kind == "tif":
            media_type = "image/tiff"
            green = Image.new("RGB", SIZE, (0, 255, 0))
            green.save(path, save_all=True, append_images=[image])
        else:
            image.save(path)
        stored = store_original(self.settings.data_dir, path, max_bytes=1 << 30)
        file = SourceFile(
            channel="upload",
            original_name=path.name,
            state="imported",
            sha256=stored.sha256,
            stored_relpath=stored.relpath,
            media_type=media_type,
        )
        self.db.add(file)
        self.db.flush()
        return file

    def side(
        self,
        kind: str,
        photo: Photo | None,
        source: str = "png",
        page_index: int = 0,
        **fields: Any,
    ) -> PhotoSide:
        side = PhotoSide(
            source_file_id=self.source(source).id,
            page_index=page_index,
            photo_id=photo.id if photo else None,
            kind=kind,
            width=SIZE[0],
            height=SIZE[1],
            **fields,
        )
        self.db.add(side)
        self.db.flush()
        return side

    def photo(
        self, source: str = "png", page_index: int = 0, **fields: Any
    ) -> tuple[Photo, PhotoSide, PhotoSide]:
        photo = Photo(visible=fields.pop("visible", True), **fields)
        self.db.add(photo)
        self.db.flush()
        front = self.side("front", photo, source=source, page_index=page_index)
        back = self.side("back", photo)
        self.db.commit()
        return photo, front, back

    def render(self, side: PhotoSide, edit_version: int, **edits: Any) -> None:
        file = self.db.get_one(SourceFile, side.source_file_id)
        assert file.stored_relpath is not None
        render_previews(
            self.settings.data_dir,
            file.stored_relpath,
            side.id,
            edit_version,
            max_pixels=PIXELS,
            media_type=file.media_type or "",
            page_index=side.page_index,
            **edits,
        )

    def path(self, side: PhotoSide, edit_version: int, key: str = "full") -> Path:
        return self.settings.data_dir / preview_relpaths(side.id, edit_version)[key]


@pytest.fixture
def scene(settings: Settings, db: Session, tmp_path: Path) -> Scene:
    (tmp_path / "src").mkdir()
    return Scene(settings, db, tmp_path / "src")


def size_of(path: Path) -> tuple[int, int]:
    with Image.open(path) as image:
        return image.size


def color_at(path: Path, x: int, y: int) -> tuple[int, ...]:
    with Image.open(path) as image:
        pixel = image.convert("RGB").getpixel((x, y))
    assert isinstance(pixel, tuple)
    return pixel


@pytest.mark.parametrize(
    ("rotation", "crop", "expected"),
    [
        (0, None, SIZE),
        (90, None, (300, 400)),
        (180, None, SIZE),
        (270, None, (300, 400)),
        (0, RECT, (320, 180)),
        (90, RECT, (180, 320)),
        (0, TRAPEZOID, (400, round(math.hypot(80, 300)))),
    ],
)
def test_rendered_size(
    scene: Scene,
    rotation: int,
    crop: list[list[float]] | None,
    expected: tuple[int, int],
) -> None:
    _, front, _ = scene.photo()
    scene.render(front, 1, rotation=rotation, crop=crop)
    assert size_of(scene.path(front, 1)) == expected


def test_crop_takes_the_quad_and_rotation_turns_clockwise(scene: Scene) -> None:
    _, front, _ = scene.photo()
    scene.render(front, 1, crop=RIGHT_HALF)
    assert size_of(scene.path(front, 1)) == (200, 300)
    assert color_at(scene.path(front, 1), 100, 150)[2] > 200  # the right half is blue

    scene.render(front, 2, rotation=90)
    top, bottom = color_at(scene.path(front, 2), 150, 100), color_at(scene.path(front, 2), 150, 300)
    assert (top[0] > 200, bottom[2] > 200) == (True, True)  # red left edge now on top


def test_raw_is_written_when_missing_and_not_rewritten(scene: Scene) -> None:
    _, front, back = scene.photo()
    scene.render(front, 0, rotation=90, crop=RECT)
    raw = scene.settings.data_dir / raw_relpath(front.id)
    assert size_of(raw) == SIZE
    assert size_of(scene.path(front, 0)) == (180, 320)
    before = raw.stat().st_mtime_ns
    scene.render(front, 1, rotation=180)
    assert raw.stat().st_mtime_ns == before

    # a side rendered before raw copies existed gets one with its next render
    scene.render(back, 3, rotation=90)
    assert size_of(scene.settings.data_dir / raw_relpath(back.id)) == SIZE


def test_older_versions_are_deleted_after_a_render(scene: Scene) -> None:
    _, front, _ = scene.photo()
    scene.render(front, 0)
    scene.render(front, 1, rotation=90)
    scene.render(front, 2, rotation=180)
    assert not any(scene.path(front, 0, k).exists() for k in ("400", "2048", "full"))
    assert not any(scene.path(front, 1, k).exists() for k in ("400", "2048", "full"))
    assert all(scene.path(front, 2, k).is_file() for k in ("400", "2048", "full"))
    assert (scene.settings.data_dir / raw_relpath(front.id)).is_file()
    # a late render of an older version never deletes a newer one, and removes its own output
    scene.render(front, 1)
    assert not any(scene.path(front, 1, k).exists() for k in ("400", "2048", "full"))
    assert all(scene.path(front, 2, k).is_file() for k in ("400", "2048", "full"))
    scene.render(front, 3)
    assert not scene.path(front, 2).exists()


def test_render_job_without_a_side_does_nothing(
    scene: Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(previews, "get_settings", lambda: scene.settings)
    file = scene.source()
    scene.db.commit()
    gone = uuid7()
    previews.render_job({"relpath": file.stored_relpath, "side_id": str(gone), "edit_version": 0})
    assert not (scene.settings.data_dir / raw_relpath(gone)).exists()
    assert not scene.path(PhotoSide(id=gone), 0).exists()


def fetch(client: TestClient, side: PhotoSide, size: str = "400", query: str = "") -> Any:
    return client.get(f"/api/v1/sides/{side.id}/preview/{size}{query}")


def test_preview_falls_back_to_the_newest_existing_version(
    scene: Scene, login_as: Callable[[str], TestClient]
) -> None:
    client = login_as("viewer")
    _, front, _ = scene.photo()
    front.edit_version = 3
    scene.db.commit()
    assert fetch(client, front).json() == {"detail": "preview_pending"}
    scene.render(front, 1)
    scene.render(front, 2, rotation=90)
    newest = scene.path(front, 2, "400").read_bytes()
    # version 3 is still being rendered
    pending = fetch(client, front)
    assert (pending.status_code, pending.content) == (200, newest)
    assert pending.headers["cache-control"] == "private, no-cache"
    assert fetch(client, front, query="?v=3").content == newest
    assert fetch(client, front, "2048").content == scene.path(front, 2, "2048").read_bytes()
    scene.render(front, 3, rotation=180)
    exact = fetch(client, front, query="?v=3")
    assert exact.content == scene.path(front, 3, "400").read_bytes() != newest
    assert exact.headers["cache-control"] == "private, max-age=31536000, immutable"


@pytest.mark.parametrize(
    ("case", "viewer_status"),
    [
        ("visible_front", 200),
        ("visible_back", 200),
        ("not_visible", 404),
        ("trashed", 404),
        ("discarded", 404),
        ("pending", 404),
        ("envelope", 200),
        ("cover_of_trashed_photo", 404),
        ("cover_of_hidden_photo", 404),
        ("cover_of_visible_photo", 200),
        ("envelope_as_cover", 200),
        ("envelope_of_no_album", 404),
    ],
)
def test_viewer_access(
    scene: Scene,
    login_as: Callable[[str], TestClient],
    case: str,
    viewer_status: int,
) -> None:
    photo, front, back = scene.photo(visible=case not in ("not_visible", "cover_of_hidden_photo"))
    side = {"visible_back": back}.get(case, front)
    if case in ("trashed", "cover_of_trashed_photo"):
        photo.deleted_at = datetime.now(UTC)
    if case == "discarded":
        front.discarded_at = datetime.now(UTC)
    if case == "pending":
        side = scene.side("pending", None)
    if case in ("envelope", "envelope_of_no_album"):
        side = scene.side("envelope", None)
        if case == "envelope":
            scene.db.add(Album(name="A", envelope_side_id=side.id))
    if case in ("cover_of_trashed_photo", "cover_of_hidden_photo", "cover_of_visible_photo"):
        scene.db.add(Album(name="A", cover_side_id=front.id))
    if case == "envelope_as_cover":
        side = scene.side("envelope", None)
        scene.db.add(Album(name="A", cover_side_id=side.id))
    scene.db.commit()
    for key in ("400", "2048"):
        target = scene.path(side, side.edit_version, key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"x")
    viewer = login_as("viewer")
    shown = fetch(viewer, side)
    assert shown.status_code == viewer_status
    assert viewer.get(f"/api/v1/sides/{side.id}/raw").status_code == 403
    editor = login_as("editor")
    assert fetch(editor, side).status_code == 200  # also discarded ones: the trash lists them
    if viewer_status == 404:
        assert shown.json() == {"detail": "not_found"}


def test_raw_is_for_editors(scene: Scene, login_as: Callable[[str], TestClient]) -> None:
    _, front, _ = scene.photo()
    scene.render(front, 0)
    assert login_as("viewer").get(f"/api/v1/sides/{front.id}/raw").status_code == 403
    editor = login_as("editor")
    raw = editor.get(f"/api/v1/sides/{front.id}/raw")
    assert raw.status_code == 200
    assert raw.content == (scene.settings.data_dir / raw_relpath(front.id)).read_bytes()
    _, other, _ = scene.photo()
    assert editor.get(f"/api/v1/sides/{other.id}/raw").json() == {"detail": "preview_pending"}
    assert editor.get(f"/api/v1/sides/{uuid7()}/raw").status_code == 404


def patch(client: TestClient, side: PhotoSide, body: dict[str, Any]) -> Any:
    return client.patch(f"/api/v1/sides/{side.id}", json=body)


def test_patch_rotates_crops_logs_and_enqueues(
    scene: Scene, login_as: Callable[[str], TestClient]
) -> None:
    client = login_as("editor")
    photo, front, back = scene.photo()
    response = patch(client, front, {"rotation": 90, "crop": RECT, "version": photo.version})
    assert response.status_code == 200
    assert response.json() == {
        "id": str(front.id),
        "kind": "front",
        "photo_id": str(photo.id),
        "rotation": 90,
        "crop": RECT,
        "crop_origin": "manual",
        "edit_version": 1,
        "photo_version": 2,
    }
    scene.db.expire_all()
    assert scene.db.get_one(Photo, photo.id).version == 2
    assert scene.db.get_one(PhotoSide, back.id).edit_version == 0
    logged = {
        (c.field, str(c.old_value), str(c.new_value))
        for c in scene.db.scalars(select(ChangeLog).where(ChangeLog.photo_id == photo.id))
    }
    assert logged == {
        ("front.rotation", "0", "90"),
        ("front.crop", "None", str(RECT)),
    }
    job = scene.db.scalars(select(Job)).one()
    file = scene.db.get_one(SourceFile, front.source_file_id)
    assert (job.type, job.priority, job.dedupe_key) == (
        "previews.render",
        Priority.PREVIEW,
        f"preview:{front.id}:1",
    )
    assert job.payload == {
        "relpath": file.stored_relpath,
        "side_id": str(front.id),
        "edit_version": 1,
        "media_type": "image/png",
        "page_index": 0,
        "rotation": 90,
        "crop": RECT,
    }

    # rotation alone leaves the crop and its origin; crop null clears the crop
    again = patch(client, front, {"rotation": 180, "version": 2}).json()
    assert (again["rotation"], again["crop"], again["edit_version"], again["photo_version"]) == (
        180,
        RECT,
        2,
        3,
    )
    cleared = patch(client, front, {"crop": None, "version": 3}).json()
    assert (cleared["rotation"], cleared["crop"], cleared["edit_version"]) == (180, None, 3)

    # the back is its own side with its own fields
    flipped = patch(client, back, {"rotation": 270, "version": 4}).json()
    assert (flipped["kind"], flipped["edit_version"], flipped["photo_version"]) == ("back", 1, 5)
    scene.db.expire_all()
    fields = scene.db.scalars(select(ChangeLog.field).where(ChangeLog.photo_id == photo.id)).all()
    assert "back.rotation" in fields


def test_patch_that_changes_nothing_keeps_versions(
    scene: Scene, login_as: Callable[[str], TestClient]
) -> None:
    client = login_as("editor")
    photo, front, _ = scene.photo()
    response = patch(client, front, {"rotation": 0, "version": 1})
    assert response.status_code == 200
    assert (response.json()["photo_version"], response.json()["edit_version"]) == (1, 0)
    assert scene.db.scalars(select(Job)).all() == []
    assert patch(client, front, {"rotation": 0, "version": 7}).status_code == 409


@pytest.mark.parametrize("crop", [None, RECT])
def test_sending_the_crop_of_an_unsure_side_confirms_it(
    scene: Scene, login_as: Callable[[str], TestClient], crop: list[list[float]] | None
) -> None:
    client = login_as("editor")
    photo, front, _ = scene.photo()
    front.crop, front.crop_origin = crop, "unsure"
    scene.db.commit()
    response = patch(client, front, {"crop": crop, "version": photo.version})
    assert response.status_code == 200
    assert response.json()["crop_origin"] == "manual"
    assert (response.json()["photo_version"], response.json()["edit_version"]) == (2, 0)
    scene.db.expire_all()
    assert scene.db.get_one(PhotoSide, front.id).crop == crop
    assert scene.db.scalars(select(Job)).all() == []
    assert scene.db.scalars(select(ChangeLog)).all() == []


def test_a_rotation_alone_does_not_confirm_an_unsure_crop(
    scene: Scene, login_as: Callable[[str], TestClient]
) -> None:
    client = login_as("editor")
    photo, front, _ = scene.photo()
    front.crop_origin = "unsure"
    scene.db.commit()
    response = patch(client, front, {"rotation": 90, "version": photo.version})
    assert response.json()["crop_origin"] == "unsure"


def test_sending_the_crop_of_a_sure_side_changes_nothing(
    scene: Scene, login_as: Callable[[str], TestClient]
) -> None:
    client = login_as("editor")
    photo, front, _ = scene.photo()
    front.crop, front.crop_origin = RECT, "auto"
    scene.db.commit()
    response = patch(client, front, {"crop": RECT, "version": photo.version})
    assert (response.json()["crop_origin"], response.json()["photo_version"]) == ("auto", 1)


def test_patch_with_a_stale_version_changes_nothing(
    scene: Scene, login_as: Callable[[str], TestClient]
) -> None:
    client = login_as("editor")
    photo, front, _ = scene.photo()
    assert patch(client, front, {"rotation": 90, "version": 1}).status_code == 200
    stale = patch(client, front, {"rotation": 180, "version": 1})
    assert (stale.status_code, stale.json()) == (409, {"detail": "version_conflict"})
    scene.db.expire_all()
    side = scene.db.get_one(PhotoSide, front.id)
    assert (side.rotation, side.edit_version, scene.db.get_one(Photo, photo.id).version) == (
        90,
        1,
        2,
    )
    assert len(scene.db.scalars(select(Job)).all()) == 1
    assert len(scene.db.scalars(select(ChangeLog)).all()) == 1


@pytest.mark.parametrize("case", ["trashed", "pending", "envelope", "discarded", "unknown"])
def test_patch_needs_a_side_of_a_live_photo(
    scene: Scene, login_as: Callable[[str], TestClient], case: str
) -> None:
    client = login_as("editor")
    photo, front, _ = scene.photo()
    side = front
    if case == "trashed":
        photo.deleted_at = datetime.now(UTC)
    elif case == "pending":
        side = scene.side("pending", None)
    elif case == "envelope":
        side = scene.side("envelope", None)
    elif case == "discarded":
        side = scene.side("pending", None, discarded_at=datetime.now(UTC))
    scene.db.commit()
    if case == "unknown":
        side = PhotoSide(id=uuid7())
    response = patch(client, side, {"rotation": 90, "version": 1})
    assert (response.status_code, response.json()) == (404, {"detail": "not_found"})


@pytest.mark.parametrize(
    "body",
    [
        {"version": 1},
        {"rotation": 45, "version": 1},
        {"rotation": None, "version": 1},
        {"crop": RECT[:3], "version": 1},
        {"crop": [*RECT[:3], [0.1]], "version": 1},
        {"crop": [[-0.1, 0.2], *RECT[1:]], "version": 1},
        {"crop": [[0.1, 0.2], [1.2, 0.2], *RECT[2:]], "version": 1},
        {"crop": [[0.1, 0.2], [0.1, 0.2], [0.9, 0.8], [0.1, 0.8]], "version": 1},
        {"crop": [[0.1, 0.2], [0.5, 0.2], [0.9, 0.2], [0.5, 0.8]], "version": 1},
        {"crop": [RECT[0], RECT[3], RECT[2], RECT[1]], "version": 1},
        {"crop": [[0, 0], [1, 1], [1, 0], [0, 1]], "version": 1},
        {"crop": [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.8, 0.2]], "version": 1},
        {"crop": [[0.1, 0.1], [0.19, 0.1], [0.19, 0.19], [0.1, 0.19]], "version": 1},
        {"crop": [[0.1, 0.1], [0.9, 0.1], [0.5, 0.3], [0.9, 0.9]], "version": 1},
        {"crop": RECT},
    ],
)
def test_patch_rejects_bad_input(
    scene: Scene, login_as: Callable[[str], TestClient], body: dict[str, Any]
) -> None:
    client = login_as("editor")
    _, front, _ = scene.photo()
    assert patch(client, front, body).status_code == 422
    assert scene.db.scalars(select(Job)).all() == []


def test_patch_accepts_a_skewed_convex_quad(
    scene: Scene, login_as: Callable[[str], TestClient]
) -> None:
    client = login_as("editor")
    _, front, _ = scene.photo()
    quad = [[0.1, 0.1], [0.9, 0.2], [0.8, 0.9], [0.0, 0.7]]
    assert patch(client, front, {"crop": quad, "version": 1}).status_code == 200


def test_patch_is_for_editors(scene: Scene, login_as: Callable[[str], TestClient]) -> None:
    _, front, _ = scene.photo()
    assert patch(login_as("viewer"), front, {"rotation": 90, "version": 1}).status_code == 403


def test_a_queued_render_applies_the_edit(
    scene: Scene, login_as: Callable[[str], TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(previews, "get_settings", lambda: scene.settings)
    client = login_as("editor")
    _, front, _ = scene.photo()
    scene.render(front, 0)
    assert (
        patch(client, front, {"crop": RIGHT_HALF, "rotation": 90, "version": 1}).status_code == 200
    )
    job = scene.db.scalars(select(Job)).one()
    previews.render_job(job.payload)
    assert size_of(scene.path(front, 1)) == (300, 200)
    assert not scene.path(front, 0).exists()
    assert UUID(job.payload["side_id"]) == front.id


def test_discarded_sides_are_for_editors_and_admins(
    scene: Scene, login_as: Callable[[str], TestClient]
) -> None:
    _, front, _ = scene.photo()
    front.discarded_at = datetime.now(UTC)
    scene.db.commit()
    scene.render(front, 0)
    statuses = [fetch(login_as(role), front).status_code for role in ("viewer", "editor", "admin")]
    assert statuses == [404, 200, 200]


def test_raw_of_a_side_without_one_queues_a_render(
    scene: Scene, login_as: Callable[[str], TestClient]
) -> None:
    client = login_as("editor")
    _, front, _ = scene.photo()
    front.edit_version, front.rotation, front.crop = 2, 90, RECT
    scene.db.commit()
    for _ in range(2):
        response = client.get(f"/api/v1/sides/{front.id}/raw")
        assert (response.status_code, response.json()) == (404, {"detail": "preview_pending"})
    scene.db.expire_all()
    job = scene.db.scalars(select(Job)).one()  # the second request found the first one's job
    file = scene.db.get_one(SourceFile, front.source_file_id)
    assert (job.type, job.priority, job.dedupe_key) == (
        "previews.render",
        Priority.PREVIEW,
        f"preview:{front.id}:2",
    )
    assert job.payload == {
        "relpath": file.stored_relpath,
        "side_id": str(front.id),
        "edit_version": 2,
        "media_type": "image/png",
        "page_index": 0,
        "rotation": 90,
        "crop": RECT,
    }


def test_a_viewer_does_not_queue_anything(
    scene: Scene, login_as: Callable[[str], TestClient]
) -> None:
    _, front, _ = scene.photo()
    assert login_as("viewer").get(f"/api/v1/sides/{front.id}/raw").status_code == 403
    assert scene.db.scalars(select(Job)).all() == []


def test_crop_corners_are_kept_as_sent() -> None:
    turned = [[1.0, 0.0], [1.0, 1.0], [0.0, 1.0], [0.0, 0.0]]
    assert validate_quad(turned) == turned
    with pytest.raises(ValueError, match="clockwise"):
        validate_quad([[0, 0], [0, 1], [1, 1], [1, 0]])


def test_the_first_corner_is_the_top_left_of_the_output(
    scene: Scene, login_as: Callable[[str], TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(previews, "get_settings", lambda: scene.settings)
    client = login_as("editor")
    _, front, _ = scene.photo()
    turned = [[1, 0], [1, 1], [0, 1], [0, 0]]
    response = patch(client, front, {"crop": turned, "version": 1})
    assert (response.status_code, response.json()["crop"]) == (200, turned)
    previews.render_job(scene.db.scalars(select(Job)).one().payload)
    path = scene.path(front, 1)
    assert size_of(path) == (300, 400)  # the 400 x 300 image turned by 90 degrees
    assert color_at(path, 150, 50)[2] > 200  # the blue right half is now on top
    assert color_at(path, 150, 350)[0] > 200  # and the red left half at the bottom


def test_the_crop_field_documents_the_corner_order() -> None:
    description = sides.SideEditIn.model_json_schema()["properties"]["crop"]["description"]
    assert "top-left" in description and "clockwise" in description


def test_a_fallback_survives_the_newest_file_being_deleted_meanwhile(
    scene: Scene, login_as: Callable[[str], TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    client = login_as("viewer")
    _, front, _ = scene.photo()
    front.edit_version = 3
    scene.db.commit()
    scene.render(front, 2, rotation=90)
    older = b"older"  # a render prunes older versions, so plant the file it would have left
    scene.path(front, 1, "400").write_bytes(older)
    real = previews.existing_versions

    def listed_then_pruned(data_dir: Path, side_id: UUID) -> dict[int, list[Path]]:
        found = real(data_dir, side_id)
        for path in found[max(found)]:  # a render of a newer version finishes just now
            path.unlink()
        return found

    monkeypatch.setattr(previews, "existing_versions", listed_then_pruned)
    served = fetch(client, front, query="?v=3")
    assert (served.status_code, served.content) == (200, older)


def test_a_preview_whose_every_file_vanished_is_pending(
    scene: Scene, login_as: Callable[[str], TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    client = login_as("viewer")
    _, front, _ = scene.photo()
    scene.render(front, 1)
    real = previews.existing_versions

    def listed_then_pruned(data_dir: Path, side_id: UUID) -> dict[int, list[Path]]:
        found = real(data_dir, side_id)
        for paths in found.values():
            for path in paths:
                path.unlink()
        return found

    monkeypatch.setattr(previews, "existing_versions", listed_then_pruned)
    assert fetch(client, front).json() == {"detail": "preview_pending"}


def test_revalidation_returns_304(scene: Scene, login_as: Callable[[str], TestClient]) -> None:
    client = login_as("viewer")
    _, front, _ = scene.photo()
    scene.render(front, 0)
    first = fetch(client, front)
    again = client.get(
        f"/api/v1/sides/{front.id}/preview/400", headers={"If-None-Match": first.headers["etag"]}
    )
    assert (again.status_code, again.content) == (304, b"")


def test_crop_follows_the_exif_orientation(scene: Scene) -> None:
    _, front, _ = scene.photo(source="jpg")
    scene.render(front, 1, crop=RIGHT_HALF)
    assert size_of(scene.path(front, 1)) == (200, 300)
    red, _, blue = color_at(scene.path(front, 1), 100, 150)
    assert red > 200 > blue  # the displayed right half is the stored top half, red


def test_crop_uses_the_page_of_a_multi_page_source(scene: Scene) -> None:
    _, front, _ = scene.photo(source="tif", page_index=1)
    scene.render(front, 1, crop=RIGHT_HALF)
    assert size_of(scene.path(front, 1)) == (200, 300)
    assert color_at(scene.path(front, 1), 100, 150)[2] > 200  # page 1, not the green page 0


def raw_job_states(scene: Scene, side: PhotoSide) -> list[str]:
    scene.db.expire_all()
    return [j.state for j in scene.db.scalars(select(Job).where(Job.type == "previews.render"))]


def test_raw_does_not_queue_again_while_a_job_runs(
    scene: Scene, login_as: Callable[[str], TestClient]
) -> None:
    client = login_as("editor")
    _, front, _ = scene.photo()
    assert client.get(f"/api/v1/sides/{front.id}/raw").status_code == 404
    job = scene.db.scalars(select(Job)).one()
    job.state = "running"
    scene.db.commit()
    response = client.get(f"/api/v1/sides/{front.id}/raw")
    assert (response.status_code, response.json()) == (404, {"detail": "preview_pending"})
    assert raw_job_states(scene, front) == ["running"]


def test_raw_queues_again_when_a_done_job_left_no_raw_file(
    scene: Scene, login_as: Callable[[str], TestClient]
) -> None:
    client = login_as("editor")
    _, front, _ = scene.photo()
    assert client.get(f"/api/v1/sides/{front.id}/raw").status_code == 404
    job = scene.db.scalars(select(Job)).one()
    job.state = "done"  # rendered before raw copies existed
    scene.db.commit()
    for _ in range(2):
        response = client.get(f"/api/v1/sides/{front.id}/raw")
        assert (response.status_code, response.json()) == (404, {"detail": "preview_pending"})
    assert sorted(raw_job_states(scene, front)) == ["done", "queued"]


def test_raw_reports_a_failed_render_without_queueing_it_again(
    scene: Scene, login_as: Callable[[str], TestClient]
) -> None:
    client = login_as("editor")
    _, front, _ = scene.photo()
    client.get(f"/api/v1/sides/{front.id}/raw")
    job = scene.db.scalars(select(Job)).one()
    job.state, job.error = "failed", "boom"
    scene.db.commit()
    for _ in range(2):
        response = client.get(f"/api/v1/sides/{front.id}/raw")
        assert (response.status_code, response.json()) == (404, {"detail": "preview_failed"})
    assert raw_job_states(scene, front) == ["failed"]


def test_raw_without_a_stored_original_is_failed_and_queues_nothing(
    scene: Scene, login_as: Callable[[str], TestClient]
) -> None:
    client = login_as("editor")
    _, front, _ = scene.photo()
    scene.db.get_one(SourceFile, front.source_file_id).stored_relpath = None
    scene.db.commit()
    response = client.get(f"/api/v1/sides/{front.id}/raw")
    assert (response.status_code, response.json()) == (404, {"detail": "preview_failed"})
    assert raw_job_states(scene, front) == []


def test_raw_survives_two_requests_queueing_at_once(
    scene: Scene, login_as: Callable[[str], TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    client = login_as("editor")
    _, front, _ = scene.photo()

    def lose_the_race(db: Session, side: PhotoSide) -> None:
        # the other request's job appears between the lookup and the insert
        for _ in range(2):
            db.add(Job(type="previews.render", dedupe_key=f"preview:{side.id}:0", state="queued"))
            db.flush()

    monkeypatch.setattr(sides, "enqueue_render", lose_the_race)
    response = client.get(f"/api/v1/sides/{front.id}/raw")
    assert (response.status_code, response.json()) == (404, {"detail": "preview_pending"})
