import itertools
import logging
from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

import numpy as np
from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session, aliased

from umseitig.analysis.hash import THRESHOLD, distances, pack
from umseitig.analysis.schedule import enqueue_analysis
from umseitig.config import get_settings
from umseitig.db import make_engine
from umseitig.jobs.registry import register
from umseitig.models import DuplicatePair, Photo, PhotoSide, SourceFile

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Candidate:
    photo_id: UUID
    scanned_at: datetime
    has_back: bool
    quality: float | None
    sha256: str | None
    page_index: int
    hashes: tuple[str, ...] | None


def delete_pairs(db: Session, photo_ids: Collection[UUID]) -> None:
    ids = list(photo_ids)
    db.execute(
        delete(DuplicatePair).where(
            or_(DuplicatePair.photo_a.in_(ids), DuplicatePair.photo_b.in_(ids))
        )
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
            )
        )
    return sorted(found, key=lambda c: c.photo_id)


def suggested_keep(a: Candidate, b: Candidate) -> UUID:
    """The better scan: higher quality, then the one with a back, then the older import."""

    def rank(c: Candidate) -> tuple[float, bool, float]:
        return (-1 if c.quality is None else c.quality, c.has_back, -c.scanned_at.timestamp())

    return (b if rank(b) > rank(a) else a).photo_id


def find_pairs(db: Session) -> int:
    """Adds the pairs not yet known and returns how many; never touches an existing pair."""
    found = _candidates(db)
    by_id = {c.photo_id: c for c in found}
    known = {(p.photo_a, p.photo_b): p for p in db.scalars(select(DuplicatePair))}
    new: dict[tuple[UUID, UUID], tuple[str, int, int]] = {}  # kind, distance, rotation

    by_file: dict[tuple[str, int], list[Candidate]] = defaultdict(list)
    for c in found:
        if c.sha256 is not None:
            by_file[c.sha256, c.page_index].append(c)
    for same in by_file.values():
        for first, second in itertools.combinations(same, 2):  # in id order
            new[first.photo_id, second.photo_id] = ("identical", 0, 0)

    analysed = [c for c in found if c.hashes is not None]
    if len(analysed) > 1:
        rotated = np.stack([pack(c.hashes) for c in analysed if c.hashes])
        plain = rotated[:, 0, :]
        for i, mine in enumerate(analysed[:-1]):
            nearest, turn = distances(rotated[i], plain[i + 1 :])
            for offset in np.flatnonzero(nearest <= THRESHOLD):
                other = analysed[i + 1 + int(offset)]
                found_at = ("similar", int(nearest[offset]), int(turn[offset]))
                new.setdefault((mine.photo_id, other.photo_id), found_at)

    for (a, b), (kind, distance, rotation) in new.items():
        if (a, b) not in known:
            db.add(
                DuplicatePair(
                    photo_a=a,
                    photo_b=b,
                    kind=kind,
                    distance=distance,
                    rotation=rotation,
                    suggested_keep=suggested_keep(by_id[a], by_id[b]),
                )
            )
    for (a, b), pair in known.items():
        if pair.state == "open" and a in by_id and b in by_id:  # new analysis may change the pick
            pair.suggested_keep = suggested_keep(by_id[a], by_id[b])
    db.flush()
    return len(new.keys() - known.keys())


@register("duplicates.search")
def search_job(_: dict[str, Any]) -> None:
    engine = make_engine(get_settings().database_url)
    try:
        with Session(engine) as db, db.begin():
            log.info("duplicate search found %d new pairs", find_pairs(db))
    finally:
        engine.dispose()
