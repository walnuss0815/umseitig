import datetime as dt
from typing import Any

import pytest

from umseitig.export.template import (
    DEFAULT_TEMPLATE,
    PLACEHOLDERS,
    render_album_description,
    render_description,
    render_template,
    unknown_placeholders,
)
from umseitig.models import Album, Photo


def photo(
    date: dt.datetime | None = None,
    precision: str | None = None,
    approximate: bool = False,
    **fields: Any,
) -> Photo:
    return Photo(
        date_value=date,
        date_precision=precision if date else None,
        date_approximate=approximate,
        **fields,
    )


def note(date: dt.datetime, precision: str, approximate: bool, language: str) -> str:
    return render_description(photo(date, precision, approximate), "{date_note}", language)


def test_placeholders() -> None:
    assert PLACEHOLDERS == ("own_description", "back_text", "names", "caption", "date_note")


def test_example_from_the_spec() -> None:
    result = render_description(
        photo(
            dt.datetime(1974, 6, 1, 12),
            "season",
            True,
            own_description="Oma und Opa am Eibsee",
            back_text="Garmisch, Sommer 74, mit Hildegard",
            back_names="Hildegard",
        ),
        DEFAULT_TEMPLATE,
        "en",
    )
    assert result == (
        "Oma und Opa am Eibsee\nGarmisch, Sommer 74, mit Hildegard\nDate: Summer 1974 (approximate)"
    )


def test_empty_parts_leave_no_blank_lines() -> None:
    assert render_description(photo(caption="Berge"), DEFAULT_TEMPLATE, "de") == "Berge"
    assert render_description(photo(), DEFAULT_TEMPLATE, "de") == ""
    blank = photo(own_description="  ", back_text="\n", caption="x")
    assert render_description(blank, DEFAULT_TEMPLATE, "de") == "x"


def test_fixed_text_around_an_empty_part_is_kept_but_empty_lines_are_not() -> None:
    template = "Bild\n\n{caption}\n   \n{own_description}"
    assert render_description(photo(caption="c"), template, "de") == "Bild\nc"


def test_multiline_back_text_keeps_its_own_blank_lines() -> None:
    result = render_description(photo(back_text="a\n\nb"), "{back_text}", "de")
    assert result == "a\n\nb"


def test_names_only_those_missing_from_the_back_text() -> None:
    fields: dict[str, Any] = {
        "back_text": "Mit hildegard und Opa",
        "back_names": "Hildegard\nOpa\nFranz\nIda",
    }
    assert render_description(photo(**fields), "{names}", "de") == "Franz, Ida"


def test_names_match_whole_words() -> None:
    fields: dict[str, Any] = {"back_text": "Johanna", "back_names": "Anna"}
    assert render_description(photo(**fields), "{names}", "de") == "Anna"


def test_names_without_back_text_and_blank_lines_in_names() -> None:
    assert render_description(photo(back_names="A\n\n B \n"), "{names}", "de") == "A, B"


def test_all_names_in_back_text_leaves_no_line() -> None:
    fields: dict[str, Any] = {"back_text": "Hans", "back_names": "Hans"}
    assert render_description(photo(**fields), "x\n{names}", "de") == "x"


@pytest.mark.parametrize(
    ("date", "precision", "approximate", "english", "german"),
    [
        (
            dt.datetime(1974, 6, 1, 12),
            "season",
            True,
            "Date: Summer 1974 (approximate)",
            "Datum: Sommer 1974 (ungefähr)",
        ),
        (
            dt.datetime(1974, 3, 1, 12),
            "season",
            True,
            "Date: Spring 1974 (approximate)",
            "Datum: Frühling 1974 (ungefähr)",
        ),
        (
            dt.datetime(1974, 9, 1, 12),
            "season",
            False,
            "Date: Autumn 1974 (season)",
            "Datum: Herbst 1974 (Jahreszeit)",
        ),
        (
            dt.datetime(1974, 12, 1, 12),
            "season",
            True,
            "Date: Winter 1974 (approximate)",
            "Datum: Winter 1974 (ungefähr)",
        ),
        (
            dt.datetime(1974, 1, 1, 12),
            "year",
            False,
            "Date: 1974 (year only)",
            "Datum: 1974 (nur Jahr)",
        ),
        (
            dt.datetime(1960, 1, 1, 12),
            "year",
            True,
            "Date: 1960 (approximate)",
            "Datum: 1960 (ungefähr)",
        ),
        (
            dt.datetime(1970, 1, 1, 12),
            "decade",
            True,
            "Date: 1970s (decade)",
            "Datum: 1970er (Jahrzehnt)",
        ),
        (
            dt.datetime(1974, 6, 1, 12),
            "month",
            False,
            "Date: June 1974 (month only)",
            "Datum: Juni 1974 (nur Monat)",
        ),
        (
            dt.datetime(1974, 12, 24, 12),
            "day",
            True,
            "Date: 24 December 1974 (approximate)",
            "Datum: 24. Dezember 1974 (ungefähr)",
        ),
        (
            dt.datetime(1874, 7, 4, 12),
            "year",
            False,
            "Date: 1874 (year only)",
            "Datum: 1874 (nur Jahr)",
        ),
        (
            dt.datetime(1974, 6, 14, 19),
            "part_of_day",
            False,
            "Date: 14 June 1974, evening (part of day)",
            "Datum: 14. Juni 1974, abends (Tageszeit)",
        ),
        (
            dt.datetime(1974, 6, 14, 9),
            "part_of_day",
            True,
            "Date: 14 June 1974, morning (approximate)",
            "Datum: 14. Juni 1974, morgens (ungefähr)",
        ),
        (
            dt.datetime(1974, 6, 14, 15),
            "part_of_day",
            False,
            "Date: 14 June 1974, afternoon (part of day)",
            "Datum: 14. Juni 1974, nachmittags (Tageszeit)",
        ),
        (
            dt.datetime(1974, 6, 14, 22),
            "part_of_day",
            False,
            "Date: 14 June 1974, night (part of day)",
            "Datum: 14. Juni 1974, nachts (Tageszeit)",
        ),
        (
            dt.datetime(1974, 6, 14, 10),
            "part_of_day",
            False,
            "Date: 14 June 1974, 10:00 (part of day)",
            "Datum: 14. Juni 1974, 10:00 (Tageszeit)",
        ),
    ],
)
def test_date_notes(
    date: dt.datetime, precision: str, approximate: bool, english: str, german: str
) -> None:
    assert note(date, precision, approximate, "en") == english
    assert note(date, precision, approximate, "de") == german


