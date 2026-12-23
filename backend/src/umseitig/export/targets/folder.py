import errno
import hashlib
import os
import re
import secrets
import shutil
import time
from pathlib import Path

from umseitig.config import Settings
from umseitig.export.build import BuiltFile
from umseitig.export.errors import ExportError
from umseitig.export.names import DEFAULT_PATTERN, renumbered, sanitize
from umseitig.export.targets.base import CheckResult, SendResult, TargetError, TargetUnreachable
from umseitig.models import ExportItem, ExportTarget, Photo
from umseitig.storage.originals import sha256_file

STALE_AFTER = 3600  # seconds a dot-tmp file may be old before the next run removes it
# what `send` names its temporary files: .<file name>.<12 hex>.tmp
OUR_TMP = re.compile(r"\..+\.jpg\.[0-9a-f]{12}\.tmp", re.IGNORECASE)
MAX_TRIES = 10_000
CLAIM_GRACE = 5  # seconds an empty claim may exist while its run is still about to replace it
NO_HARD_LINKS = {errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EXDEV}
ERROR_CODES = {
    errno.ENOSPC: "disk_full",
    errno.EDQUOT: "disk_full",
    errno.EACCES: "permission_denied",
    errno.EPERM: "permission_denied",
    errno.EROFS: "permission_denied",
    errno.ENAMETOOLONG: "name_too_long",
}


