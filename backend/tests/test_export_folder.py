import dataclasses
import errno
import hashlib
import os
import time
import uuid
from pathlib import Path
from typing import IO, Any

import pytest

from umseitig.config import Settings
from umseitig.export.build import BuiltFile
from umseitig.export.names import DEFAULT_PATTERN
from umseitig.export.targets import folder as folder_module
from umseitig.export.targets import open_target
from umseitig.export.targets.base import TargetError, TargetUnreachable
from umseitig.export.targets.folder import FolderTarget
from umseitig.models import ExportItem, ExportTarget, Photo
from umseitig.storage import originals

NAME = "1974-06-14_001.jpg"
PHOTO = Photo()


class Crash(BaseException):
    """A kill: not an Exception, so no cleanup code is meant to run for it."""


@pytest.fixture
def root(tmp_path: Path) -> Path:
    folder = tmp_path / "export"
    folder.mkdir()
    return folder


@pytest.fixture
def target(settings: Settings, root: Path) -> FolderTarget:
    row = ExportTarget(name="t", type="folder", settings={"subfolder": "kids"})
    client = open_target(settings.model_copy(update={"export_dir": root}), row)
    assert isinstance(client, FolderTarget)
    return client


def built(tmp_path: Path, content: bytes = b"jpeg bytes") -> BuiltFile:
    path = tmp_path / f"b-{uuid.uuid4()}.jpg"
    path.write_bytes(content)
    sha = hashlib.sha256(content).hexdigest()
    return BuiltFile(path, sha, "", len(content))


def item(name: str = NAME) -> ExportItem:
    return ExportItem(
        run_id=uuid.uuid4(),
        photo_id=uuid.uuid4(),
        album_name="Urlaub",
        file_name=name,
        photo_version=1,
    )


def files(root: Path) -> list[str]:
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


def test_writes_into_album_folder(target: FolderTarget, root: Path, tmp_path: Path) -> None:
    target.check()
    result = target.send(built(tmp_path), item(), target.prepare_album("Urlaub"), PHOTO)
    assert (result.state, result.remote_id) == ("done", f"kids/Urlaub/{NAME}")
    assert result.file_name == NAME
    assert files(root) == [f"kids/Urlaub/{NAME}"]


def test_existing_file_is_never_overwritten(
    target: FolderTarget, root: Path, tmp_path: Path
) -> None:
    folder = target.prepare_album("Urlaub")
    (folder / NAME).write_bytes(b"precious")
    (folder / "1974-06-14_002.jpg").write_bytes(b"also precious")
    result = target.send(built(tmp_path), item(), folder, PHOTO)
    assert result.file_name == "1974-06-14_003.jpg"
    assert (folder / NAME).read_bytes() == b"precious"
    assert (folder / "1974-06-14_002.jpg").read_bytes() == b"also precious"
    assert (folder / "1974-06-14_003.jpg").read_bytes() == b"jpeg bytes"
    assert not [f for f in files(root) if ".tmp" in f]


def test_same_bytes_under_the_name_count_as_already_there(
    target: FolderTarget, root: Path, tmp_path: Path
) -> None:
    folder = target.prepare_album("Urlaub")
    (folder / NAME).write_bytes(b"jpeg bytes")
    result = target.send(built(tmp_path), item(), folder, PHOTO)
    assert (result.state, result.file_name) == ("already_there", NAME)
    assert files(root) == [f"kids/Urlaub/{NAME}"]


