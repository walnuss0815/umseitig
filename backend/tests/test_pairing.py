from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from umseitig.imports.pairing import (
    Pair,
    ScanImage,
    Warning,
    assign_loads,
    natural_key,
    pair_load,
)

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def img(
    name: str,
    page: int = 0,
    count: int = 1,
    *,
    seen: int = 0,
    blank: bool = False,
    photo: bool = False,
    file_id: UUID | None = None,
) -> ScanImage:
    return ScanImage(
        side_id=uuid4(),
        file_id=file_id or uuid4(),
        file_name=name,
        first_seen_at=T0 + timedelta(seconds=seen),
        page_index=page,
        page_count=count,
        is_blank=blank,
        looks_like_photo=photo,
    )


def pdf(name: str, pages: int, **kw: bool) -> list[ScanImage]:
    fid = uuid4()
    return [img(name, i, pages, file_id=fid, **kw) for i in range(pages)]


def test_natural_key_orders_numbers_and_ignores_case() -> None:
    names = ["scan10", "Scan9", "scan1"]
    assert sorted(names, key=natural_key) == ["scan1", "Scan9", "scan10"]


def test_natural_key_does_not_crash_on_non_decimal_digits() -> None:
    names = ["scan10.jpg", "scan².jpg", "①.jpg", "²", "a1²3.jpg", "scan9.jpg", "Scan1.jpg"]
    assert sorted(names, key=natural_key) == [
        "a1²3.jpg",
        "Scan1.jpg",
        "scan9.jpg",
        "scan10.jpg",
        "scan².jpg",
        "²",
        "①.jpg",
    ]


def test_same_name_and_time_files_do_not_interleave_pages() -> None:
    a, b = pdf("x.pdf", 2), pdf("x.pdf", 2)
    r = pair_load([a[0], b[0], a[1], b[1]], "two_page")
    assert sorted((p.front, p.back) for p in r.pairs) == sorted(
        [(a[0].side_id, a[1].side_id), (b[0].side_id, b[1].side_id)]
    )
    assert r.warnings == []


def test_assign_loads_gap_equal_to_pause_stays_in_load() -> None:
    a, b, c = uuid4(), uuid4(), uuid4()
    pause = timedelta(seconds=60)
    files = [
        (a, T0),
        (b, T0 + pause),
        (c, T0 + pause + pause + timedelta(seconds=1)),
    ]
    assert assign_loads(files, pause) == {a: 1, b: 1, c: 2}


def test_assign_loads_sorts_by_time() -> None:
    a, b = uuid4(), uuid4()
    pause = timedelta(seconds=60)
    files = [(b, T0 + pause + timedelta(seconds=1)), (a, T0)]
    assert assign_loads(files, pause) == {a: 1, b: 2}


def test_assign_loads_empty() -> None:
    assert assign_loads([], timedelta(seconds=60)) == {}


def test_scan_order_alternates_front_back() -> None:
    images = [img(f"s{i}") for i in range(4)]
    r = pair_load(images, "scan_order")
    ids = [i.side_id for i in images]
    assert r.pairs == [Pair(ids[0], ids[1]), Pair(ids[2], ids[3])]
    assert r.waiting_backs == []
    assert r.order == ids
    assert r.warnings == []


def test_scan_order_missing_back_leaves_last_waiting() -> None:
    images = [img(f"s{i}") for i in range(5)]
    r = pair_load(images, "scan_order")
    ids = [i.side_id for i in images]
    assert r.pairs == [Pair(ids[0], ids[1]), Pair(ids[2], ids[3])]
    assert r.waiting_backs == [ids[4]]
    assert ids[4] not in {p.front for p in r.pairs}
    assert r.warnings == [Warning("odd_count", side_id=ids[4])]
    assert r.order == ids


def test_scan_order_single_image_is_waiting_back_not_front() -> None:
    only = img("s1")
    r = pair_load([only], "scan_order")
    assert r.pairs == []
    assert r.waiting_backs == [only.side_id]


def test_two_page_pairs_pages_per_file() -> None:
    a, b = pdf("a.pdf", 4), pdf("b.pdf", 2)
    r = pair_load(b + a, "two_page")
    assert r.pairs == [
        Pair(a[0].side_id, a[1].side_id),
        Pair(a[2].side_id, a[3].side_id),
        Pair(b[0].side_id, b[1].side_id),
    ]
    assert r.warnings == []


def test_two_page_single_page_file_is_front_without_back() -> None:
    one = img("a.jpg")
    r = pair_load([one], "two_page")
    assert r.pairs == [Pair(one.side_id, None)]
    assert r.waiting_backs == []
    assert r.warnings == [Warning("odd_pages", side_id=one.side_id)]


def test_two_page_single_page_ok_has_no_warning() -> None:
    one = img("a.jpg")
    r = pair_load([one], "two_page", single_page_ok=True)
    assert r.pairs == [Pair(one.side_id, None)]
    assert r.warnings == []


def test_two_page_odd_count_leaves_last_page_waiting() -> None:
    f = pdf("a.pdf", 3)
    r = pair_load(f, "two_page", single_page_ok=True)
    assert r.pairs == [Pair(f[0].side_id, f[1].side_id)]
    assert r.waiting_backs == [f[2].side_id]
    assert r.warnings == [Warning("odd_pages", side_id=f[2].side_id)]


def test_fronts_only_every_image_is_front() -> None:
    images = [img(f"s{i}") for i in range(3)]
    r = pair_load(images, "fronts_only")
    assert r.pairs == [Pair(i.side_id, None) for i in images]
    assert r.waiting_backs == []
    assert r.warnings == []


def test_envelope_two_page_file_does_not_shift_pairs() -> None:
    env = pdf("a_env.pdf", 2)
    rest = [img(f"b{i}") for i in range(4)]
    r = pair_load(env + rest, "scan_order", envelope_file=env[0].file_id)
    assert r.envelope == [env[0].side_id, env[1].side_id]
    assert r.pairs == [
        Pair(rest[0].side_id, rest[1].side_id),
        Pair(rest[2].side_id, rest[3].side_id),
    ]
    assert r.order == [i.side_id for i in rest]
    assert r.warnings == []


def test_sorts_naturally_then_by_first_seen_then_page() -> None:
    n10, n9 = img("scan10"), img("scan9")
    r = pair_load([n10, n9], "scan_order")
    assert r.pairs == [Pair(n9.side_id, n10.side_id)]

    late, early = img("x", seen=5), img("x", seen=1)
    r = pair_load([late, early], "scan_order")
    assert r.pairs == [Pair(early.side_id, late.side_id)]


def test_blank_front_and_photo_like_back_warn() -> None:
    front = img("a", blank=True)
    back = img("b", photo=True)
    r = pair_load([front, back], "scan_order")
    assert r.warnings == [
        Warning("blank_front", side_id=front.side_id),
        Warning("photo_like_back", side_id=back.side_id),
    ]


def test_blank_back_and_photo_like_front_do_not_warn() -> None:
    r = pair_load([img("a", photo=True), img("b", blank=True)], "scan_order")
    assert r.warnings == []


def test_failed_files_warn() -> None:
    bad = uuid4()
    r = pair_load([], "scan_order", failed_files=[bad])
    assert r.warnings == [Warning("failed_file", file_id=bad)]
