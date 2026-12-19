"""Fill a data directory with artificial library photos for the browser tests.

    python scripts/seed_photos.py DATA_DIR [COUNT]

The server of DATA_DIR must have created the database already. Every photo has a front (every
fourth also a back) and a 400 px preview file; there are no originals. Not part of the package.
"""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from umseitig.config import Settings
from umseitig.db import make_engine
from umseitig.models import (
    Album,
    AlbumPhoto,
    Photo,
    PhotoSide,
    PhotoTag,
    SourceFile,
    Tag,
)
from umseitig.storage.previews import preview_relpaths

ALBUM = "Seed album"  # every fourth photo
TAG = "Seed tag"  # every hundredth photo
FIRST_SCAN = datetime(2026, 1, 1, tzinfo=UTC)
COLOURS = [(200 - 20 * n, 120 + 10 * n, 60 + 25 * n) for n in range(8)]


def previews(data_dir: Path) -> list[bytes]:
    out = []
    for colour in COLOURS:
        path = data_dir / f"seed-{colour[0]}.webp"
        Image.new("RGB", (400, 300), colour).save(path, format="WEBP")
        out.append(path.read_bytes())
        path.unlink()
    return out


def seed(data_dir: Path, count: int) -> bool:
    """False when the database was seeded before (a retried run must not double the photos)."""
    settings = Settings(secret_key="x" * 32, data_dir=data_dir)
    engine = make_engine(settings.database_url)
    images = previews(data_dir)
    album, tag = Album(name=ALBUM), Tag(name=TAG, name_key=TAG.lower())
    with Session(engine) as db:
        if db.scalar(select(Album.id).where(Album.name == ALBUM)):
            engine.dispose()
            return False
        db.add_all([album, tag])
        db.flush()
        for i in range(count):
            photo = Photo(
                scanned_at=FIRST_SCAN + timedelta(seconds=i),
                visible=True,
                origin_album_id=album.id if i % 4 == 0 else None,
            )
            if i % 5:  # every fifth photo stays undated
                year = i % 3 == 0
                day = datetime(1950, 1, 1) + timedelta(days=13 * i)
                photo.date_value = day.replace(month=1, day=1) if year else day
                photo.date_precision = "year" if year else "day"
                photo.date_approximate = year
            db.add(photo)
            db.flush()
            has_back = i % 4 == 1
            file = SourceFile(
                channel="upload",
                original_name=f"seed-{i}.jpg",
                sha256=f"{i:064x}",
                state="imported",
                page_count=2 if has_back else 1,
            )
            db.add(file)
            db.flush()
            for page, kind in enumerate(("front", "back") if has_back else ("front",)):
                side = PhotoSide(
                    source_file_id=file.id,
                    page_index=page,
                    photo_id=photo.id,
                    kind=kind,
                    width=400,
                    height=300,
                    crop_origin="unsure" if kind == "front" and i % 50 == 7 else "none",
                )
                db.add(side)
                db.flush()
                target = data_dir / preview_relpaths(side.id, 0)["400"]
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(images[i % len(images)])
            if i % 4 == 0:
                db.add(AlbumPhoto(album_id=album.id, photo_id=photo.id, position=i))
            if i % 100 == 0:
                db.add(PhotoTag(photo_id=photo.id, tag_id=tag.id))
        db.commit()
    engine.dispose()
    return True


if __name__ == "__main__":
    if not 2 <= len(sys.argv) <= 3:
        sys.exit(__doc__)
    amount = int(sys.argv[2]) if len(sys.argv) == 3 else 2000
    print(f"seeded {amount} photos" if seed(Path(sys.argv[1]), amount) else "already seeded")
