import itertools
import logging
from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

import numpy as np
from sqlalchemy import delete, or_, select, update
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session, aliased

from umseitig.ai.schedule import enqueue_missing_orientations
from umseitig.analysis.hash import THRESHOLD, distances, distances_from, pack
from umseitig.analysis.schedule import enqueue_analysis
from umseitig.config import get_settings
from umseitig.db import make_engine
from umseitig.jobs.registry import register
from umseitig.models import DuplicatePair, Photo, PhotoSide, SourceFile
from umseitig.models import now as utcnow

log = logging.getLogger(__name__)

BATCH = 500


@dataclass(frozen=True)
class Candidate:
    photo_id: UUID
    scanned_at: datetime
    has_back: bool
    quality: float | None
    sha256: str | None
    page_index: int
    hashes: tuple[str, ...] | None
    side_id: UUID | None = None
    version: int | None = None  # the analysed_version of the hashes
    searched: bool = False  # compared against the library at this version already


def delete_pairs(db: Session, photo_ids: Collection[UUID]) -> None:
    ids = list(photo_ids)
    affected = or_(DuplicatePair.photo_a.in_(ids), DuplicatePair.photo_b.in_(ids))
    # locked in key order first, as every other writer of pair rows does, so none can deadlock
    db.execute(
        select(DuplicatePair.photo_a)
        .where(affected)
        .order_by(DuplicatePair.photo_a, DuplicatePair.photo_b)
        .with_for_update()
    ).all()
    db.execute(delete(DuplicatePair).where(affected))


def clear_side_references(db: Session, side_ids: Collection[UUID]) -> None:
    """Forgets merged back sides that are about to be deleted; the pair itself stays."""
    ids = list(side_ids)
    for column in ("merged_back_side_id", "merged_displaced_back_side_id"):
        db.execute(
            update(DuplicatePair)
            .where(getattr(DuplicatePair, column).in_(ids))
            .values({column: None})
        )


def _candidates(db: Session) -> list[Candidate]:
    """The visible, not trashed photos in id order; queues the analysis of those that lack one."""
    front, back = aliased(PhotoSide), aliased(PhotoSide)
    rows = db.execute(
        select(Photo.id, Photo.scanned_at, front, back.id, SourceFile.sha256)
        .join(front, (front.photo_id == Photo.id) & (front.kind == "front"))
        .join(SourceFile, SourceFile.id == front.source_file_id)
        .outerjoin(back, (back.photo_id == Photo.id) & (back.kind == "back"))
        .where(Photo.visible.is_(True), Photo.deleted_at.is_(None))
        .execution_options(populate_existing=True)
    ).all()
    found = []
    for photo_id, scanned_at, side, back_id, sha256 in rows:
        current = side.analysed_version == side.edit_version and side.hash_0 is not None
        if not current:
            enqueue_analysis(db, side.id, side.edit_version)
        found.append(
            Candidate(
                photo_id,
                scanned_at,
                back_id is not None,
                side.quality_total if current else None,
                sha256,
                side.page_index,
                tuple(h for h in (side.hash_0, side.hash_90, side.hash_180, side.hash_270) if h)
                if current
                else None,
                side.id,
                side.analysed_version,
                current and side.searched_version == side.analysed_version,
            )
        )
    return sorted(found, key=lambda c: c.photo_id)


def suggested_keep(a: Candidate, b: Candidate) -> UUID:
    """The better scan: higher quality, then the one with a back, then the older import."""

    def rank(c: Candidate) -> tuple[float, bool, float]:
        return (-1 if c.quality is None else c.quality, c.has_back, -c.scanned_at.timestamp())

    return (b if rank(b) > rank(a) else a).photo_id


Found = dict[tuple[UUID, UUID], tuple[str, int, int]]  # (photo_a, photo_b): kind, distance, turn


def compare(found: list[Candidate], fresh: Collection[UUID] | None = None) -> Found:
    """All pairs among the candidates that look alike; reads no database.

    In every pair photo_a has the lower id and `rotation` is how far photo_a is turned clockwise
    to look like photo_b. With `fresh`, the similar pairs are only those with a photo of it, so a
    search costs the size of `fresh` times the library, not its square.
    """
    result: Found = {}
    by_file: dict[tuple[str, int], list[Candidate]] = defaultdict(list)
    for c in found:
        if c.sha256 is not None:
            by_file[c.sha256, c.page_index].append(c)
    for same in by_file.values():
        for first, second in itertools.combinations(same, 2):  # in id order
            result[first.photo_id, second.photo_id] = ("identical", 0, 0)

    analysed = [c for c in found if c.hashes is not None]
    if len(analysed) > 1:
        rotated = np.stack([pack(c.hashes) for c in analysed if c.hashes])
        plain = rotated[:, 0, :]
        for i, mine in enumerate(analysed):
            if fresh is not None and mine.photo_id not in fresh:
                continue
            if i < len(analysed) - 1:
                nearest, turn = distances(rotated[i], plain[i + 1 :])
                for offset in np.flatnonzero(nearest <= THRESHOLD):
                    other = analysed[i + 1 + int(offset)]
                    found_at = ("similar", int(nearest[offset]), int(turn[offset]))
                    result.setdefault((mine.photo_id, other.photo_id), found_at)
            if fresh is not None and i:  # the lower ids turn, so they are on the other side
                nearest, turn = distances_from(rotated[:i], plain[i])
                for index in np.flatnonzero(nearest <= THRESHOLD):
                    found_at = ("similar", int(nearest[index]), int(turn[index]))
                    result.setdefault((analysed[int(index)].photo_id, mine.photo_id), found_at)
    return result


