from dataclasses import dataclass
from typing import Any, Literal, Protocol

from umseitig.export.build import BuiltFile
from umseitig.models import ExportItem


class TargetUnreachable(Exception):
    """The target cannot be used right now (folder missing, server down); items stay untouched."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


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


class TargetClient(Protocol):
    """What the export run needs from a target; one instance serves one batch of items."""

    def check(self) -> None:
        """Raises TargetUnreachable when nothing can be sent now."""

    def prepare_album(self, name: str) -> Any:
        """The target's handle for the album `name`; called once per album and batch."""

    def send(self, built: BuiltFile | None, item: ExportItem, album: Any) -> SendResult:
        """Sends the file. `built` is None for an item that is already `sent`: only the album
        step is left."""

    def describe_error(self, error: Exception) -> str:
        """A short code for the failed item."""
