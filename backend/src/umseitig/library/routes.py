import uuid
from datetime import UTC, date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from umseitig.auth.deps import Role, require_role
from umseitig.db import DbSession
from umseitig.library.dates import ParsedDate, Period, parse_date
from umseitig.models import Album, User

router = APIRouter(prefix="/api/v1/dates")

Viewer = Annotated[User, Depends(require_role(Role.viewer))]


class ParseIn(BaseModel):
    text: str = Field(max_length=200)
    album_id: uuid.UUID | None = None


def album_period(album: object) -> Period | None:
    # the period columns come with migration 0005; until then albums have none
    start: date | None = getattr(album, "period_start", None)
    end: date | None = getattr(album, "period_end", None)
    return Period(start, end) if start and end else None


@router.post("/parse")
def parse(body: ParseIn, _: Viewer, db: DbSession) -> ParsedDate:
    period = None
    if body.album_id:
        album = db.get(Album, body.album_id)
        if album is None:
            raise HTTPException(status_code=404, detail="album_not_found")
        period = album_period(album)
    return parse_date(body.text, today=datetime.now(UTC).date(), period=period)
