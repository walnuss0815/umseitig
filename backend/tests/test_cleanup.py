import uuid
from pathlib import Path

from sqlalchemy.orm import Session

from tests.test_import_models import make_source
from umseitig.storage.cleanup import delete_unreferenced_files
from umseitig.storage.originals import original_relpath
from umseitig.storage.previews import preview_relpaths


def write(data_dir: Path, relpath: str) -> Path:
    path = data_dir / relpath
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    path.chmod(0o444)
    return path


def test_unreferenced_original_goes_and_shared_one_stays(db: Session, tmp_path: Path) -> None:
    shared, gone = "ab" * 32, "cd" * 32
    kept = write(tmp_path, original_relpath(shared, "jpg"))
    removed = write(tmp_path, original_relpath(gone, "png"))
    source = make_source(db)
    source.sha256 = shared
    db.flush()
    delete_unreferenced_files(db, tmp_path, {shared, gone}, set())
    assert kept.exists()
    assert not removed.exists()


def test_previews_of_the_given_sides_go(db: Session, tmp_path: Path) -> None:
    side, other = uuid.uuid7(), uuid.uuid7()
    mine = [write(tmp_path, p) for v in (0, 2) for p in preview_relpaths(side, v).values()]
    mine.append(write(tmp_path, f"previews/{side.hex[:2]}/{side.hex[2:4]}/{side}-raw-2048.webp"))
    theirs = [write(tmp_path, p) for p in preview_relpaths(other, 0).values()]
    delete_unreferenced_files(db, tmp_path, set(), {side})
    assert not any(path.exists() for path in mine)
    assert all(path.exists() for path in theirs)


def test_missing_files_are_fine(db: Session, tmp_path: Path) -> None:
    delete_unreferenced_files(db, tmp_path, {"ef" * 32}, {uuid.uuid7()})
