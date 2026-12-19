import uuid
from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

PairingMode = Literal["two_page", "scan_order", "fronts_only"]
SessionState = Literal["active", "stopping", "checking", "closed"]
ErrorCode = Literal[
    "unsupported_type",
    "heic_unsupported",
    "too_large",
    "too_many_pixels",
    "password_protected",
    "unreadable",
    "no_pages",
    "disappeared",
    "empty_file",
    "never_readable",
    "import_failed_repeatedly",
    "decode_timeout",
    "read_error",
    "internal_error",
]
FolderErrorCode = Literal["not_writable", "not_readable"]
AlbumName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class AlbumRef(BaseModel):
    id: uuid.UUID
    name: str


class OwnerRef(BaseModel):
    id: uuid.UUID
    display_name: str


class SideOut(BaseModel):
    id: uuid.UUID
    file_name: str
    page_index: int
    is_blank: bool
    looks_like_photo: bool
    preview_400: str | None
    preview_2048: str | None


class WarningOut(BaseModel):
    code: str
    side_id: uuid.UUID | None
    file_id: uuid.UUID | None


class PairOut(BaseModel):
    photo_id: uuid.UUID
    version: int
    front: SideOut
    back: SideOut | None


class LoadOut(BaseModel):
    number: int
    closed: bool
    confirmed: bool
    warnings: list[WarningOut]
    pairs: list[PairOut]
    waiting_backs: list[SideOut]


class FailedFileOut(BaseModel):
    id: uuid.UUID
    name: str
    error: str | None
    code: ErrorCode | None


class SessionOut(BaseModel):
    id: uuid.UUID
    kind: str
    state: SessionState
    pairing_mode: PairingMode
    expects_envelope: bool
    album: AlbumRef | None
    owner: OwnerRef
    started_at: datetime
    stopped_at: datetime | None
    last_file_at: datetime | None
    pending_files: int
    failed_files: list[FailedFileOut]
    envelope: list[SideOut]
    loads: list[LoadOut]
    folder_error: str | None
    folder_error_code: FolderErrorCode | None
    mode_hint: Literal["single_page_files"] | None


class ModeIn(BaseModel):
    pairing_mode: PairingMode


class SessionSummary(BaseModel):
    id: uuid.UUID
    state: SessionState
    kind: str
    album: AlbumRef | None
    owner: OwnerRef
    started_at: datetime
    photo_count: int
    warning_count: int


class SessionIn(BaseModel):
    album_name: AlbumName | None = None
    album_id: uuid.UUID | None = None
    pairing_mode: PairingMode
    expects_envelope: bool

    @model_validator(mode="after")
    def _one_album(self) -> Self:
        if (self.album_name is None) == (self.album_id is None):
            raise ValueError("give exactly one of album_name and album_id")
        return self


class ImportStatus(BaseModel):
    folder_errors: dict[str, str] = Field(default_factory=dict)
    folder_error_codes: dict[str, FolderErrorCode] = Field(default_factory=dict)


class PhotoAction(BaseModel):
    photo_id: uuid.UUID
    version: int


class AttachIn(PhotoAction):
    side_id: uuid.UUID


class SideAction(BaseModel):
    side_id: uuid.UUID
    # the photo as the client saw it; both null for a waiting back
    photo_id: uuid.UUID | None
    version: int | None


class BulkPhoto(BaseModel):
    model_config = ConfigDict(extra="forbid")
    photo_id: uuid.UUID
    version: int


class BulkSide(BaseModel):
    """A waiting back."""

    model_config = ConfigDict(extra="forbid")
    side_id: uuid.UUID


class BulkIn(BaseModel):
    action: Literal["discard", "no_back", "looks_right"]
    items: Annotated[list[BulkPhoto | BulkSide], Field(min_length=1, max_length=1000)]


class BulkOut(BaseModel):
    changed: int


class DiscardAllIn(BaseModel):
    session_id: uuid.UUID
    number: int | None = None


class ConfirmIn(BaseModel):
    session_id: uuid.UUID | None = None
    number: int | None = None
    file_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _one_target(self) -> Self:
        by_load = self.session_id is not None and self.number is not None
        if by_load == (self.file_id is not None):
            raise ValueError("give a session_id and number, or a file_id")
        return self


class UnsessionedOut(BaseModel):
    waiting_backs: list[SideOut]
    warnings: list[WarningOut]


class CheckOut(BaseModel):
    sessions: list[SessionOut]
    unsessioned: UnsessionedOut
