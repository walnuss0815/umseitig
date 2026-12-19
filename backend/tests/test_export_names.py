import datetime as dt
import unicodedata
import uuid

import pytest

from umseitig.export.names import (
    DEFAULT_PATTERN,
    NameInput,
    album_for,
    assign_names,
    check_pattern,
    file_name_for,
    renumbered,
    sanitize,
)


def item(n: int, day: str | None, *, folder: str = "Urlaub", scanned: int = 0) -> NameInput:
    date = dt.datetime.fromisoformat(day) if day else None
    return NameInput(
        uuid.UUID(int=n), folder, date, dt.datetime(2026, 1, 1, 12, scanned, tzinfo=dt.UTC)
    )


def test_sanitize_makes_one_safe_path_part() -> None:
    assert sanitize("a/b\\c") == "a_b_c"
    assert sanitize("..") == "_"
    assert sanitize("../etc") == "__etc"
    assert sanitize(".hidden ") == "hidden"
    assert sanitize("x\x00y\n") == "x_y_"
    assert sanitize("") == "_"
    assert sanitize("Ke\u0301se") == "K\u00e9se"  # NFC
    assert len(sanitize("ä" * 200).encode()) <= 150


def test_album_rules() -> None:
    both = ["Zoo", "alpha"]
    assert album_for(chosen="Pick", origin="Origin", albums=both, language="de") == "Pick"
    assert album_for(chosen=None, origin="Origin", albums=both, language="de") == "Origin"
    assert album_for(chosen=None, origin=None, albums=["Only"], language="de") == "Only"
    assert album_for(chosen=None, origin=None, albums=both, language="de") == "alpha"
    assert album_for(chosen=None, origin=None, albums=[], language="de") == "Ohne Album"
    assert album_for(chosen=None, origin=None, albums=[], language="en") == "No album"


def test_file_names() -> None:
    day = dt.datetime(1974, 6, 14, 12)
    assert file_name_for(DEFAULT_PATTERN, date=day, number=7, album="A") == "1974-06-14_007.jpg"
    assert file_name_for(DEFAULT_PATTERN, date=None, number=1, album="A") == "undated_001.jpg"
    assert file_name_for("{album}-{number}.jpg", date=day, number=12, album="A b") == "A b-012.jpg"
    long = file_name_for("{album}_{number}.jpg", date=day, number=1, album="x" * 300)
    assert len(long.encode()) <= 150
    assert long.endswith("_001.jpg")


@pytest.mark.parametrize(
    "pattern",
    [
        "{date}.jpg",
        "{number}.png",
        "{number}{number}.jpg",
        "{number}/{date}.jpg",
        "{x}{number}.jpg",
    ],
)
def test_bad_patterns(pattern: str) -> None:
    with pytest.raises(ValueError, match="pattern"):
        check_pattern(pattern)


def test_pattern_accepted() -> None:
    check_pattern(DEFAULT_PATTERN)
    check_pattern("{album} {date} {number}.JPG")


def test_renumbered() -> None:
    assert renumbered(DEFAULT_PATTERN, "1974-06-14_001.jpg", "A", 0) == "1974-06-14_001.jpg"
    assert renumbered(DEFAULT_PATTERN, "1974-06-14_001.jpg", "A", 2) == "1974-06-14_003.jpg"
    assert renumbered(DEFAULT_PATTERN, "undated_099.jpg", "A", 1) == "undated_100.jpg"
    # digits in the album name are not mistaken for the number
    assert renumbered("{album}{number}.jpg", "Urlaub 2001.jpg", "Urlaub 2", 1) == "Urlaub 2002.jpg"
    assert renumbered(DEFAULT_PATTERN, "something else.jpg", "A", 1) is None


def test_a_name_that_is_not_raised_stays_as_it_is() -> None:
    assert renumbered(DEFAULT_PATTERN, "whatever.jpg", "A", 0) == "whatever.jpg"


