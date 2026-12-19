import re
import time
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from umseitig.models import PhotoSide, SourceFile

RECENT_SECONDS = 3600


def delete_unreferenced_files(
    db: Session,
    data_dir: Path,
    sha256s: set[str],
    side_ids: set[UUID],
    *,
    now: float | None = None,
) -> None:
    """Call after the deleting transaction has committed, or a file may still look unused."""
    for sha256 in sha256s:
        if not re.fullmatch(r"[0-9a-f]{64}", sha256):
            raise ValueError(f"not a sha256 digest: {sha256!r}")
    cutoff = (time.time() if now is None else now) - RECENT_SECONDS
    still_used = set(db.scalars(select(SourceFile.sha256).where(SourceFile.sha256.in_(sha256s))))
    for sha256 in sha256s - still_used:
        for path in (data_dir / "originals" / sha256[:2] / sha256[2:4]).glob(f"{sha256}.*"):
            # shortcut: a racing import within the hour leaks the file until the next purge;
            # store_original chmods an existing file, which refreshes its ctime
            if path.stat().st_ctime < cutoff:
                path.unlink(missing_ok=True)
    existing = set(db.scalars(select(PhotoSide.id).where(PhotoSide.id.in_(side_ids))))
    for side_id in side_ids - existing:
        for path in (data_dir / "previews" / side_id.hex[:2] / side_id.hex[2:4]).glob(
            f"{side_id}-*"
        ):
            path.unlink(missing_ok=True)
