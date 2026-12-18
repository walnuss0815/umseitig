import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import groupby
from uuid import UUID


def natural_key(name: str) -> tuple[object, ...]:
    parts = re.split(r"(\d+)", name.casefold())
    return tuple(int(p) if i % 2 else p for i, p in enumerate(parts))


@dataclass(frozen=True)
class ScanImage:
    side_id: UUID
    file_id: UUID
    file_name: str
    first_seen_at: datetime
    page_index: int
    page_count: int
    is_blank: bool
    looks_like_photo: bool


@dataclass(frozen=True)
class Warning:
    code: str
    side_id: UUID | None = None
    file_id: UUID | None = None


@dataclass(frozen=True)
class Pair:
    front: UUID
    back: UUID | None


@dataclass(frozen=True)
class LoadResult:
    envelope: list[UUID]
    pairs: list[Pair]
    waiting_backs: list[UUID]
    order: list[UUID]
    warnings: list[Warning]


def assign_loads(files: list[tuple[UUID, datetime]], pause: timedelta) -> dict[UUID, int]:
    loads: dict[UUID, int] = {}
    load = 0
    previous: datetime | None = None
    for file_id, seen in sorted(files, key=lambda f: f[1]):
        if previous is None or seen - previous > pause:
            load += 1
        loads[file_id] = load
        previous = seen
    return loads


def pair_load(
    images: list[ScanImage],
    mode: str,
    *,
    envelope_file: UUID | None = None,
    failed_files: Sequence[UUID] = (),
    single_page_ok: bool = False,
) -> LoadResult:
    ordered = sorted(
        images,
        key=lambda i: (natural_key(i.file_name), i.first_seen_at, i.file_id, i.page_index),
    )
    envelope = [i.side_id for i in ordered if i.file_id == envelope_file]
    rest = [i for i in ordered if i.file_id != envelope_file]

    by_side = {i.side_id: i for i in rest}
    pairs: list[Pair] = []
    waiting: list[UUID] = []
    order: list[UUID] = []
    warnings: list[Warning] = []

    def add_pairs(sides: list[UUID]) -> None:
        for n in range(0, len(sides) - 1, 2):
            pairs.append(Pair(sides[n], sides[n + 1]))
        order.extend(sides)

    if mode == "two_page":
        for _, group in groupby(rest, key=lambda i: i.file_id):
            sides = [i.side_id for i in group]
            if len(sides) == 1:
                pairs.append(Pair(sides[0], None))
                order.append(sides[0])
                if not single_page_ok:
                    warnings.append(Warning("odd_pages", side_id=sides[0]))
                continue
            add_pairs(sides)
            if len(sides) % 2:
                waiting.append(sides[-1])
                warnings.append(Warning("odd_pages", side_id=sides[-1]))
    elif mode == "scan_order":
        sides = [i.side_id for i in rest]
        add_pairs(sides)
        if len(sides) % 2:
            waiting.append(sides[-1])
            warnings.append(Warning("odd_count", side_id=sides[-1]))
    elif mode == "fronts_only":
        for i in rest:
            pairs.append(Pair(i.side_id, None))
            order.append(i.side_id)
    else:
        raise ValueError(f"unknown pairing mode: {mode}")

    backs = [p.back for p in pairs if p.back is not None] + waiting
    warnings += [
        Warning("blank_front", side_id=p.front) for p in pairs if by_side[p.front].is_blank
    ]
    warnings += [
        Warning("photo_like_back", side_id=b) for b in backs if by_side[b].looks_like_photo
    ]
    warnings += [Warning("failed_file", file_id=f) for f in failed_files]
    return LoadResult(envelope, pairs, waiting, order, warnings)