def _sync_folder(folder: Path) -> None:
    try:
        fd = os.open(folder, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


class FolderTarget:
    """Writes final files under `UMSEITIG_EXPORT_DIR/<subfolder>/<album>/`, never over a file
    (except an unsaved earlier try of the same item, see `_place`).

    A file is written to a hidden `.<name>.<random>.tmp` in its folder, then hard-linked to its
    name: the link fails when the name is taken, and the final name never shows a half file. Where
    hard links do not exist, the name is claimed with an exclusive create of an empty file, which
    the finished file then replaces.
    """

    def __init__(self, settings: Settings, target: ExportTarget) -> None:
        self.root = settings.export_dir
        self.subfolder = str(target.settings.get("subfolder", ""))
        self.pattern = str(target.settings.get("pattern", DEFAULT_PATTERN))
        self.base = self.root / self.subfolder
        self._cleaned: set[Path] = set()

    def check(self) -> None:
        if not self.root.is_dir():
            raise TargetUnreachable("export_dir_missing", str(self.root))
        try:
            self.base.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise TargetUnreachable("folder_not_writable", str(error)) from error
        if not self.base.resolve().is_relative_to(self.root.resolve()):
            raise TargetUnreachable("folder_outside_export_dir", self.subfolder)
        if not os.access(self.base, os.W_OK | os.X_OK):
            raise TargetUnreachable("folder_not_writable", str(self.base))

    def prepare_album(self, name: str, description: str | None = None) -> Path:
        folder = self.base / sanitize(name)
        folder.mkdir(parents=True, exist_ok=True)
        if not folder.resolve().is_relative_to(self.root.resolve()):
            raise TargetError("folder_outside_export_dir", folder.name)
        if folder not in self._cleaned:
            self._cleaned.add(folder)
            self._remove_stale(folder)
        return folder

    def _remove_stale(self, folder: Path) -> None:
        limit = time.time() - STALE_AFTER
        for path in folder.glob(".*.tmp"):
            try:
                if OUR_TMP.fullmatch(path.name) and path.is_file() and path.stat().st_mtime < limit:
                    path.unlink()
            except OSError:
                continue  # somebody else removed it, or it is not ours to remove

    def test(self) -> CheckResult:
        try:
            self.check()
        except TargetUnreachable as error:
            return CheckResult(ok=False, error=error.code)
        return CheckResult(ok=True)

    def extra_tags(self, photo: Photo, language: str) -> tuple[str, ...]:
        return ()

    def send(
        self,
        built: BuiltFile | None,
        item: ExportItem,
        album: Path | None,
        photo: Photo,
    ) -> SendResult:
        if built is None or album is None or item.file_name is None or item.album_name is None:
            raise TargetError("nothing_to_send")
        tmp = album / f".{item.file_name}.{secrets.token_hex(6)}.tmp"
        try:
            with built.path.open("rb") as source, tmp.open("xb") as target:
                shutil.copyfileobj(source, target, 1 << 20)
                target.flush()
                os.fsync(target.fileno())
            final, created = self._place(tmp, album, item, built)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
        tmp.unlink(missing_ok=True)
        _sync_folder(album)
        remote_id = final.relative_to(self.root).as_posix()
        return SendResult("done" if created else "already_there", remote_id, final.name)

    def _place(
        self, tmp: Path, album: Path, item: ExportItem, built: BuiltFile
    ) -> tuple[Path, bool]:
        """Gives `tmp` its final name: the planned one, or the next free number.

        Returns the path and whether it is new. A file with a wanted name and the very same bytes
        means an earlier try got this far (or the photo is there already), so it is kept. A file
        with the bytes of this item's earlier build is replaced: the only file ever written over.
        """
        assert item.file_name is not None and item.album_name is not None  # noqa: S101
        for extra in range(MAX_TRIES):
            name = renumbered(self.pattern, item.file_name, item.album_name, extra)
            if name is None:
                raise TargetError("name_pattern_mismatch", item.file_name)
            final = album / name
            try:
                self._link(tmp, final)
            except FileExistsError:
                if self._same_bytes(final, built):
                    return final, False
                if built.earlier_sha1 and self._sha1(final) in built.earlier_sha1:
                    # this item's own file from a try that died before it was saved, and the
                    # photo changed since: a new number would leave the old version behind.
                    # The gap between the check and the replace is the same accepted risk as the
                    # claim in `_link`: a person writing that very name in between loses it.
                    os.replace(tmp, final)
                    return final, True
                continue
            return final, True
        raise TargetError("no_free_name", item.file_name)

    @staticmethod
    def _same_bytes(path: Path, built: BuiltFile) -> bool:
        try:
            # a file of another size cannot be the same bytes, so most are not read at all
            return path.stat().st_size == built.size and sha256_file(path) == built.sha256
        except OSError:
            return False  # a dangling link or unreadable file: the name is simply taken

    @staticmethod
    def _sha1(path: Path) -> str | None:
        digest = hashlib.sha1(usedforsecurity=False)
        try:
            with path.open("rb") as file:
                while chunk := file.read(1 << 20):
                    digest.update(chunk)
        except OSError:
            return None
        return digest.hexdigest()

    def _link(self, tmp: Path, final: Path) -> None:
        try:
            os.link(tmp, final)
            return
        except OSError as error:
            if error.errno not in NO_HARD_LINKS:
                raise
        # no hard links here (SMB, FAT, some FUSE mounts): claim the name with an exclusive
        # create of an empty file, which fails when anything is there (FileExistsError, as
        # os.link does), then replace that empty claim with the finished file. The replace only
        # ever overwrites our own empty claim, so a file somebody else puts there is not lost.
        # A claim left by a run that died in between (empty, older than CLAIM_GRACE) is ours and
        # is replaced. shortcut: a person writing into the name in the milliseconds between claim
        # and replace would lose that content; no filesystem call rules that out without hard
        # links.
        try:
            final.open("xb").close()
        except FileExistsError:
            if not self._abandoned_claim(final):
                raise
        try:
            os.replace(tmp, final)
        except BaseException:
            self._drop_claim(final)
            raise

    @staticmethod
    def _abandoned_claim(path: Path) -> bool:
        """An empty file that is old enough that no live run can still be about to replace it."""
        try:
            stat = path.stat()
        except OSError:
            return False
        return path.is_file() and stat.st_size == 0 and stat.st_mtime < time.time() - CLAIM_GRACE

    @staticmethod
    def _drop_claim(path: Path) -> None:
        try:
            if path.stat().st_size == 0:
                path.unlink()
        except OSError:
            pass  # gone already, or not ours to touch

    def describe_error(self, error: Exception) -> str:
        if isinstance(error, ExportError | TargetError):
            return error.code
        if isinstance(error, OSError):
            return ERROR_CODES.get(error.errno or 0, "folder_write_failed")
        return "unexpected_error"

    def close(self) -> None:
        pass
