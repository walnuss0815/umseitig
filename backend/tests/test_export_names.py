import datetime as dt

import pytest

from umseitig.export.names import (
    DEFAULT_PATTERN,
    album_for,
    check_pattern,
    file_name_for,
    renumbered,
    sanitize,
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
