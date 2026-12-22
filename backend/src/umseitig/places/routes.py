from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel

from umseitig.auth.deps import Role, require_role
from umseitig.db import DbSession
from umseitig.models import User
from umseitig.places.lookup import Candidate, clear, search

router = APIRouter(prefix="/api/v1/places")

Editor = Annotated[User, Depends(require_role(Role.editor))]


class PlacesOut(BaseModel):
    candidates: list[Candidate]
    clear: bool


@router.get("")
def search_places(
    request: Request,
    _: Editor,
    db: DbSession,
    q: Annotated[str, Query(min_length=2, max_length=100)],
    prefix: bool = False,
) -> PlacesOut:
    found = search(q, db, places_db=request.app.state.settings.places_db, prefix=prefix)
    return PlacesOut(candidates=found, clear=clear(found))