def test_renumbering_works_when_the_album_was_cut_short() -> None:
    album = "ä" * 100
    name = file_name_for("{album}_{number}.jpg", date=None, number=1, album=album)
    assert name != f"{album}_001.jpg"
    assert renumbered("{album}_{number}.jpg", name, album, 2) == name.replace("_001", "_003")


@pytest.mark.parametrize(
    "pattern",
    [
        " {number}.jpg",
        ".{number}.jpg",
        "{date}..{number}.jpg",
        "{date}\n{number}.jpg",
        "Ke\u0301{number}.jpg",
    ],
)
def test_patterns_the_name_cleaning_would_change_are_refused(pattern: str) -> None:
    with pytest.raises(ValueError, match="pattern"):
        check_pattern(pattern)


def test_a_shortened_album_does_not_end_in_a_dot() -> None:
    album = "x" * 141 + "." + "y" * 100
    name = file_name_for("{album}_{number}.jpg", date=None, number=1, album=album)
    assert name == "x" * 141 + "_001.jpg"


def test_album_for_given_wins() -> None:
    assert album_for(chosen="Gegeben", origin="Ursprung", albums=["A"], language="de") == "Gegeben"


def test_album_for_origin_before_members() -> None:
    assert album_for(chosen=None, origin="Ursprung", albums=["A", "B"], language="de") == "Ursprung"


def test_album_for_alphabetically_first_member() -> None:
    assert (
        album_for(chosen=None, origin=None, albums=["beta", "Zeta", "alpha"], language="de")
        == "alpha"
    )


def test_album_for_only_member() -> None:
    assert album_for(chosen=None, origin=None, albums=["Nur"], language="en") == "Nur"


@pytest.mark.parametrize(("language", "name"), [("de", "Ohne Album"), ("en", "No album")])
def test_album_for_without_album(language: str, name: str) -> None:
    assert album_for(chosen=None, origin=None, albums=[], language=language) == name


def test_default_names_and_numbers_follow_the_grid() -> None:
    items = [
        item(1, None, scanned=5),
        item(2, "1980-05-01", scanned=9),
        item(3, "1974-06-14", scanned=7),
        item(4, "1974-06-14", scanned=1),
    ]
    names = assign_names(items, DEFAULT_PATTERN)
    assert [(n.photo_id.int, n.folder, n.name) for n in names] == [
        (4, "Urlaub", "1974-06-14_001.jpg"),
        (3, "Urlaub", "1974-06-14_002.jpg"),
        (2, "Urlaub", "1980-05-01_003.jpg"),
        (1, "Urlaub", "undated_004.jpg"),
    ]


def test_numbers_restart_per_folder() -> None:
    items = [item(1, "1974-06-14", folder="A"), item(2, "1974-06-14", folder="B")]
    names = assign_names(items, DEFAULT_PATTERN)
    assert [(n.folder, n.name) for n in names] == [
        ("A", "1974-06-14_001.jpg"),
        ("B", "1974-06-14_001.jpg"),
    ]


def test_album_placeholder() -> None:
    names = assign_names([item(1, "1974-06-14", folder="Rom")], "{album} {number}.jpg")
    assert names[0].name == "Rom 001.jpg"


def test_pattern_without_number_stays_unique() -> None:
    items = [item(1, "1974-06-14", scanned=1), item(2, "1974-06-14", scanned=2)]
    names = assign_names(items, "{date}.jpg")
    assert [n.name for n in names] == ["1974-06-14.jpg", "1974-06-14-2.jpg"]


def test_unknown_placeholder_stays() -> None:
    assert assign_names([item(1, None)], "{x}_{number}.jpg")[0].name == "{x}_001.jpg"