def test_approximate_minute_shows_the_day_only() -> None:
    date = dt.datetime(1974, 5, 3, 15, 30)
    assert note(date, "minute", True, "en") == "Date: 3 May 1974 (approximate)"
    assert note(date, "minute", True, "de") == "Datum: 3. Mai 1974 (ungefähr)"


def test_no_date_note_for_exact_dates_or_no_date() -> None:
    assert note(dt.datetime(1974, 6, 14, 12), "day", False, "en") == ""
    assert note(dt.datetime(1974, 6, 14, 15, 30), "minute", False, "de") == ""
    assert render_description(photo(), "{date_note}", "en") == ""


def test_unknown_placeholders() -> None:
    assert unknown_placeholders("{caption}\n{nope} {nope} {also}") == ["also", "nope"]
    assert unknown_placeholders("{}") == [""]
    assert unknown_placeholders("{caption} and { stray") == []


def test_unknown_names_and_lone_braces_render_literally() -> None:
    assert render_description(photo(caption="c"), "{nope} {caption} {}", "de") == "{nope} c {}"
    assert render_template("a { b", {"b": "x"}) == "a { b"
    assert render_template("a { {b} }", {"b": "x"}) == "a { x }"
    assert render_description(photo(caption="c"), "a { b\n{caption}", "de") == "a { b\nc"


def test_stray_braces_stay_as_they_are() -> None:
    assert render_description(photo(caption="c"), "{ {caption} }", "de") == "{ c }"


def album(**fields: Any) -> Album:
    return Album(name="Umschlag 3", **fields)


def test_album_description_has_every_part_in_order() -> None:
    full = album(
        description="Umschlag „Sommer 74“",
        period_text="Sommer 1974",
        place_name="Breslau",
        notes="Ecke geknickt",
    )
    assert render_album_description(full, "de") == (
        "Umschlag „Sommer 74“\nZeitraum: Sommer 1974 (ungefähr)\nOrt: Breslau\nEcke geknickt"
    )
    assert render_album_description(full, "en") == (
        "Umschlag „Sommer 74“\nPeriod: Summer 1974 (approximate)\nPlace: Breslau\nEcke geknickt"
    )


def test_album_description_empty_parts_leave_no_blank_lines() -> None:
    assert render_album_description(album(notes="  \n", place_name="Oma's"), "de") == "Ort: Oma's"
    assert render_album_description(album(), "de") == ""


def test_album_description_keeps_inner_line_breaks() -> None:
    text = render_album_description(album(description="Zeile 1\r\n\r\nZeile 3 "), "de")
    assert text == "Zeile 1\n\nZeile 3"


@pytest.mark.parametrize(
    ("typed", "de", "en"),
    [
        ("1987", "1987", "1987"),
        ("Juni 1990", "Juni 1990", "June 1990"),
        ("1985–87", "1985–1987 (ungefähr)", "1985–1987 (approximate)"),
        ("1960er", "1960er", "1960s"),
        ("14.6.1974", "14. Juni 1974", "14 June 1974"),
        ("irgendwann", "irgendwann", "irgendwann"),  # not read by the parser: as typed
    ],
)
def test_album_period_in_the_content_language(typed: str, de: str, en: str) -> None:
    assert render_album_description(album(period_text=typed), "de") == f"Zeitraum: {de}"
    assert render_album_description(album(period_text=typed), "en") == f"Period: {en}"
