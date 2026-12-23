import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from pydantic.json_schema import SkipJsonSchema
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from umseitig.auth.deps import Role, require_role
from umseitig.db import DbSession, lock_rows
from umseitig.imports.schemas import AlbumRef
from umseitig.library.photos import bulk_edit, lock_photos, refuse
from umseitig.library.schemas import BulkIn, BulkItem, BulkSet, PlaceIn
from umseitig.models import Album, CustomPlace, Photo, User
from umseitig.places.backfill import queue_open_custom
from umseitig.places.custom import lock_names, reset_backfill, taken
from umseitig.places.normalise import place_key

router = APIRouter(prefix="/api/v1/custom-places")

Viewer = Annotated[User, Depends(require_role(Role.viewer))]
Editor = Annotated[User, Depends(require_role(Role.editor))]
MAX_ALIASES = 50
APPLY_LIMIT = 1000
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Aliases = Annotated[list[Text], Field(max_length=MAX_ALIASES)]
Latitude = Annotated[float, Field(ge=-90, le=90)]
Longitude = Annotated[float, Field(ge=-180, le=180)]


class CustomPlaceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Text
    aliases: Aliases
    latitude: Latitude
    longitude: Longitude


class CustomPlacePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int
    # omit a field to leave it unchanged; null is refused below, so the schema does not offer it
    name: Text | SkipJsonSchema[None] = None
    aliases: Aliases | SkipJsonSchema[None] = None
    latitude: Latitude | SkipJsonSchema[None] = None
    longitude: Longitude | SkipJsonSchema[None] = None

    @model_validator(mode="after")
    def _complete(self) -> CustomPlacePatch:
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude go together")
        if any(getattr(self, f) is None for f in self.model_fields_set):
            raise ValueError("a field that is sent cannot be null")
        return self


class AliasIn(BaseModel):
    alias: Text


class CustomPlaceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    aliases: list[str]
    latitude: float
    longitude: float
    version: int
    updated_at: datetime


class CustomPlaceSaved(BaseModel):
    place: CustomPlaceOut
    photo_count: int
    albums: list[AlbumRef]


class OldPlace(BaseModel):
    name: str
    latitude: Latitude
    longitude: Longitude


class ApplyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    old: OldPlace


class ApplyOut(BaseModel):
    batch_id: uuid.UUID | None
    changed: int
    remaining: int
    albums: list[AlbumRef]


def _aliases(name: str, aliases: list[str]) -> list[str]:
    """Without duplicates by `place_key` and without the place's own name."""
    seen = {place_key(name)}
    kept = []
    for alias in aliases:
        if (key := place_key(alias)) not in seen:
            seen.add(key)
            kept.append(alias)
    return kept


def _check(db: Session, names: list[str], place: CustomPlace | None) -> None:
    if not all(place_key(n) for n in names):
        raise refuse(422, "place_name_empty")  # nothing is left of it once folded, e.g. "-"
    if taken(db, names, other_than=place.id if place else None):
        raise refuse(409, "place_name_taken")


def _get(db: Session, place_id: uuid.UUID) -> CustomPlace:
    place = db.get(CustomPlace, place_id)
    if place is None:
        raise HTTPException(status_code=404, detail="not_found")
    return place


def _renamed(old: OldPlace, new: OldPlace) -> bool:
    return place_key(old.name) != place_key(new.name)


def _affected(db: Session, old: OldPlace, new: OldPlace) -> list[Photo]:
    """The photos at the old coordinates that the new coordinates or a rename would change."""
    # shortcut: every photo at the old coordinates is loaded, slow beyond a few thousand; filter
    # and count in SQL then
    photos = db.scalars(
        select(Photo)
        .where(
            Photo.visible.is_(True),
            Photo.deleted_at.is_(None),
            Photo.latitude == old.latitude,
            Photo.longitude == old.longitude,
        )
        .order_by(Photo.id)
    )
    moved = (old.latitude, old.longitude) != (new.latitude, new.longitude)
    renamed = _renamed(old, new)
    return [p for p in photos if moved or (renamed and _named(p, old))]


def _named(photo: Photo, old: OldPlace) -> bool:
    return photo.place_name is not None and place_key(photo.place_name) == place_key(old.name)


def _albums_at(db: Session, old: OldPlace) -> list[AlbumRef]:
    found = db.execute(
        select(Album.id, Album.name)
        .where(Album.latitude == old.latitude, Album.longitude == old.longitude)
        .order_by(func.lower(Album.name), Album.id)
    )
    return [AlbumRef(id=i, name=n) for i, n in found]


