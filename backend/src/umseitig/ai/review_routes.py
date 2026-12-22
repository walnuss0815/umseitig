import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict

from umseitig.ai import review
from umseitig.ai.review import SuggestionOut
from umseitig.auth.deps import Role, require_role
from umseitig.db import DbSession
from umseitig.library.schemas import PhotoOut
from umseitig.models import User

router = APIRouter(prefix="/api/v1")

Editor = Annotated[User, Depends(require_role(Role.editor))]
State = Literal["open", "accepted", "edited", "ignored", "auto_saved", "undone", "replaced"]


class AcceptIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # the photo's version, or the album's for an album suggestion
    version: int
    # an edited value: date text, text, a rotation, a place (or `{"place_id": n}` or
    # `{"source": "custom" | "geonames", "place_id": id}` among the candidates); without it the
    # suggested value is written
    value: Any = None


class VersionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int


class PeriodIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int


class PeriodOut(BaseModel):
    changed: int
    batch_id: uuid.UUID


class SuggestionCount(BaseModel):
    open_count: int


class UndoAutoIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    photo_ids: list[uuid.UUID] | None = None
    album_id: uuid.UUID | None = None


@router.get("/suggestions")
def list_suggestions(
    _: Editor,
    db: DbSession,
    album_id: uuid.UUID | None = None,
    photo_id: uuid.UUID | None = None,
    state: State = "open",
    limit: Annotated[int, Query(ge=1, le=1000)] = 500,
) -> list[SuggestionOut]:
    """The suggestions of a photo, or of an album and its photos: the album's own first, then the
    photos', oldest first. A cut at `limit` keeps the album's own."""
    return review.list_suggestions(
        db, album_id=album_id, photo_id=photo_id, state=state, limit=limit
    )


@router.get("/suggestions/count")
def count_suggestions(_: Editor, db: DbSession) -> SuggestionCount:
    """The number of photos with an open suggestion: the badge of the review."""
    return SuggestionCount(open_count=review.open_count(db))


@router.post("/suggestions/{suggestion_id}/accept")
def accept(suggestion_id: uuid.UUID, body: AcceptIn, user: Editor, db: DbSession) -> SuggestionOut:
    return review.accept(db, user, suggestion_id, body.version, body.value)


@router.post("/suggestions/{suggestion_id}/ignore")
def ignore(suggestion_id: uuid.UUID, user: Editor, db: DbSession) -> SuggestionOut:
    return review.ignore(db, user, suggestion_id)


@router.post("/photos/{photo_id}/suggestions/accept-all")
def accept_all(photo_id: uuid.UUID, body: VersionIn, user: Editor, db: DbSession) -> PhotoOut:
    return review.accept_all(db, user, photo_id, body.version)


@router.post("/albums/{album_id}/period/apply")
def apply_period(album_id: uuid.UUID, body: PeriodIn, user: Editor, db: DbSession) -> PeriodOut:
    """Gives every undated photo of the album the album's period as its date."""
    return PeriodOut(**review.apply_period(db, user, album_id, body.version))


@router.post("/ai/auto/undo")
def undo_auto(body: UndoAutoIn, user: Editor, db: DbSession) -> dict[str, int]:
    """Takes back the dates that were saved without review: of these photos, or of an album."""
    return {"undone": review.undo_auto(db, user, body.photo_ids, body.album_id)}
