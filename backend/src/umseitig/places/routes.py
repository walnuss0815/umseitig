from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel

from umseitig.auth.deps import Role, require_role
from umseitig.models import User
from umseitig.places.lookup import Candidate, is_clear, lookup

router = APIRouter(prefix="/api/v1/places")

Editor = Annotated[User, Depends(require_role(Role.editor))]


class PlacesOut(BaseModel):
    candidates: list[Candidate]
    clear: bool


@router.get("")
def search_places(
    request: Request, _: Editor, q: Annotated[str, Query(min_length=2, max_length=100)]
) -> PlacesOut:
    found = lookup(q, db_path=request.app.state.settings.places_db)
    return PlacesOut(candidates=found, clear=is_clear(found))
