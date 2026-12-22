import re
import time
from collections.abc import Collection
from pathlib import Path
from uuid import UUID

from sqlalchemy import and_, delete, not_, select
from sqlalchemy.orm import Session

from umseitig.models import PhotoSide, SourceFile

RECENT_SECONDS = 3600


def sweep_tmp(data_dir: Path, *, now: float | None = None) -> None:
    """Deletes files in data/tmp that a crash left behind, once they are older than an hour."""
    cutoff = (time.time() if now is None else now) - RECENT_SECONDS
    for path in (data_dir / "tmp").glob("*"):
        try:
            if path.is_file() and path.stat().st_mtime < cutoff:
                path.unlink()
        except FileNotFoundError:
            continue  # removed by someone else meanwhile


def delete_unused_source_files(db: Session, file_ids: Collection[UUID]) -> set[str]:
    """Deletes the source file rows no side uses any more; returns their sha256s.

    A folder file the watcher still sees stays: without its row it would be imported again.
    """
    used = select(PhotoSide.source_file_id).where(PhotoSide.source_file_id.in_(file_ids))
    watched = and_(SourceFile.channel == "folder", SourceFile.source_removed_at.is_(None))
    unused = db.execute(
        select(SourceFile.id, SourceFile.sha256).where(
            SourceFile.id.in_(file_ids), SourceFile.id.not_in(used), not_(watched)
        )
    ).all()
    db.execute(
        delete(SourceFile)
        .where(SourceFile.id.in_([row.id for row in unused]))
        .execution_options(synchronize_session=False)
    )
    return {row.sha256 for row in unused if row.sha256}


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
            # shortcut: an unused file younger than an hour stays, so a racing import cannot lose
            # it (store_original chmods an existing file, which refreshes its ctime); the daily
            # sweep_orphan_originals removes it once it is older
            if path.stat().st_ctime < cutoff:
                path.unlink(missing_ok=True)
    existing = set(db.scalars(select(PhotoSide.id).where(PhotoSide.id.in_(side_ids))))
    for side_id in side_ids - existing:
        for path in (data_dir / "previews" / side_id.hex[:2] / side_id.hex[2:4]).glob(
            f"{side_id}-*"
        ):
            path.unlink(missing_ok=True)


def sweep_orphan_originals(db: Session, data_dir: Path, *, now: float | None = None) -> None:
    """Deletes stored originals that no source_file row names, once they are older than an hour."""
    cutoff = (time.time() if now is None else now) - RECENT_SECONDS
    known = set(db.scalars(select(SourceFile.sha256).where(SourceFile.sha256.is_not(None))))
    for path in (data_dir / "originals").glob("??/??/*"):
        sha256 = path.name.partition(".")[0]
        if re.fullmatch(r"[0-9a-f]{64}", sha256) and sha256 not in known:
            try:
                if path.stat().st_ctime < cutoff:
                    path.unlink()
            except FileNotFoundError:
                continue  # removed by someone else meanwhile