def test_folders_that_sanitize_alike_share_numbers() -> None:
    items = [item(1, "1974-06-14", folder="a/b"), item(2, "1974-06-14", folder="a\\b")]
    names = assign_names(items, DEFAULT_PATTERN)
    assert [(n.folder, n.name) for n in names] == [
        ("a_b", "1974-06-14_001.jpg"),
        ("a_b", "1974-06-14_002.jpg"),
    ]


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("a/b", "a_b"),
        ("a\\b", "a_b"),
        ("a\x00b\x1fc\x7f", "a_b_c_"),
        ("..", "_"),
        ("../../etc/passwd", "____etc_passwd"),
        ("a..b", "a_b"),
        (".hidden", "hidden"),
        ("name. ", "name"),
        ("", "_"),
        ("   ", "_"),
    ],
)
def test_sanitize(raw: str, clean: str) -> None:
    assert sanitize(raw) == clean


def test_sanitize_normalises_to_nfc() -> None:
    decomposed = unicodedata.normalize("NFD", "Äpfel")
    assert sanitize(decomposed) == "Äpfel"
    assert unicodedata.is_normalized("NFC", sanitize(decomposed))


def test_sanitize_limits_bytes_without_splitting_characters() -> None:
    clean = sanitize("ä" * 200)
    assert len(clean.encode()) <= 150
    assert clean == "ä" * 75


def test_file_name_keeps_the_extension_when_the_album_is_long() -> None:
    name = file_name_for("{album}.jpg", date=None, number=1, album="x" * 300)
    assert len(name.encode()) == 150
    assert name.endswith("x.jpg")


def test_long_folder_and_file_names_are_limited() -> None:
    names = assign_names([item(1, None, folder="é" * 200)], "{album}.jpg")
    assert len(names[0].folder.encode()) <= 150
    assert len(names[0].name.encode()) <= 150
    assert names[0].name.endswith(".jpg")


def test_empty_pattern_result_is_never_empty() -> None:
    assert assign_names([item(1, None)], "")[0].name == "_"


def test_folders_that_differ_in_case_are_one_folder() -> None:
    items = [item(1, "1980-05-01", folder="rom"), item(2, "1974-06-14", folder="Rom")]
    names = assign_names(items, DEFAULT_PATTERN)
    assert [(n.folder, n.name) for n in names] == [
        ("Rom", "1974-06-14_001.jpg"),  # the first photo in grid order names the folder
        ("Rom", "1980-05-01_002.jpg"),
    ]


def test_reserved_folder_names_get_a_suffix() -> None:
    items = [item(1, None, folder="Errors.TXT"), item(2, None, folder="errors.txt"), item(3, None)]
    names = assign_names(items, DEFAULT_PATTERN, reserved={"errors.txt"})
    assert sorted({n.folder for n in names}) == ["Errors.TXT_", "Urlaub"]


def test_sanitize_strips_again_after_shortening() -> None:
    assert sanitize("a" * 149 + " b") == "a" * 149
    assert sanitize("a" * 149 + ".b") == "a" * 149
    name = file_name_for("{album}.jpg", date=None, number=1, album="a" * 145 + " bbb")
    assert name == "a" * 145 + ".jpg"


def test_sanitize_replaces_characters_windows_refuses() -> None:
    assert sanitize('a:b*c?d"e<f>g|h') == "a_b_c_d_e_f_g_h"


def test_unknown_language_falls_back_to_german() -> None:
    assert album_for(chosen=None, origin=None, albums=[], language="fr") == "Ohne Album"


def test_names_that_are_taken_stay_within_the_limit() -> None:
    names = assign_names([item(1, None, scanned=1), item(2, None, scanned=2)], "x" * 146 + ".jpg")
    assert [len(n.name.encode()) for n in names] == [150, 150]
    assert names[1].name.endswith("-2.jpg")


def test_a_pattern_may_hold_100_bytes() -> None:
    check_pattern("a" * 88 + "{number}.jpg")
    for pattern in ("a" * 89 + "{number}.jpg", "ä" * 45 + "{number}.jpg"):  # the second: 57 chars
        with pytest.raises(ValueError, match="pattern may hold at most 100 bytes"):
            check_pattern(pattern)