def store(db: Session, found: list[Candidate], pairs: Found) -> int:
    """Inserts the pairs that are not there yet and returns how many were new.

    A pair that exists in any state, or appears meanwhile, stays as it is; pairs of photos that
    are gone by now are dropped. An open pair of similar photos goes when both have a current
    analysis and no longer look alike.
    """
    by_id = {c.photo_id: c for c in found}
    ids = sorted({i for key in pairs for i in key})
    # shared locks: a purge waits for this transaction, so no photo goes while its pairs are added
    alive = {
        i
        for start in range(0, len(ids), BATCH)
        for i in db.scalars(
            select(Photo.id)
            .where(Photo.id.in_(ids[start : start + BATCH]))
            .with_for_update(read=True)
        )
    }
    pairs = {key: value for key, value in pairs.items() if alive.issuperset(key)}
    rows = [
        {
            "photo_a": a,
            "photo_b": b,
            "kind": kind,
            "distance": distance,
            "rotation": rotation,
            "suggested_keep": suggested_keep(by_id[a], by_id[b]),
            "state": "open",
            "created_at": utcnow(),
        }
        for (a, b), (kind, distance, rotation) in pairs.items()
    ]
    insert = postgresql.insert if db.get_bind().dialect.name == "postgresql" else sqlite.insert
    added = 0
    for start in range(0, len(rows), BATCH):
        statement = insert(DuplicatePair).values(rows[start : start + BATCH])
        done = db.execute(statement.on_conflict_do_nothing().returning(DuplicatePair.photo_a))
        added += len(done.all())
    # locked in key order, as a merge and a restore lock their pairs: photos first, pairs by key
    open_pairs = (
        select(DuplicatePair)
        .where(DuplicatePair.state == "open")
        .order_by(DuplicatePair.photo_a, DuplicatePair.photo_b)
        .with_for_update()
    )
    for pair in db.scalars(open_pairs):
        if pair.photo_a in by_id and pair.photo_b in by_id:  # new analysis may change the pick
            one, two = by_id[pair.photo_a], by_id[pair.photo_b]
            # a new crop, also an automatic one that came late, may have parted the photos
            if pair.kind == "similar" and one.hashes and two.hashes and not compare([one, two]):
                db.delete(pair)
                continue
            pair.suggested_keep = suggested_keep(one, two)
    db.commit()
    return added


def find_pairs(db: Session) -> int:
    """Adds the pairs not yet known and returns how many; never touches an existing pair.

    Three steps, so no transaction stays open during the comparison: read the candidates and queue
    their missing analyses, compare, insert. Only the photos not compared at their current analysis
    yet are held against the library; a photo that leaves the candidates is compared again when it
    returns, as photos may have come meanwhile.
    """
    found = _candidates(db)
    known = {tuple(row) for row in db.execute(select(DuplicatePair.photo_a, DuplicatePair.photo_b))}
    gone = select(Photo.id).where(or_(Photo.visible.is_(False), Photo.deleted_at.is_not(None)))
    db.execute(
        update(PhotoSide)
        .where(PhotoSide.photo_id.in_(gone), PhotoSide.searched_version.is_not(None))
        .values(searched_version=None)
    )
    db.commit()
    fresh = [c for c in found if c.hashes and not c.searched]
    pairs = {
        key: value
        for key, value in compare(found, {c.photo_id for c in fresh}).items()
        if key not in known
    }
    added = store(db, found, pairs)
    for version in {c.version for c in fresh}:
        ids = [c.side_id for c in fresh if c.version == version]
        for start in range(0, len(ids), BATCH):
            db.execute(
                update(PhotoSide)
                .where(
                    PhotoSide.id.in_(ids[start : start + BATCH]),
                    PhotoSide.analysed_version == version,
                )
                .values(searched_version=version)
            )
    db.commit()
    return added


@register("duplicates.search")
def search_job(_: dict[str, Any]) -> None:
    settings = get_settings()
    engine = make_engine(settings.database_url)
    try:
        with Session(engine) as db:
            log.info("duplicate search found %d new pairs", find_pairs(db))
            # every change that shows a photo schedules this search, so it also catches the
            # sides whose render finished before they were shown
            enqueue_missing_orientations(db, settings.orientation_model)
            db.commit()
    finally:
        engine.dispose()
