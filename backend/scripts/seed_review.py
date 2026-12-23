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
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from umseitig.ai.suggest import Wanted, _date_wanted, _dated, _pick, _texts, folded
from umseitig.config import Settings
from umseitig.db import make_engine
from umseitig.library.albums import set_period
from umseitig.library.routes import album_period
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
from umseitig.places.normalise import normalise
from umseitig.storage.previews import preview_relpaths

ALBUM = "Review album"
PHONE_ALBUM = "Phone album"
AUTO_ALBUM = "Auto album"
FIRST_SCAN = datetime(2026, 2, 1, tzinfo=UTC)
# the photo whose date a person set: its date suggestion is flagged "differs from your value"
CONFIRMED = 7
MODEL = "gemma-test"
TODAY = date(2026, 12, 21)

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
    for n, (admin1, country) in enumerate([("Hesse", "DE"), ("Saxony", "DE")])
] + [
    {  # a custom place: its id is a string and it has no country or size
        "place_id": "0192a1c0-0000-7000-8000-000000000001",
        "name": "Neustadt",
        "admin1": None,
        "country": None,
        "feature_code": "",
        "historic": False,
        "latitude": 40.5,
        "longitude": 8.25,
        "matched_name": "Neustadt",
        "population": 0,
        "source": "custom",
        "match": "exact",
    }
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


def dated(read: Reading, back: PhotoSide, album: Album) -> Wanted:
    """The date wish of a back reading, with the value and key the app itself makes."""
    found = _dated([read], "date", TODAY, album_period(album))
    (wish,) = _date_wanted(found, back)
    return wish


def suggest(
    db: Session,
    photo: Photo,
    field: str,
    wish: Wanted | tuple[object, str],
    sources: list[Reading],
    side: PhotoSide | None = None,
    state: str = "open",
) -> Suggestion:
    value, key = (wish.value, wish.key) if isinstance(wish, Wanted) else wish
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
        names = ["Anna", "Karl"] if i % 2 == 0 else []
        read = reading(db, back, {"text": body, "date": text, "names": names, "places": []})
        if i == CONFIRMED:
            photo.date_value = datetime(1950, 1, 1)
            photo.date_precision = "year"
            photo.date_text = "1950"
            db.add(FieldOrigin(photo_id=photo.id, field="date", origin="manual"))
        suggest(db, photo, "date", dated(read, back, album), [read])
        (back_text,) = _texts([read], "text", None)
        suggest(db, photo, "back_text", back_text, [read])
        if names:
            joined = ", ".join(names)
            (wish,) = _pick([(read, joined, folded(joined))], None)
            suggest(db, photo, "names", wish, [read])
        if i % 5 == 0:
            place: dict[str, object] = {
                "name": "Neustadt",
                "latitude": None,
                "longitude": None,
                "place_id": None,
                "text": "Neustadt",
                "candidates": CANDIDATES,
            }
            suggest(db, photo, "place", (place, f"name:{normalise('Neustadt')}"), [read])
        elif i % 5 == 1:
            place = {
                "name": "Wrocław",
                "latitude": 51.1,
                "longitude": 17.03,
                "place_id": 3081368,
                "text": "Breslau",
            }
            suggest(db, photo, "place", (place, "id:3081368"), [read])
        if i % 3 == 0:
            front_reading = reading(
                db, front, {"caption": "A lake with a boat", "date_stamp_text": None}
            )
            (caption,) = _texts([front_reading], "caption", None)
            suggest(db, photo, "caption", caption, [front_reading])
        if i % 10 == 0:
            suggest(db, photo, "rotation", ({"rotation": 90}, "90"), [read], side=front)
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
        read = reading(db, back, {"text": text, "date": text, "names": [], "places": []})
        wish = dated(read, back, album)
        wish.value["agreement"] = True
        photo.date_value = datetime.fromisoformat(wish.value["value"])
        photo.date_precision = "day"
        photo.date_text = text
        saved = suggest(db, photo, "date", wish, [read], state="auto_saved")
        db.add(FieldOrigin(photo_id=photo.id, field="date", origin="auto", suggestion_id=saved.id))
        # what the undo restores: the write of the date, by nobody
        empty = {"value": None, "precision": None, "approximate": False, "text": None}
        new = {"value": wish.value["value"], "precision": "day", "approximate": False}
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