def _spot(place: CustomPlace) -> OldPlace:
    return OldPlace(name=place.name, latitude=place.latitude, longitude=place.longitude)


@router.get("")
def list_custom_places(_: Viewer, db: DbSession) -> list[CustomPlaceOut]:
    places = sorted(db.scalars(select(CustomPlace)), key=lambda p: place_key(p.name))
    return [CustomPlaceOut.model_validate(p) for p in places]


@router.post("", status_code=201)
def create_custom_place(body: CustomPlaceIn, user: Editor, db: DbSession) -> CustomPlaceOut:
    lock_names(db)
    aliases = _aliases(body.name, body.aliases)
    _check(db, [body.name, *aliases], None)
    place = CustomPlace(
        name=body.name,
        aliases=aliases,
        latitude=body.latitude,
        longitude=body.longitude,
        created_by=user.id,
    )
    db.add(place)
    db.flush()
    reset_backfill(db)
    return CustomPlaceOut.model_validate(place)


@router.patch("/{place_id}")
def patch_custom_place(
    place_id: uuid.UUID, body: CustomPlacePatch, _: Editor, db: DbSession
) -> CustomPlaceSaved:
    lock_names(db)
    place = _get(db, place_id)
    if place.version != body.version:
        current = CustomPlaceOut.model_validate(place).model_dump(mode="json")
        raise refuse(409, "version_conflict", current=current)
    old = _spot(place)
    names = (place.name, list(place.aliases))
    name = body.name or place.name
    aliases = _aliases(name, place.aliases if body.aliases is None else body.aliases)
    _check(db, [name, *aliases], place)
    place.name, place.aliases = name, aliases
    if body.latitude is not None and body.longitude is not None:
        place.latitude, place.longitude = body.latitude, body.longitude
    place.version += 1
    db.flush()
    if names != (place.name, place.aliases):
        reset_backfill(db)
    new = _spot(place)
    changed = old != new
    if (old.latitude, old.longitude) != (new.latitude, new.longitude):
        queue_open_custom(db, place.id, place.version)
    return CustomPlaceSaved(
        place=CustomPlaceOut.model_validate(place),
        photo_count=len(_affected(db, old, new)) if changed else 0,
        albums=_albums_at(db, old) if changed else [],
    )


@router.post("/{place_id}/apply")
def apply_custom_place(place_id: uuid.UUID, body: ApplyIn, user: Editor, db: DbSession) -> ApplyOut:
    lock_rows(db, CustomPlace, [place_id])
    new = _spot(_get(db, place_id))
    old = body.old
    batch = uuid.uuid4()
    # all rows of the round are locked in id order first, so two applies cannot lock groups
    # crosswise; the photos are read again, as a person may have edited one meanwhile
    locked = lock_photos(db, [p.id for p in _affected(db, old, new)[:APPLY_LIMIT]])
    renamed = _renamed(old, new)
    groups: dict[str | None, list[BulkItem]] = {}
    for photo in (p for p in _affected(db, old, new) if p.id in locked):
        name = new.name if renamed and _named(photo, old) else photo.place_name
        groups.setdefault(name, []).append(BulkItem(photo_id=photo.id, version=photo.version))
    for name, items in groups.items():
        # PlaceIn strips a blank or padded name; the change is logged and can be undone
        place = PlaceIn(name=name, latitude=new.latitude, longitude=new.longitude)
        bulk_edit(db, user, BulkIn(items=items, set=BulkSet(place=place)), batch=batch)
    return ApplyOut(
        batch_id=batch if groups else None,
        changed=sum(len(items) for items in groups.values()),
        remaining=len(_affected(db, old, new)),
        albums=_albums_at(db, old),
    )


@router.delete("/{place_id}", status_code=204)
def delete_custom_place(place_id: uuid.UUID, _: Editor, db: DbSession) -> None:
    lock_names(db)
    place = _get(db, place_id)
    db.delete(place)
    queue_open_custom(db, place.id, place.version)


@router.post("/{place_id}/aliases")
def add_alias(place_id: uuid.UUID, body: AliasIn, _: Editor, db: DbSession) -> CustomPlaceOut:
    lock_names(db)
    place = _get(db, place_id)
    if place_key(body.alias) in {place_key(n) for n in (place.name, *place.aliases)}:
        return CustomPlaceOut.model_validate(place)
    if len(place.aliases) >= MAX_ALIASES:
        raise refuse(422, "too_many_aliases")
    _check(db, [body.alias], place)
    place.aliases = [*place.aliases, body.alias]
    place.version += 1
    db.flush()
    reset_backfill(db)
    return CustomPlaceOut.model_validate(place)
