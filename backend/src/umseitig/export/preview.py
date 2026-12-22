import uuid
from datetime import datetime

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from umseitig.config import Settings
from umseitig.export import settings as export_settings
from umseitig.export.build import plan_export
from umseitig.export.errors import ExportError
from umseitig.export.metadata import planned_tags
from umseitig.export.names import DEFAULT_PATTERN, NameInput, album_for, assign_names
from umseitig.export.runs import album_names
from umseitig.export.targets.immich import date_unknown, upload_date
from umseitig.models import ExportTarget, Photo


class ExportTag(BaseModel):
    tag: str
    value: str


class TargetPreview(BaseModel):
    id: uuid.UUID
    name: str
    type: str
    folder: str | None
    file_name: str
    extra_keywords: list[str]
    file_created_at: str | None
    file_modified_at: str | None


class ExportPreviewOut(BaseModel):
    tags: list[ExportTag]
    scanned_at: datetime
    date_precision: str | None
    date_approximate: bool
    targets: list[TargetPreview]


def export_preview(db: Session, settings: Settings, photo: Photo) -> ExportPreviewOut:
    """What an export of `photo` would write, from the code the export uses; nothing is rendered
    and no target is opened. File names carry number 1: a taken name is only met at export."""
    language = export_settings.get_content_language(db)
    plan = plan_export(
        db, settings, photo, language=language, template=export_settings.get_template(db)
    )
    if not plan.stored.is_file():
        raise ExportError("source_missing", str(plan.stored))
    own, origin_names = album_names(db, [photo])
    origin = origin_names.get(photo.origin_album_id) if photo.origin_album_id else None
    chosen = album_for(chosen=None, origin=origin, albums=own[photo.id], language=language)
    unfiled = not (origin or own[photo.id])
    targets = []
    rows = db.scalars(
        select(ExportTarget)
        .where(ExportTarget.enabled.is_(True))
        .order_by(func.lower(ExportTarget.name), ExportTarget.id)
    )
    for target in rows:
        immich = target.type == "immich"
        (named,) = assign_names(
            [NameInput(photo.id, chosen, photo.date_value, photo.scanned_at)],
            str(target.settings.get("pattern", DEFAULT_PATTERN)),
        )
        stamp = upload_date(photo) if immich else None
        targets.append(
            TargetPreview(
                id=target.id,
                name=target.name,
                type=target.type,
                folder=None
                if immich and unfiled
                else named.folder,  # Immich files only into albums
                file_name=named.name,
                extra_keywords=list(date_unknown(photo, language)) if immich else [],
                file_created_at=stamp,
                file_modified_at=stamp,
            )
        )
    tags = planned_tags(
        date=plan.date,
        description=plan.description,
        names=plan.names,
        place=plan.place,
        city=plan.city,
    )
    return ExportPreviewOut(
        tags=[ExportTag(tag=tag, value=value) for tag, value in tags],
        scanned_at=photo.scanned_at,
        date_precision=photo.date_precision,
        date_approximate=photo.date_approximate,
        targets=targets,
    )
