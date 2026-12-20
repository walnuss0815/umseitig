import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Response

from umseitig.auth.deps import Role, require_role
from umseitig.db import DbSession
from umseitig.library import duplicates
from umseitig.library.schemas import DuplicateCount, DuplicatePage, MergeIn, MergeOut
from umseitig.models import User

router = APIRouter(prefix="/api/v1/duplicates")

Editor = Annotated[User, Depends(require_role(Role.editor))]


@router.get("")
def list_duplicates(
    _: Editor,
    db: DbSession,
    state: Literal["open"] = "open",
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = duplicates.PAGE,
) -> DuplicatePage:
    return duplicates.page(db, cursor=cursor, limit=limit)


@router.get("/count")
def count_duplicates(_: Editor, db: DbSession) -> DuplicateCount:
    return DuplicateCount(open_count=duplicates.open_count(db))


@router.post("/{a}/{b}/not-duplicate", status_code=204)
def not_duplicate(a: uuid.UUID, b: uuid.UUID, _: Editor, db: DbSession) -> Response:
    duplicates.not_duplicate(db, a, b)
    return Response(status_code=204)


@router.post("/{a}/{b}/reopen", status_code=204)
def reopen(a: uuid.UUID, b: uuid.UUID, _: Editor, db: DbSession) -> Response:
    duplicates.reopen(db, a, b)
    return Response(status_code=204)


@router.post("/{a}/{b}/merge")
def merge(a: uuid.UUID, b: uuid.UUID, body: MergeIn, user: Editor, db: DbSession) -> MergeOut:
    return duplicates.merge(db, user, a, b, body)
