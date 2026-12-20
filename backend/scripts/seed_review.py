"""Fill a data directory with photos that have open suggestions, for the browser tests.

    python scripts/seed_review.py DATA_DIR [COUNT]

The server of DATA_DIR must have created the database already. The backend cannot reach a model in
the browser tests, so the readings and suggestions a model would have produced are inserted here:
an album "Review album" (period "Sommer 1974") with COUNT photos that each have a front, a back,
a back reading and open suggestions, an album "Phone album" with four such photos, and an album
"Auto album" with three dates that were saved without review. There are no originals, only the
preview files. Not part of the package.
"""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from umseitig.config import Settings
from umseitig.db import make_engine
from umseitig.library.albums import set_period
from umseitig.models import (
    Album,
    AlbumPhoto,
    ChangeLog,
    FieldOrigin,
    Photo,
    PhotoSide,
    Reading,
    SourceFile,
    Suggestion,
)
from umseitig.storage.previews import preview_relpaths

ALBUM = "Review album"
PHONE_ALBUM = "Phone album"
AUTO_ALBUM = "Auto album"
FIRST_SCAN = datetime(2026, 2, 1, tzinfo=UTC)
# the photo whose date a person set: its date suggestion is flagged "differs from your value"
CONFIRMED = 7
MODEL = "gemma-test"

CANDIDATES = [
    {
        "place_id": 1000 + n,
        "name": "Neustadt",
        "admin1": admin1,
        "country": country,
        "feature_code": "PPL",
        "historic": False,
        "latitude": 48.0 + n,
        "longitude": 9.0 + n,
        "matched_name": "Neustadt",
        "population": 20000 - 1000 * n,
    }
    for n, (admin1, country) in enumerate([("Hesse", "DE"), ("Saxony", "DE"), ("Styria", "AT")])
]


