import time
import uuid
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from tests.test_import_models import make_side, make_source
from umseitig.storage.cleanup import delete_unreferenced_files, sweep_orphan_originals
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
    later = time.time() + 7200
    delete_unreferenced_files(db, tmp_path, {shared, gone}, set(), now=later)
    assert kept.exists()
    assert not removed.exists()


def test_recently_touched_original_stays(db: Session, tmp_path: Path) -> None:
    sha256 = "ab" * 32
    fresh = write(tmp_path, original_relpath(sha256, "jpg"))
    delete_unreferenced_files(db, tmp_path, {sha256}, set())
    assert fresh.exists()
    delete_unreferenced_files(db, tmp_path, {sha256}, set(), now=time.time() + 7200)
    assert not fresh.exists()


@pytest.mark.parametrize("sha256", ["../" * 21 + "ab", "AB" * 32, "ab" * 31, "ab" * 33, "*"])
def test_malformed_hash_is_rejected(db: Session, tmp_path: Path, sha256: str) -> None:
    with pytest.raises(ValueError, match="sha256"):
        delete_unreferenced_files(db, tmp_path, {sha256}, set())


def test_previews_of_a_side_that_still_exists_stay(db: Session, tmp_path: Path) -> None:
    side = make_side(make_source(db))
    db.add(side)
    db.flush()
    kept = [write(tmp_path, p) for p in preview_relpaths(side.id, 0).values()]
    delete_unreferenced_files(db, tmp_path, set(), {side.id})
    assert all(path.exists() for path in kept)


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


def test_sweep_skips_a_file_that_vanishes(db: Session, tmp_path: Path) -> None:
    gone, orphan = "ab" * 32, "cd" * 32
    dangling = tmp_path / original_relpath(gone, "jpg")
    dangling.parent.mkdir(parents=True)
    dangling.symlink_to(
        tmp_path / "nowhere"
    )  # listed, but stat fails like a file deleted meanwhile
    removed = write(tmp_path, original_relpath(orphan, "jpg"))
    sweep_orphan_originals(db, tmp_path, now=time.time() + 7200)
    assert not removed.exists()
