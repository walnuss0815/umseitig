import uuid
from datetime import datetime
from typing import Annotated, Any, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from umseitig.imports.schemas import AlbumRef, OwnerRef


def _blank_is_none(value: str | None) -> str | None:
    return (value or "").strip() or None


Text = Annotated[str | None, StringConstraints(max_length=20_000), AfterValidator(_blank_is_none)]
TagName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class TagRef(BaseModel):
    id: uuid.UUID
    name: str


class PhotoSideOut(BaseModel):
    id: uuid.UUID
    rotation: int
    crop: list[list[float]] | None
    edit_version: int
    crop_origin: str


class QualityOut(BaseModel):
    sharpness: float
    exposure: float
    resolution: float
    total: float


class PhotoOut(BaseModel):
    id: uuid.UUID
    version: int
    own_description: str | None
    back_text: str | None
    back_names: str | None
    caption: str | None
    date_value: datetime | None
    date_precision: str | None
    date_approximate: bool
    date_text: str | None
    place_name: str | None
    latitude: float | None
    longitude: float | None
    origin_album_id: uuid.UUID | None
    front: PhotoSideOut | None
    back: PhotoSideOut | None
    albums: list[AlbumRef]
    tags: list[TagRef]
    deleted_at: datetime | None
    quality: QualityOut | None = None  # of the front, editors only
    # who set the current value of a field (manual, accepted, auto, merged); fields nobody set,
    # or that are empty, are missing
    origins: dict[str, str]


class PhotoItem(BaseModel):
    id: uuid.UUID
    version: int
    date_value: datetime | None
    date_precision: str | None
    date_approximate: bool
    date_text: str | None
    front_side_id: uuid.UUID
    front_edit_version: int
    has_back: bool
    auto_date: bool


class PhotoPage(BaseModel):
    items: list[PhotoItem]
    next_cursor: str | None


class Neighbours(BaseModel):
    prev: uuid.UUID | None
    next: uuid.UUID | None


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PlaceIn(Strict):
    name: Text = None
    latitude: Annotated[float | None, Field(ge=-90, le=90)] = None
    longitude: Annotated[float | None, Field(ge=-180, le=180)] = None

    @model_validator(mode="after")
    def _both_or_neither(self) -> Self:
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude go together")
        return self

    def value(self) -> dict[str, Any]:
        return {"name": self.name, "latitude": self.latitude, "longitude": self.longitude}


class PhotoPatch(Strict):
    """Only the fields that are sent are written."""

    version: int
    own_description: Text = None
    back_text: Text = None
    back_names: Text = None
    caption: Text = None
    date_text: Text = None
    place: PlaceIn | None = None
    tags: Annotated[list[TagName], Field(max_length=200)] = []
    albums: Annotated[list[uuid.UUID], Field(max_length=200)] = []


class HistoryOut(BaseModel):
    id: uuid.UUID
    field: str
    old_value: Any
    new_value: Any
    changed_at: datetime
    batch_id: uuid.UUID | None
    changed_by: OwnerRef | None


class UndoIn(Strict):
    change_id: uuid.UUID


class BulkItem(Strict):
    photo_id: uuid.UUID
    version: int


class BulkSet(Strict):
    date_text: Text = None
    place: PlaceIn | None = None
    add_tags: Annotated[list[TagName], Field(max_length=200)] | None = None
    remove_tags: Annotated[list[TagName], Field(max_length=200)] | None = None
    add_album: uuid.UUID | None = None
    remove_album: uuid.UUID | None = None
    rotation_delta: Literal[90, 180, 270] | None = None
    trash: Literal[True] | None = None


class BulkIn(Strict):
    items: Annotated[list[BulkItem], Field(min_length=1, max_length=1000)]
    set: BulkSet

    @model_validator(mode="after")
    def _valid(self) -> Self:
        if len({i.photo_id for i in self.items}) != len(self.items):
            raise ValueError("a photo may appear once")
        if not self.set.model_fields_set:
            raise ValueError("nothing to set")
        return self


class BulkResult(BaseModel):
    batch_id: uuid.UUID
    items: list[BulkItem]


MergeField = Literal[
    "own_description", "back_text", "back_names", "caption", "date", "place", "back"
]


class MergeVersions(Strict):
    a: int
    b: int


class MergeIn(Strict):
    keep: uuid.UUID
    versions: MergeVersions
    choices: dict[MergeField, Literal["keep", "other"]] = {}


class MergeOut(BaseModel):
    photo: PhotoOut
    trashed_id: uuid.UUID
    batch_id: uuid.UUID | None


class KeptChange(BaseModel):
    """What undoing a merge left on the keeper because it was changed after the merge."""

    photo_id: uuid.UUID
    fields: list[str]


class DuplicateOut(BaseModel):
    a: PhotoOut
    b: PhotoOut
    kind: str
    distance: int
    rotation: int
    suggested_keep: uuid.UUID | None


class DuplicatePage(BaseModel):
    items: list[DuplicateOut]
    next_cursor: str | None
    open_count: int


class DuplicateCount(BaseModel):
    open_count: int