def write_previews(data_dir: Path, side: PhotoSide, colour: tuple[int, int, int]) -> None:
    for size, width in (("400", 400), ("2048", 800)):
        path = data_dir / preview_relpaths(side.id, 0)[size]
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (width, width * 3 // 4), colour).save(path, format="WEBP")


def add_photo(
    db: Session, data_dir: Path, i: int, album: Album, base: int
) -> tuple[Photo, PhotoSide, PhotoSide]:
    photo = Photo(
        scanned_at=FIRST_SCAN + timedelta(seconds=i), visible=True, origin_album_id=album.id
    )
    db.add(photo)
    db.flush()
    file = SourceFile(
        channel="upload",
        original_name=f"review-{base}-{i}.jpg",
        sha256=f"{base + i:064x}",  # seed_photos.py uses 0 to 1999
        state="imported",
        page_count=2,
    )
    db.add(file)
    db.flush()
    sides = []
    for page, kind in enumerate(("front", "back")):
        side = PhotoSide(
            source_file_id=file.id,
            page_index=page,
            photo_id=photo.id,
            kind=kind,
            width=400,
            height=300,
            crop_origin="none",
        )
        db.add(side)
        db.flush()
        write_previews(data_dir, side, (200 - 5 * i, 120 + 3 * i, 60 + 8 * i + 60 * page))
        sides.append(side)
    db.add(AlbumPhoto(album_id=album.id, photo_id=photo.id, position=i))
    return photo, sides[0], sides[1]


def reading(db: Session, side: PhotoSide, result: dict[str, object]) -> Reading:
    row = Reading(
        side_id=side.id,
        task=side.kind,
        reader_slot="reader_1",
        model=MODEL,
        prompt_version="seed",
        edit_version=0,
        result=result,
    )
    db.add(row)
    db.flush()
    return row


def suggest(
    db: Session,
    photo: Photo,
    field: str,
    value: object,
    key: str,
    sources: list[Reading],
    side: PhotoSide | None = None,
    state: str = "open",
) -> Suggestion:
    row = Suggestion(
        photo_id=photo.id,
        side_id=side.id if side else None,
        field=field,
        value=value,
        value_key=key,
        origin="model",
        reading_ids=[str(r.id) for r in sources],
        state=state,
    )
    db.add(row)
    db.flush()
    return row


def fill(db: Session, data_dir: Path, album: Album, count: int, base: int) -> None:
    """COUNT photos in the album, each with a back reading and open suggestions."""
    for i in range(count):
        photo, front, back = add_photo(db, data_dir, i, album, base)
        day = 1 + i % 28
        text = f"{day}.7.1974"
        # the back text is data from a photo: markup in it must stay text
        body = "<b>Sommer</b> am See" if i == 0 else f"Sommer am See, Foto {i}"
        read = reading(db, back, {"text": body, "date": text, "names": [], "places": []})
        if i == CONFIRMED:
            photo.date_value = datetime(1950, 1, 1)
            photo.date_precision = "year"
            photo.date_text = "1950"
            db.add(FieldOrigin(photo_id=photo.id, field="date", origin="manual"))
        date = {
            "value": f"1974-07-{day:02d}T00:00:00",
            "precision": "day",
            "approximate": False,
            "text": text,
            "agreement": False,
        }
        suggest(db, photo, "date", date, f"1974-07-{day:02d}|day|False", [read])
        suggest(db, photo, "back_text", body, f"back {i}", [read])
        if i % 2 == 0:
            suggest(db, photo, "names", "Anna, Karl", "anna, karl", [read])
        if i % 5 == 0:
            place = {
                "name": "Neustadt",
                "latitude": None,
                "longitude": None,
                "place_id": None,
                "text": "Neustadt",
                "candidates": CANDIDATES,
            }
            suggest(db, photo, "place", place, "name:neustadt", [read])
        elif i % 5 == 1:
            place = {
                "name": "Wrocław",
                "latitude": 51.1,
                "longitude": 17.03,
                "place_id": 3081368,
                "text": "Breslau",
            }
            suggest(db, photo, "place", place, "id:3081368", [read])
        if i % 3 == 0:
            front_reading = reading(db, front, {"caption": "A lake", "date_stamp_text": None})
            suggest(db, photo, "caption", "A lake with a boat", "a lake", [front_reading])
        if i % 10 == 0:
            suggest(db, photo, "rotation", {"rotation": 90}, "90", [read], side=front)
    db.add(
        Suggestion(
            album_id=album.id,
            field="notes",
            value="From the envelope: for Oma",
            value_key="from the envelope: for oma",
            origin="model",
            reading_ids=[],
        )
    )


def fill_auto(db: Session, data_dir: Path, album: Album) -> None:
    """Three dates that were saved without review."""
    for i in range(3):
        photo, _front, back = add_photo(db, data_dir, i, album, 30_000)
        text = f"{3 + i}.8.1975"
        photo.date_value = datetime(1975, 8, 3 + i)
        photo.date_precision = "day"
        photo.date_text = text
        read = reading(db, back, {"text": text, "date": text, "names": [], "places": []})
        value = {
            "value": f"1975-08-0{3 + i}T00:00:00",
            "precision": "day",
            "approximate": False,
            "text": text,
            "agreement": True,
        }
        saved = suggest(
            db, photo, "date", value, f"1975-08-0{3 + i}|day|False", [read], state="auto_saved"
        )
        db.add(FieldOrigin(photo_id=photo.id, field="date", origin="auto", suggestion_id=saved.id))
        # what the undo restores: the write of the date, by nobody
        empty = {"value": None, "precision": None, "approximate": False, "text": None}
        new = {"value": photo.date_value.isoformat(), "precision": "day", "approximate": False}
        db.add(
            ChangeLog(
                photo_id=photo.id,
                field="date",
                old_value=empty,
                new_value=new | {"text": text},
                changed_by=None,
            )
        )


def seed(data_dir: Path, count: int) -> bool:
    """False when the database was seeded before (a retried run must not double the photos)."""
    settings = Settings(secret_key="x" * 32, data_dir=data_dir)
    engine = make_engine(settings.database_url)
    with Session(engine) as db:
        if db.scalar(select(Album.id).where(Album.name == ALBUM)):
            engine.dispose()
            return False
        album, phone, auto = Album(name=ALBUM), Album(name=PHONE_ALBUM), Album(name=AUTO_ALBUM)
        set_period(album, "Sommer 1974")
        db.add_all([album, phone, auto])
        db.flush()
        fill(db, data_dir, album, count, 10_000)
        fill(db, data_dir, phone, 4, 20_000)
        fill_auto(db, data_dir, auto)
        db.commit()
    engine.dispose()
    return True


if __name__ == "__main__":
    if not 2 <= len(sys.argv) <= 3:
        sys.exit(__doc__)
    amount = int(sys.argv[2]) if len(sys.argv) == 3 else 30
    print(f"seeded {amount} photos" if seed(Path(sys.argv[1]), amount) else "already seeded")
