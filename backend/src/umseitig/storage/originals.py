import hashlib
import os
import uuid
from dataclasses import dataclass
from pathlib import Path

from umseitig.storage.detect import EXTENSIONS, detect_media_type


class UnsupportedFile(Exception):
    pass


class FileTooLarge(Exception):
    pass


@dataclass(frozen=True)
class StoredOriginal:
    sha256: str
    relpath: str
    media_type: str
    size: int


def original_relpath(sha256: str, ext: str) -> str:
    return f"originals/{sha256[:2]}/{sha256[2:4]}/{sha256}.{ext}"


def fsync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def sha256_file(path: Path, *, uncached: bool = False) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        if uncached and hasattr(os, "posix_fadvise"):
            # the pages are clean after the fsync; dropping them makes the read come from disk
            os.posix_fadvise(file.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
        while chunk := file.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def store_original(data_dir: Path, source: Path, *, max_bytes: int) -> StoredOriginal:
    size = source.stat().st_size
    if size > max_bytes:
        raise FileTooLarge(f"{source.name} is {size} bytes, limit is {max_bytes}")
    with source.open("rb") as src:
        media_type = detect_media_type(src.read(16))
        if media_type is None or media_type not in EXTENSIONS:  # HEIC is detected but not stored
            raise UnsupportedFile(f"{source.name} is not a JPEG, PNG, TIFF, WebP or PDF file")
        src.seek(0)
        tmp_dir = data_dir / "tmp"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        tmp = tmp_dir / str(uuid.uuid7())
        digest = hashlib.sha256()
        try:
            with tmp.open("wb") as dst:
                while chunk := src.read(1 << 20):
                    digest.update(chunk)
                    dst.write(chunk)
                dst.flush()
                os.fsync(dst.fileno())
            sha256 = digest.hexdigest()
            relpath = original_relpath(sha256, EXTENSIONS[media_type])
            stored = StoredOriginal(sha256, relpath, media_type, tmp.stat().st_size)
            target = data_dir / relpath
            if target.exists() and sha256_file(target) == sha256:
                target.chmod(0o444)
                return stored
            # missing, or damaged: tmp is known good because its hash is the address
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(tmp, target)
        finally:
            tmp.unlink(missing_ok=True)
    fsync_dir(target.parent)
    if sha256_file(target, uncached=True) != sha256:
        target.unlink()
        raise OSError(f"stored copy of {source.name} does not match its checksum")
    target.chmod(0o444)
    return stored
