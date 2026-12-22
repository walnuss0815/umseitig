from dataclasses import dataclass
from typing import Any, Literal, Protocol

from pydantic import BaseModel

from umseitig.export.build import BuiltFile
from umseitig.models import ExportItem, Photo

DEFAULT_PARALLEL_EXPORTS = 4
MAX_PARALLEL_EXPORTS = 8


class TargetUnreachable(Exception):
    """The target cannot be used right now (folder missing, server down); items stay untouched.

    `counts`: the trouble came with one item, so the try stays counted and `code` is kept as the
    item's reason if it is the last one. `key`: only a new key helps, so the run waits longer.
    """

    def __init__(
        self, code: str, detail: str = "", *, counts: bool = False, key: bool = False
    ) -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.counts = counts
        self.key = key


class TargetError(Exception):
    """One item could not be sent; `code` says why."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


@dataclass(frozen=True)
class SendResult:
    state: Literal["sent", "done", "already_there"]
    remote_id: str | None
    file_name: str | None = None  # set when the target stored the file under another name


class CheckResult(BaseModel):
    """The answer of "test connection"."""

    ok: bool
    version: str | None = None
    missing_permissions: list[str] = []
    error: str | None = None


class TargetClient(Protocol):
    """What the export run needs from a target; one instance serves one batch of items."""

    def check(self) -> None:
        """Raises TargetUnreachable when nothing can be sent now."""

    def prepare_album(self, name: str, description: str | None = None) -> Any:
        """The target's handle for the album `name`; called once per album and batch.

        `description` is the text the target's album should carry; None leaves it as it is."""

    def extra_tags(self, photo: Photo, language: str) -> tuple[str, ...]:
        """Tags only this target wants in the file, besides the photo's own."""

    def test(self) -> CheckResult:
        """The "test connection" answer; never raises for a target that is merely unusable."""

    def send(
        self,
        built: BuiltFile | None,
        item: ExportItem,
        album: Any,
        photo: Photo,
    ) -> SendResult:
        """Sends the file. `built` is None for an item that is already `sent`: only the album
        step is left. `album` is None when the photo has none (and the target wants none)."""

    def describe_error(self, error: Exception) -> str:
        """A short code for the failed item."""

    def close(self) -> None:
        """Frees what the client holds; called once at the end of its batch."""
