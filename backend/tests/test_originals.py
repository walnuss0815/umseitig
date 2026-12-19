import hashlib
import os
import shutil
from pathlib import Path

import pytest

from umseitig.storage.originals import FileTooLarge, UnsupportedFile, store_original

MAX = 300 * 1024 * 1024


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    path = tmp_path / "data"
    path.mkdir()
    return path


def first(test_photos: dict[str, list[Path]], suffix: str) -> Path:
    return next(p for p in test_photos["front"] if p.suffix == suffix)


def test_store_detects_type_from_content(
    data_dir: Path, tmp_path: Path, test_photos: dict[str, list[Path]]
) -> None:
    source = tmp_path / "scan.jpg"
    shutil.copy(first(test_photos, ".png"), source)
    stored = store_original(data_dir, source, max_bytes=MAX)
    assert stored.media_type == "image/png"
    assert stored.relpath.endswith(".png")


def test_store_layout_and_mode(data_dir: Path, test_photos: dict[str, list[Path]]) -> None:
    source = test_photos["front"][0]
    stored = store_original(data_dir, source, max_bytes=MAX)
    sha = hashlib.sha256(source.read_bytes()).hexdigest()
    ext = {"image/jpeg": "jpg", "image/png": "png", "image/tiff": "tif", "image/webp": "webp"}[
        stored.media_type
    ]
    assert stored.sha256 == sha
    assert stored.size == source.stat().st_size
    assert stored.relpath == f"originals/{sha[:2]}/{sha[2:4]}/{sha}.{ext}"
    target = data_dir / stored.relpath
    assert target.stat().st_mode & 0o777 == 0o444
    assert target.read_bytes() == source.read_bytes()


def test_store_identical_twice(data_dir: Path, test_photos: dict[str, list[Path]]) -> None:
    source = test_photos["front"][0]
    first_call = store_original(data_dir, source, max_bytes=MAX)
    target = data_dir / first_call.relpath
    mtime = target.stat().st_mtime_ns
    assert store_original(data_dir, source, max_bytes=MAX) == first_call
    assert target.stat().st_mtime_ns == mtime
    assert list((data_dir / "tmp").iterdir()) == []


def test_existing_corrupt_target_is_replaced(
    data_dir: Path, test_photos: dict[str, list[Path]]
) -> None:
    source = test_photos["front"][0]
    stored = store_original(data_dir, source, max_bytes=MAX)
    target = data_dir / stored.relpath
    target.chmod(0o644)
    target.write_bytes(b"corrupt")
    assert store_original(data_dir, source, max_bytes=MAX) == stored
    assert target.read_bytes() == source.read_bytes()
    assert target.stat().st_mode & 0o777 == 0o444
    assert list((data_dir / "tmp").iterdir()) == []


def test_existing_writable_target_becomes_read_only(
    data_dir: Path, test_photos: dict[str, list[Path]]
) -> None:
    source = test_photos["front"][0]
    stored = store_original(data_dir, source, max_bytes=MAX)
    target = data_dir / stored.relpath
    target.chmod(0o644)
    assert store_original(data_dir, source, max_bytes=MAX) == stored
    assert target.read_bytes() == source.read_bytes()
    assert target.stat().st_mode & 0o777 == 0o444


def test_source_untouched(
    data_dir: Path, tmp_path: Path, test_photos: dict[str, list[Path]]
) -> None:
    source = tmp_path / "scan.tif"
    shutil.copy(first(test_photos, ".tif"), source)
    before = (source.read_bytes(), source.stat().st_mtime_ns)
    store_original(data_dir, source, max_bytes=MAX)
    assert (source.read_bytes(), source.stat().st_mtime_ns) == before


def test_unsupported_and_too_large(
    data_dir: Path, tmp_path: Path, test_photos: dict[str, list[Path]]
) -> None:
    text = tmp_path / "notes.jpg"
    text.write_text("not an image")
    with pytest.raises(UnsupportedFile):
        store_original(data_dir, text, max_bytes=MAX)
    with pytest.raises(FileTooLarge):
        store_original(data_dir, test_photos["front"][0], max_bytes=10)
    assert not any(p.is_file() for p in data_dir.rglob("*"))


@pytest.mark.skipif(not hasattr(os, "posix_fadvise"), reason="no page cache hint on this OS")
def test_read_back_bypasses_the_page_cache(
    data_dir: Path, test_photos: dict[str, list[Path]], monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[int, int, int, int]] = []
    real = os.posix_fadvise

    def spy(fd: int, offset: int, length: int, advice: int) -> None:
        calls.append((os.fstat(fd).st_ino, offset, length, advice))
        real(fd, offset, length, advice)

    monkeypatch.setattr(os, "posix_fadvise", spy)
    stored = store_original(data_dir, test_photos["front"][0], max_bytes=MAX)
    inode = (data_dir / stored.relpath).stat().st_ino
    assert calls == [(inode, 0, 0, os.POSIX_FADV_DONTNEED)]
