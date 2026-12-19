import uuid
from datetime import datetime
from typing import Annotated, Any, Self, cast

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import CursorResult, func, select, update
from sqlalchemy.orm import Session

from umseitig.auth.deps import Role, require_role
from umseitig.db import DbSession
from umseitig.export import runs
from umseitig.library.photos import refuse
from umseitig.library.schemas import Strict
from umseitig.models import ExportItem, ExportRun, ExportTarget, User

router = APIRouter(prefix="/api/v1/exports")

Editor = Annotated[User, Depends(require_role(Role.editor))]
FAILED_SHOWN = 1000


class Selection(Strict):
    photo_ids: list[uuid.UUID] | None = Field(None, min_length=1, max_length=runs.MAX_PHOTOS)
    album_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _something(self) -> Self:
        if self.photo_ids is None and self.album_id is None:
            raise ValueError("photo_ids or album_id is needed")
        return self


class PreflightIn(Selection):
    target_id: uuid.UUID | None = None


class ExportIn(Selection):
    target_id: uuid.UUID
    send_anyway: bool = False


class RetryIn(Strict):
    photo_ids: list[uuid.UUID] | None = Field(None, max_length=runs.MAX_PHOTOS)


class PreflightOut(BaseModel):
    photos: int
    undated: int
    unreviewed: int
    already_exported: int


class FailedItem(BaseModel):
    photo_id: uuid.UUID
    album_name: str | None
    file_name: str | None
    error: str | None
    attempts: int


class RunOut(BaseModel):
    id: uuid.UUID
    target_id: uuid.UUID
    target_name: str
    state: str
    album_id: uuid.UUID | None
    started_at: datetime
    finished_at: datetime | None
    error: str | None
    counts: dict[str, int]


class RunDetail(RunOut):
    failed: list[FailedItem]


def _outs(db: Session, rows: list[tuple[ExportRun, str]]) -> list[RunOut]:
    counts = runs.counts(db, [r.id for r, _ in rows])
    return [
        RunOut(
            id=r.id,
            target_id=r.target_id,
            target_name=name,
            state=r.state,
            album_id=r.album_id,
            started_at=r.started_at,
            finished_at=r.finished_at,
            error=r.error,
            counts=counts[r.id],
        )
        for r, name in rows
    ]


def _detail(db: Session, run_id: uuid.UUID) -> RunDetail:
    row = db.execute(
        select(ExportRun, ExportTarget.name)
        .join(ExportTarget, ExportTarget.id == ExportRun.target_id)
        .where(ExportRun.id == run_id)
    ).first()
    if row is None:
        raise refuse(404, "not_found")
    failed = db.scalars(
        select(ExportItem)
        .where(ExportItem.run_id == run_id, ExportItem.state == "failed")
        .order_by(ExportItem.album_name, ExportItem.file_name, ExportItem.photo_id)
        .limit(FAILED_SHOWN)
    )
    return RunDetail(
        **_outs(db, [(row[0], row[1])])[0].model_dump(),
        failed=[
            FailedItem(
                photo_id=i.photo_id,
                album_name=i.album_name,
                file_name=i.file_name,
                error=i.error,
                attempts=i.attempts,
            )
            for i in failed
        ],
    )


def _usable_target(db: Session, target_id: uuid.UUID) -> ExportTarget:
    target = db.scalars(
        select(ExportTarget).where(ExportTarget.id == target_id).with_for_update()
    ).first()
    if target is None:
        raise refuse(404, "target_not_found")
    if not target.enabled:
        raise refuse(409, "target_disabled")
    return target


@router.post("/preflight")
def preflight(body: PreflightIn, _: Editor, db: DbSession) -> PreflightOut:
    photos = runs.select_photos(db, body.photo_ids, body.album_id)
    done = runs.already_exported(db, body.target_id, [p.id for p in photos])
    return PreflightOut(
        photos=len(photos),
        undated=sum(p.date_value is None for p in photos),
        unreviewed=0,  # until M4 defines review
        already_exported=len(done),
    )


@router.post("")
def start_export(body: ExportIn, user: Editor, db: DbSession) -> RunDetail:
    target = _usable_target(db, body.target_id)
    photos = runs.select_photos(db, body.photo_ids, body.album_id)
    run = runs.create_run(
        db, user, target, photos, album_id=body.album_id, send_anyway=body.send_anyway
    )
    return _detail(db, run.id)


@router.get("")
def list_runs(
    _: Editor, db: DbSession, limit: Annotated[int, Query(ge=1, le=200)] = 50
) -> list[RunOut]:
    rows = db.execute(
        select(ExportRun, ExportTarget.name)
        .join(ExportTarget, ExportTarget.id == ExportRun.target_id)
        .order_by(ExportRun.started_at.desc(), ExportRun.id.desc())
        .limit(limit)
    ).all()
    return _outs(db, [(r, n) for r, n in rows])


@router.get("/{run_id}")
def get_run(run_id: uuid.UUID, _: Editor, db: DbSession) -> RunDetail:
    return _detail(db, run_id)


@router.post("/{run_id}/retry")
def retry(run_id: uuid.UUID, _: Editor, db: DbSession, body: RetryIn | None = None) -> RunDetail:
    # the run row is locked, so a batch that is about to end the run sees the new work
    run = db.scalars(select(ExportRun).where(ExportRun.id == run_id).with_for_update()).first()
    if run is None:
        raise refuse(404, "not_found")
    target = db.get(ExportTarget, run.target_id)
    if target is None or not target.enabled:
        raise refuse(409, "target_disabled")
    chosen = body.photo_ids if body else None
    query = update(ExportItem).where(ExportItem.run_id == run_id, ExportItem.state == "failed")
    if chosen is not None:
        query = query.where(ExportItem.photo_id.in_(chosen))
    result = db.execute(
        query.values(state="waiting", error=None, attempts=0).execution_options(
            synchronize_session=False
        )
    )
    if not cast("CursorResult[Any]", result).rowcount:
        # an unfinished run that lost its job is started again; a finished one has nothing to do
        open_items = db.scalar(
            select(func.count()).where(
                ExportItem.run_id == run_id, ExportItem.state.in_(("waiting", "sent"))
            )
        )
        if run.state not in ("waiting", "running") or not open_items:
            raise refuse(409, "nothing_to_retry")
    else:
        run.state, run.finished_at = "waiting", None
    # the job of a finished run gave up its dedupe key before it ended, so this queues a new one;
    # for an unfinished run the existing job is found and nothing is queued twice
    runs.enqueue_run(db, run_id)
    db.flush()
    return _detail(db, run_id)
