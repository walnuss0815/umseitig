from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from umseitig.models import SourceFile


def delete_unreferenced_files(
    db: Session, data_dir: Path, sha256s: set[str], side_ids: set[UUID]
) -> None:
    """Call after the rows are deleted: an original still named by a source_file row stays."""
    still_used = set(db.scalars(select(SourceFile.sha256).where(SourceFile.sha256.in_(sha256s))))
    for sha256 in sha256s - still_used:
        for path in (data_dir / "originals" / sha256[:2] / sha256[2:4]).glob(f"{sha256}.*"):
            path.unlink(missing_ok=True)
    for side_id in side_ids:
        for path in (data_dir / "previews" / side_id.hex[:2] / side_id.hex[2:4]).glob(
            f"{side_id}-*"
        ):
            path.unlink(missing_ok=True)