@pytest.mark.parametrize("hard_links", [True, False])
def test_an_earlier_try_of_this_item_is_replaced_but_nothing_else(
    target: FolderTarget,
    root: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    hard_links: bool,
) -> None:
    if not hard_links:
        _no_hard_links(monkeypatch)
    folder = target.prepare_album("Urlaub")
    (folder / NAME).write_bytes(b"earlier try")
    (folder / "1974-06-14_002.jpg").write_bytes(b"precious")
    earlier = tuple(
        hashlib.sha1(data, usedforsecurity=False).hexdigest()
        for data in (b"older try", b"earlier try")
    )
    new = dataclasses.replace(built(tmp_path), earlier_sha1=earlier)
    result = target.send(new, item(), folder, PHOTO)
    assert (result.state, result.file_name) == ("done", NAME)
    assert (folder / NAME).read_bytes() == b"jpeg bytes"

    other = dataclasses.replace(built(tmp_path, b"other"), earlier_sha1=earlier)
    result = target.send(other, item("1974-06-14_002.jpg"), folder, PHOTO)
    assert result.file_name == "1974-06-14_003.jpg"
    assert (folder / "1974-06-14_002.jpg").read_bytes() == b"precious"
    assert not [f for f in files(root) if ".tmp" in f]


def test_a_crash_leaves_only_a_hidden_file_and_the_next_run_removes_it(
    target: FolderTarget,
    root: Path,
    tmp_path: Path,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    folder = target.prepare_album("Urlaub")

    def die(*_: object) -> None:
        raise Crash

    monkeypatch.setattr(os, "link", die)
    with pytest.raises(Crash):
        target.send(built(tmp_path), item(), folder, PHOTO)
    left = files(root)
    assert len(left) == 1
    assert Path(left[0]).name.startswith(".") and left[0].endswith(".tmp")
    assert not [p for p in folder.iterdir() if not p.name.startswith(".")]
    monkeypatch.undo()

    fresh = Path(left[0])
    # a young file may belong to a run in progress, so it stays
    next_run = FolderTarget(
        settings.model_copy(update={"export_dir": root}),
        ExportTarget(settings={"subfolder": "kids"}),
    )
    next_run.prepare_album("Urlaub")
    assert files(root) == left
    old = time.time() - 2 * 3600
    os.utime(root / fresh, (old, old))
    FolderTarget(
        settings.model_copy(update={"export_dir": root}),
        ExportTarget(settings={"subfolder": "kids"}),
    ).prepare_album("Urlaub")
    assert files(root) == []


def test_failure_before_the_link_removes_the_hidden_file(
    target: FolderTarget, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = target.prepare_album("Urlaub")

    def full(*_: object) -> None:
        raise OSError(errno.ENOSPC, "no space")

    monkeypatch.setattr(os, "link", full)
    with pytest.raises(OSError, match="no space") as caught:
        target.send(built(tmp_path), item(), folder, PHOTO)
    assert files(root) == []
    assert target.describe_error(caught.value) == "disk_full"


@pytest.mark.parametrize("code", [errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EXDEV])
def test_without_hard_links_it_claims_the_name_and_still_never_overwrites(
    target: FolderTarget,
    root: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    code: int,
) -> None:
    def no_links(*_: object) -> None:
        raise OSError(code, "no hard links here")

    monkeypatch.setattr(os, "link", no_links)
    folder = target.prepare_album("Urlaub")
    (folder / NAME).write_bytes(b"precious")
    result = target.send(built(tmp_path), item(), folder, PHOTO)
    assert result.file_name == "1974-06-14_002.jpg"
    assert (folder / NAME).read_bytes() == b"precious"
    assert (folder / "1974-06-14_002.jpg").read_bytes() == b"jpeg bytes"
    assert not [f for f in files(root) if ".tmp" in f]
    other = target.send(built(tmp_path, b"other"), item(), folder, PHOTO)
    assert (other.file_name or "").endswith("003.jpg")


def _no_hard_links(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_links(*_: object) -> None:
        raise OSError(errno.EXDEV, "no hard links here")

    monkeypatch.setattr(os, "link", no_links)


def test_without_hard_links_the_same_bytes_count_as_already_there(
    target: FolderTarget, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_hard_links(monkeypatch)
    folder = target.prepare_album("Urlaub")
    (folder / NAME).write_bytes(b"jpeg bytes")
    result = target.send(built(tmp_path), item(), folder, PHOTO)
    assert (result.state, result.file_name) == ("already_there", NAME)
    assert files(root) == [f"kids/Urlaub/{NAME}"]


def test_without_hard_links_a_file_that_appears_before_the_claim_is_kept(
    target: FolderTarget, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_hard_links(monkeypatch)
    folder = target.prepare_album("Urlaub")
    real_open = Path.open

    def person_is_faster(self: Path, mode: str = "r", *args: Any, **kwargs: Any) -> IO[Any]:
        if self == folder / NAME and "x" in mode:
            real_open(self, "wb").write(b"precious")  # lands right before our claim
        return real_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", person_is_faster)
    result = target.send(built(tmp_path), item(), folder, PHOTO)
    assert result.file_name == "1974-06-14_002.jpg"
    assert (folder / NAME).read_bytes() == b"precious"
    assert (folder / "1974-06-14_002.jpg").read_bytes() == b"jpeg bytes"
    assert not [f for f in files(root) if ".tmp" in f]


def test_without_hard_links_a_write_error_removes_only_the_claimed_name(
    target: FolderTarget, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_hard_links(monkeypatch)
    folder = target.prepare_album("Urlaub")
    (folder / "1974-06-14_002.jpg").write_bytes(b"precious")

    def full(*_: object) -> None:
        raise OSError(errno.ENOSPC, "no space")

    monkeypatch.setattr(os, "replace", full)
    with pytest.raises(OSError, match="no space") as caught:
        target.send(built(tmp_path), item(), folder, PHOTO)
    assert target.describe_error(caught.value) == "disk_full"
    assert files(root) == ["kids/Urlaub/1974-06-14_002.jpg"]  # no claim, no hidden file
    assert (folder / "1974-06-14_002.jpg").read_bytes() == b"precious"


@pytest.mark.parametrize("stop", [KeyboardInterrupt, SystemExit])
def test_without_hard_links_an_interrupt_between_claim_and_replace_removes_the_claim(
    target: FolderTarget,
    root: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stop: type[BaseException],
) -> None:
    _no_hard_links(monkeypatch)
    folder = target.prepare_album("Urlaub")

    def interrupted(*_: object) -> None:
        raise stop

    monkeypatch.setattr(os, "replace", interrupted)
    with pytest.raises(stop):
        target.send(built(tmp_path), item(), folder, PHOTO)
    assert [f for f in files(root) if not f.endswith(".tmp")] == []


def test_without_hard_links_a_kill_between_claim_and_replace_costs_nothing(
    target: FolderTarget, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_hard_links(monkeypatch)
    folder = target.prepare_album("Urlaub")
    content = b"0123456789" * 1000
    # what a kill between the claim and the replace leaves: an empty claim and the finished
    # hidden file (nothing runs on SIGKILL, so the state is made by hand)
    (folder / NAME).write_bytes(b"")
    (folder / f".{NAME}.0123456789ab.tmp").write_bytes(content)
    old = time.time() - 60
    os.utime(folder / NAME, (old, old))

    result = target.send(built(tmp_path, content), item(), folder, PHOTO)
    assert (result.state, result.file_name) == ("done", NAME)
    assert (folder / NAME).read_bytes() == content
    complete = [
        f for f in files(root) if not f.endswith(".tmp") and (root / f).read_bytes() == content
    ]
    assert complete == [f"kids/Urlaub/{NAME}"]  # one complete file, none twice
    # the killed run's hidden file is removed by a later run once it is an hour old
    assert [f for f in files(root) if f.endswith(".tmp")] == [
        f"kids/Urlaub/.{NAME}.0123456789ab.tmp"
    ]


def test_without_hard_links_a_fresh_empty_file_is_somebody_elses_claim(
    target: FolderTarget, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_hard_links(monkeypatch)
    folder = target.prepare_album("Urlaub")
    (folder / NAME).write_bytes(b"")  # a parallel export between its claim and its replace
    result = target.send(built(tmp_path), item(), folder, PHOTO)
    assert result.file_name == "1974-06-14_002.jpg"
    assert (folder / NAME).read_bytes() == b""
    assert (folder / "1974-06-14_002.jpg").read_bytes() == b"jpeg bytes"


def test_without_hard_links_a_file_with_content_is_never_replaced_however_old(
    target: FolderTarget, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_hard_links(monkeypatch)
    folder = target.prepare_album("Urlaub")
    (folder / NAME).write_bytes(b"x")
    old = time.time() - 10 * 86400
    os.utime(folder / NAME, (old, old))
    result = target.send(built(tmp_path), item(), folder, PHOTO)
    assert result.file_name == "1974-06-14_002.jpg"
    assert (folder / NAME).read_bytes() == b"x"


def test_album_names_cannot_leave_the_folder(
    target: FolderTarget, root: Path, tmp_path: Path
) -> None:
    folder = target.prepare_album("../../evil/..")
    assert folder.parent == target.base
    assert folder.resolve().is_relative_to(root.resolve())


def test_unreachable_when_the_export_folder_is_missing(settings: Settings, tmp_path: Path) -> None:
    missing = settings.model_copy(update={"export_dir": tmp_path / "nope"})
    client = FolderTarget(missing, ExportTarget(settings={"pattern": DEFAULT_PATTERN}))
    with pytest.raises(TargetUnreachable, match="export_dir_missing"):
        client.check()


def test_subfolder_through_a_link_out_of_the_export_dir_is_refused(
    settings: Settings, root: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / "link").symlink_to(outside)
    client = FolderTarget(
        settings.model_copy(update={"export_dir": root}),
        ExportTarget(settings={"subfolder": "link"}),
    )
    with pytest.raises(TargetUnreachable, match="folder_outside_export_dir"):
        client.check()


def test_nothing_to_send_without_a_file(target: FolderTarget) -> None:
    with pytest.raises(TargetError):
        target.send(None, item(), target.prepare_album("Urlaub"), PHOTO)


def test_a_file_of_another_size_is_not_hashed(
    target: FolderTarget, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = target.prepare_album("Urlaub")
    (folder / NAME).write_bytes(b"different size")
    (folder / "1974-06-14_002.jpg").write_bytes(b"same size!")  # as long as b"jpeg bytes"
    hashed: list[Path] = []
    real = originals.sha256_file

    def spy(path: Path) -> str:
        hashed.append(path)
        return real(path)

    monkeypatch.setattr(folder_module, "sha256_file", spy)
    result = target.send(built(tmp_path), item(), folder, PHOTO)
    assert result.file_name == "1974-06-14_003.jpg"
    assert hashed == [folder / "1974-06-14_002.jpg"]


def test_only_our_own_stale_files_are_removed(
    target: FolderTarget, root: Path, settings: Settings
) -> None:
    folder = target.prepare_album("Urlaub")
    old = time.time() - 2 * 3600
    ours = folder / f".{NAME}.0123456789ab.tmp"
    others = [folder / ".mine.tmp", folder / f".{NAME}.tmp", folder / f"{NAME}.0123456789ab.tmp"]
    for path in [ours, *others]:
        path.write_bytes(b"x")
        os.utime(path, (old, old))
    FolderTarget(
        settings.model_copy(update={"export_dir": root}),
        ExportTarget(settings={"subfolder": "kids"}),
    ).prepare_album("Urlaub")
    assert not ours.exists()
    assert all(path.exists() for path in others)


def test_an_album_folder_that_is_a_link_out_is_refused(
    target: FolderTarget, root: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    target.base.mkdir(parents=True, exist_ok=True)
    (target.base / "Urlaub").symlink_to(outside)
    with pytest.raises(TargetError, match="folder_outside_export_dir"):
        target.prepare_album("Urlaub")
    assert list(outside.iterdir()) == []


def test_test_reports_a_usable_folder(target: FolderTarget) -> None:
    result = target.test()
    assert (result.ok, result.error, result.version) == (True, None, None)


def test_test_reports_why_a_folder_is_unusable(settings: Settings, tmp_path: Path) -> None:
    gone = settings.model_copy(update={"export_dir": tmp_path / "unplugged"})
    result = open_target(gone, ExportTarget(type="folder", settings={})).test()
    assert (result.ok, result.error) == (False, "export_dir_missing")
