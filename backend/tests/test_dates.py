import uuid
from collections.abc import Callable
from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from umseitig.library.dates import Period, parse_date, period_of
from umseitig.library.routes import album_period
from umseitig.models import Album

TODAY = date(2026, 12, 19)

# (input, stored date, precision, approximate): one case per example of the date rules
TABLE = [
    ("14.6.1974", "1974-06-14T12:00", "day", False),
    ("14.06.74", "1974-06-14T12:00", "day", False),
    ("14. Juni 1974", "1974-06-14T12:00", "day", False),
    ("1974-06-14", "1974-06-14T12:00", "day", False),
    ("14 June 1974", "1974-06-14T12:00", "day", False),
    ("14.6.74 15:30", "1974-06-14T15:30", "minute", False),
    ("06/07/74", "1974-07-06T12:00", "day", False),
    ("06/1974", "1974-06-01T12:00", "month", False),
    ("6.74", "1974-06-01T12:00", "month", False),
    ("Juni 74", "1974-06-01T12:00", "month", False),
    ("June 1974", "1974-06-01T12:00", "month", False),
    ("1974", "1974-01-01T12:00", "year", False),
    ("'74", "1974-01-01T12:00", "year", False),
    ("74", "1974-01-01T12:00", "year", False),
    ("Frühjahr 1974", "1974-03-01T12:00", "season", True),
    ("spring 1974", "1974-03-01T12:00", "season", True),
    ("Sommer 74", "1974-06-01T12:00", "season", True),
    ("summer 1974", "1974-06-01T12:00", "season", True),
    ("Herbst 1974", "1974-09-01T12:00", "season", True),
    ("autumn 1974", "1974-09-01T12:00", "season", True),
    ("Winter 1974", "1974-12-01T12:00", "season", True),
    ("Winter 1974/75", "1974-12-01T12:00", "season", True),
    ("Weihnachten 74", "1974-12-24T12:00", "day", True),
    ("Christmas 1974", "1974-12-24T12:00", "day", True),
    ("Ostern 1974", "1974-04-14T12:00", "day", True),
    ("Easter 1974", "1974-04-14T12:00", "day", True),
    ("Pfingsten 1974", "1974-06-02T12:00", "day", True),
    ("ca. 1960", "1960-01-01T12:00", "year", True),
    ("um 1960", "1960-01-01T12:00", "year", True),
    ("around 1960", "1960-01-01T12:00", "year", True),
    ("1974–76", "1974-01-01T12:00", "year", True),
    ("1974-1976", "1974-01-01T12:00", "year", True),
    ("1960er", "1960-01-01T12:00", "decade", True),
    ("60er Jahre", "1960-01-01T12:00", "decade", True),
    ("1960s", "1960-01-01T12:00", "decade", True),
    # English month names and tolerated spellings
    ("14 Jun 1974", "1974-06-14T12:00", "day", False),
    ("14. Mär 1974", "1974-03-14T12:00", "day", False),
    ("Mrz 1974", "1974-03-01T12:00", "month", False),
    ("March 1974", "1974-03-01T12:00", "month", False),
    ("Jänner 1974", "1974-01-01T12:00", "month", False),
    ("DEC 1974", "1974-12-01T12:00", "month", False),
    ("14.6.74.", "1974-06-14T12:00", "day", False),
    ("  14.6.1974  ", "1974-06-14T12:00", "day", False),
    ("circa 1960", "1960-01-01T12:00", "year", True),
    ("Pentecost 1974", "1974-06-02T12:00", "day", True),
    ("1974-06", "1974-06-01T12:00", "month", False),
    ("1974-06-14 15:30", "1974-06-14T15:30", "minute", False),
    ("14.6.1974 mittags", "1974-06-14T12:00", "minute", False),
    ("14.6.1974 noon", "1974-06-14T12:00", "minute", False),
    ("14.6.1974 morgens", "1974-06-14T09:00", "part_of_day", False),
    ("14.6.1974 morning", "1974-06-14T09:00", "part_of_day", False),
    ("14.6.1974 nachmittags", "1974-06-14T15:00", "part_of_day", False),
    ("14.6.1974 afternoon", "1974-06-14T15:00", "part_of_day", False),
    ("14.6.1974 abends", "1974-06-14T19:00", "part_of_day", False),
    ("14.6.1974 evening", "1974-06-14T19:00", "part_of_day", False),
    ("14.6.1974 nachts", "1974-06-14T22:00", "part_of_day", False),
    ("14.6.1974 night", "1974-06-14T22:00", "part_of_day", False),
]


@pytest.mark.parametrize(("text", "value", "precision", "approximate"), TABLE)
def test_table(text: str, value: str, precision: str, approximate: bool) -> None:
    parsed = parse_date(text, today=TODAY)
    assert parsed.error is None
    assert parsed.value == datetime.fromisoformat(value)
    assert parsed.precision == precision
    assert parsed.approximate is approximate
    assert parsed.text == text


@pytest.mark.parametrize(
    ("text", "end"),
    [
        ("1974–76", datetime(1976, 12, 31, 12)),
        ("1974–76.", datetime(1976, 12, 31, 12)),
        ("ca. 1974-1976", datetime(1976, 12, 31, 12)),
        ("1999-01", None),
        ("1974", None),
        ("blah", None),
    ],
)
def test_only_a_range_has_an_end(text: str, end: datetime | None) -> None:
    assert parse_date(text, today=TODAY).end == end


@pytest.mark.parametrize(
    ("year", "easter"), [(1974, (4, 14)), (2000, (4, 23)), (1961, (4, 2)), (2024, (3, 31))]
)
def test_easter(year: int, easter: tuple[int, int]) -> None:
    parsed = parse_date(f"Ostern {year}", today=TODAY)
    assert parsed.value == datetime(year, *easter, 12)


def test_pfingsten_is_easter_plus_49_days() -> None:
    assert parse_date("Pfingsten 1974", today=TODAY).value == datetime(1974, 6, 2, 12)


def test_day_before_month_with_slashes() -> None:
    assert parse_date("06/07/74", today=TODAY).value == datetime(1974, 7, 6, 12)


def test_two_digit_year_defaults_to_1900s() -> None:
    assert parse_date("14.6.05", today=TODAY).value == datetime(1905, 6, 14, 12)
    period = Period(date(1974, 1, 1), date(1974, 12, 31))
    assert parse_date("14.6.05", today=TODAY, period=period).value == datetime(1905, 6, 14, 12)


def test_two_digit_year_follows_2000s_period() -> None:
    period = Period(date(2005, 1, 1), date(2006, 12, 31))
    assert parse_date("14.6.05", today=TODAY, period=period).value == datetime(2005, 6, 14, 12)
    assert parse_date("14.6.74", today=TODAY, period=period).value == datetime(1974, 6, 14, 12)


def test_two_digit_year_follows_1800s_period() -> None:
    period = Period(date(1890, 1, 1), date(1899, 12, 31))
    assert parse_date("14.6.95", today=TODAY, period=period).value == datetime(1895, 6, 14, 12)


def test_two_digit_year_in_period_in_1900s_stays() -> None:
    period = Period(date(1974, 1, 1), date(1975, 12, 31))
    assert parse_date("14.6.74", today=TODAY, period=period).value == datetime(1974, 6, 14, 12)


def test_decade_follows_2000s_period() -> None:
    period = Period(date(2012, 1, 1), date(2013, 12, 31))
    assert parse_date("10er Jahre", today=TODAY, period=period).value == datetime(2010, 1, 1, 12)


def test_missing_year_without_period() -> None:
    parsed = parse_date("13.5.", today=TODAY)
    assert (parsed.value, parsed.precision, parsed.error, parsed.suggestion) == (
        None,
        None,
        "no_year",
        None,
    )
    assert parsed.text == "13.5."


def test_missing_year_suggests_single_year_period() -> None:
    period = Period(date(1974, 1, 1), date(1974, 12, 31))
    parsed = parse_date("13.5.", today=TODAY, period=period)
    assert parsed.value is None
    assert parsed.error == "no_year"
    assert parsed.suggestion == datetime(1974, 5, 13, 12)


def test_missing_year_without_suggestion_for_two_year_period() -> None:
    period = Period(date(1974, 1, 1), date(1975, 12, 31))
    parsed = parse_date("13.5.", today=TODAY, period=period)
    assert parsed.error == "no_year"
    assert parsed.suggestion is None


def test_missing_year_impossible_day_gets_no_suggestion() -> None:
    period = Period(date(1975, 1, 1), date(1975, 12, 31))
    assert parse_date("29.2.", today=TODAY, period=period).suggestion is None


def test_future_date() -> None:
    for text in ("1.1.2027", "2027", "Sommer 2030"):
        parsed = parse_date(text, today=TODAY)
        assert (parsed.value, parsed.error) == (None, "future")


def test_today_is_not_future() -> None:
    assert parse_date("19.12.2026", today=TODAY).error is None


@pytest.mark.parametrize("text", ["31.2.74", "32.1.1974", "14.13.1974", "13.74", "14.6.74 25:00"])
def test_invalid(text: str) -> None:
    parsed = parse_date(text, today=TODAY)
    assert (parsed.value, parsed.precision, parsed.error) == (None, None, "invalid_date")


@pytest.mark.parametrize("text", ["", "   "])
def test_empty(text: str) -> None:
    parsed = parse_date(text, today=TODAY)
    assert (parsed.value, parsed.precision, parsed.error, parsed.suggestion) == (
        None,
        None,
        None,
        None,
    )
    assert parsed.text == text


@pytest.mark.parametrize(
    "text", ["Oma und Opa", "5", "1965er", "1976-1974", "Sommer im Garten", "14.6.74 Juni"]
)
def test_unrecognised(text: str) -> None:
    parsed = parse_date(text, today=TODAY)
    assert (parsed.value, parsed.error) == (None, "unrecognised")


@pytest.mark.parametrize("text", ["Sommer", "Ostern", "Weihnachten", "Mai", "Juni"])
def test_no_suggestion_without_day_and_month(text: str) -> None:
    period = Period(date(1974, 1, 1), date(1974, 12, 31))
    parsed = parse_date(text, today=TODAY, period=period)
    assert (parsed.value, parsed.error, parsed.suggestion) == (None, "no_year", None)


def test_no_suggestion_when_date_lies_outside_period() -> None:
    period = Period(date(1974, 6, 1), date(1974, 8, 31))
    parsed = parse_date("13.5.", today=TODAY, period=period)
    assert (parsed.error, parsed.suggestion) == ("no_year", None)


def test_suggestion_picks_the_one_year_that_fits_a_two_year_period() -> None:
    period = Period(date(1974, 11, 1), date(1975, 3, 31))
    parsed = parse_date("24.12.", today=TODAY, period=period)
    assert parsed.suggestion == datetime(1974, 12, 24, 12)
    assert parse_date("24. Dezember", today=TODAY, period=period).suggestion == parsed.suggestion


def test_suggestion_for_named_month_with_day() -> None:
    period = Period(date(1974, 1, 1), date(1974, 12, 31))
    assert parse_date("13. Mai", today=TODAY, period=period).suggestion == datetime(1974, 5, 13, 12)


@pytest.mark.parametrize("text", ["13.5", "13.05", "31.12"])
def test_day_month_without_trailing_dot_when_first_number_is_no_month(text: str) -> None:
    period = Period(date(1974, 1, 1), date(1974, 12, 31))
    parsed = parse_date(text, today=TODAY, period=period)
    assert (parsed.value, parsed.error) == (None, "no_year")
    assert parsed.suggestion is not None
    assert parse_date(text, today=TODAY).suggestion is None


def test_month_year_wins_when_first_number_is_a_month() -> None:
    assert parse_date("12.05", today=TODAY).value == datetime(1905, 12, 1, 12)


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("Winter 74/75", datetime(1974, 12, 1, 12)),
        ("Winter 1974/1975", datetime(1974, 12, 1, 12)),
        ("Winter 99/00", datetime(1999, 12, 1, 12)),
    ],
)
def test_winter_second_year(text: str, value: datetime) -> None:
    assert parse_date(text, today=TODAY).value == value


@pytest.mark.parametrize(
    "text", ["Winter 1974/76", "Winter 74/74", "Winter 1974/76x", "Sommer 1974/75", "Ostern 74/75"]
)
def test_second_year_must_follow_winter(text: str) -> None:
    assert parse_date(text, today=TODAY).error == "unrecognised"


def test_range_ending_in_the_future() -> None:
    assert parse_date("2020-2030", today=TODAY).error == "future"
    assert parse_date("2020–30", today=TODAY).error == "future"
    assert parse_date("2020-2026", today=TODAY).value == datetime(2020, 1, 1, 12)


def test_decomposed_umlaut() -> None:
    parsed = parse_date("Fru\u0308hjahr 1974", today=TODAY)
    assert parsed.value == datetime(1974, 3, 1, 12)
    assert parsed.text == "Fru\u0308hjahr 1974"


@pytest.mark.parametrize(
    ("text", "value", "precision"),
    [
        ("June 14, 1974", datetime(1974, 6, 14, 12), "day"),
        ("June 14th, 1974", datetime(1974, 6, 14, 12), "day"),
        ("Jun 1st, 74", datetime(1974, 6, 1, 12), "day"),
        ("June 14, 1974 15:30", datetime(1974, 6, 14, 15, 30), "minute"),
        ("14th June 1974", datetime(1974, 6, 14, 12), "day"),
        ("1st May 1974", datetime(1974, 5, 1, 12), "day"),
        ("22nd Mar 74", datetime(1974, 3, 22, 12), "day"),
        ("June 14", datetime(1914, 6, 1, 12), "month"),
    ],
)
def test_english_dates(text: str, value: datetime, precision: str) -> None:
    parsed = parse_date(text, today=TODAY)
    assert (parsed.value, parsed.precision, parsed.error) == (value, precision, None)


YEAR_FIRST = [
    ("2026 Frühjahr", "Frühjahr 2026"),
    ("1974 Sommer", "Sommer 1974"),
    ("1974 Herbst", "Herbst 1974"),
    ("1974 Winter", "Winter 1974"),
    ("1974 Juni", "Juni 1974"),
    ("1974 Jun.", "Jun 1974"),
    ("1974 Mai", "Mai 1974"),
    ("1974 Weihnachten", "Weihnachten 1974"),
    ("1974 Ostern", "Ostern 1974"),
    ("1974 Pfingsten", "Pfingsten 1974"),
    ("1974 summer", "summer 1974"),
    ("1974 spring", "spring 1974"),
    ("1974 June", "June 1974"),
    ("1974 Christmas", "Christmas 1974"),
    ("1974 Easter", "Easter 1974"),
    ("'74 Sommer", "Sommer '74"),
    ("ca. 1974 Juni", "ca. Juni 1974"),
    ("  1974   SOMMER ", "Sommer 1974"),
]


@pytest.mark.parametrize(("text", "counterpart"), YEAR_FIRST)
def test_year_first_reads_like_year_last(text: str, counterpart: str) -> None:
    parsed = parse_date(text, today=TODAY)
    expected = parse_date(counterpart, today=TODAY)
    assert expected.error is None
    assert (parsed.value, parsed.precision, parsed.approximate, parsed.error) == (
        expected.value,
        expected.precision,
        expected.approximate,
        None,
    )
    assert parsed.text == text


def test_year_first_values() -> None:
    assert parse_date("2026 Frühjahr", today=TODAY).value == datetime(2026, 3, 1, 12)
    assert parse_date("1974 Weihnachten", today=TODAY).value == datetime(1974, 12, 24, 12)
    june = parse_date("1974 Juni", today=TODAY)
    assert (june.value, june.precision, june.approximate) == (
        datetime(1974, 6, 1, 12),
        "month",
        False,
    )


def test_year_first_future_and_unknown_words() -> None:
    assert parse_date("2027 Sommer", today=TODAY).error == "future"
    for text in ("1974 Garten", "1974 Sommer im Garten", "1974 Montag", "12 Juni 1974 Sommer"):
        assert parse_date(text, today=TODAY).error == "unrecognised"


def test_year_first_follows_the_album_period() -> None:
    period = Period(date(1874, 1, 1), date(1874, 12, 31))
    assert parse_date("'74 Juni", today=TODAY, period=period).value == datetime(1874, 6, 1, 12)


@pytest.fixture
def album(db: Session) -> Album:
    album = Album(name="A")
    db.add(album)
    db.commit()
    return album


def test_endpoint(login_as: Callable[[str], TestClient]) -> None:
    client = login_as("viewer")
    response = client.post("/api/v1/dates/parse", json={"text": "Sommer 74"})
    assert response.status_code == 200
    assert response.json() == {
        "value": "1974-06-01T12:00:00",
        "precision": "season",
        "approximate": True,
        "text": "Sommer 74",
        "error": None,
        "suggestion": None,
        "end": None,
    }


def test_endpoint_error(login_as: Callable[[str], TestClient]) -> None:
    client = login_as("viewer")
    body = client.post("/api/v1/dates/parse", json={"text": "31.2.74"}).json()
    assert (body["value"], body["error"]) == (None, "invalid_date")


@pytest.mark.parametrize(
    "text", ["Juni 1974 abends", "1974 morning", "Sommer 74 abends", "1960er nachts"]
)
def test_part_of_day_needs_a_full_day(text: str) -> None:
    parsed = parse_date(text, today=TODAY)
    assert (parsed.value, parsed.error) == (None, "part_of_day_needs_day")


@pytest.mark.parametrize(
    ("text", "value", "precision", "approximate"),
    [
        ("14.6.1974, Abends", datetime(1974, 6, 14, 19), "part_of_day", False),
        ("14. Juni 1974 ABENDS", datetime(1974, 6, 14, 19), "part_of_day", False),
        ("ca. 14.6.1974 abends", datetime(1974, 6, 14, 19), "part_of_day", True),
        ("um 14.6.1974 mittags", datetime(1974, 6, 14, 12), "minute", True),
        ("Weihnachten 1974 abends", datetime(1974, 12, 24, 19), "part_of_day", True),
        ("June 14, 1974 evening", datetime(1974, 6, 14, 19), "part_of_day", False),
    ],
)
def test_part_of_day_spellings(
    text: str, value: datetime, precision: str, approximate: bool
) -> None:
    parsed = parse_date(text, today=TODAY)
    assert (parsed.value, parsed.precision, parsed.approximate, parsed.error) == (
        value,
        precision,
        approximate,
        None,
    )


def test_noon_equals_twelve_o_clock() -> None:
    a, b = parse_date("14.6.1974 noon", today=TODAY), parse_date("14.6.1974 12:00", today=TODAY)
    assert (a.value, a.precision, a.approximate) == (b.value, b.precision, b.approximate)


@pytest.mark.parametrize("text", ["14.6.74 15:30 abends", "abends", "14.6.1974 abends morgens"])
def test_part_of_day_after_a_time_or_alone_is_unrecognised(text: str) -> None:
    assert parse_date(text, today=TODAY).error == "unrecognised"


def test_part_of_day_without_year_suggests_its_hour() -> None:
    period = Period(date(1974, 1, 1), date(1974, 12, 31))
    parsed = parse_date("14.6. abends", today=TODAY, period=period)
    assert (parsed.error, parsed.suggestion) == ("no_year", datetime(1974, 6, 14, 19))


def test_a_part_of_day_covers_its_day() -> None:
    parsed = parse_date("14.6.1974 nachts", today=TODAY)
    assert period_of(parsed) == Period(date(1974, 6, 14), date(1974, 6, 14))


def test_endpoint_part_of_day(login_as: Callable[[str], TestClient]) -> None:
    client = login_as("viewer")
    body = client.post("/api/v1/dates/parse", json={"text": "14.6.1974 abends"}).json()
    assert (body["value"], body["precision"], body["approximate"]) == (
        "1974-06-14T19:00:00",
        "part_of_day",
        False,
    )


def test_album_period() -> None:
    album = Album(name="A", period_start=date(1974, 1, 1), period_end=date(1974, 12, 31))
    assert album_period(album) == Period(date(1974, 1, 1), date(1974, 12, 31))
    assert album_period(Album(name="B")) is None


def test_endpoint_uses_album_period(
    login_as: Callable[[str], TestClient], db: Session, album: Album
) -> None:
    album.period_start, album.period_end = date(1974, 11, 1), date(1975, 3, 31)
    db.commit()
    client = login_as("viewer")
    body = client.post(
        "/api/v1/dates/parse", json={"text": "24.12.", "album_id": str(album.id)}
    ).json()
    assert (body["error"], body["suggestion"]) == ("no_year", "1974-12-24T12:00:00")


def test_endpoint_album_without_period(login_as: Callable[[str], TestClient], album: Album) -> None:
    client = login_as("viewer")
    response = client.post("/api/v1/dates/parse", json={"text": "13.5.", "album_id": str(album.id)})
    assert response.status_code == 200
    assert response.json()["error"] == "no_year"


def test_endpoint_unknown_album(login_as: Callable[[str], TestClient]) -> None:
    client = login_as("viewer")
    response = client.post(
        "/api/v1/dates/parse", json={"text": "1974", "album_id": str(uuid.uuid4())}
    )
    assert response.status_code == 404


def test_endpoint_text_too_long(login_as: Callable[[str], TestClient]) -> None:
    client = login_as("viewer")
    assert client.post("/api/v1/dates/parse", json={"text": "1" * 201}).status_code == 422


def test_endpoint_requires_login(client: TestClient) -> None:
    response = client.post(
        "/api/v1/dates/parse", json={"text": "1974"}, headers={"X-Umseitig": "1"}
    )
    assert response.status_code == 401


@pytest.mark.parametrize("text", ["45.3", "32.5", "0.5.", "31.2.", "32. Mai", "31 Feb"])
def test_impossible_day_and_month_without_year(text: str) -> None:
    period = Period(date(1974, 1, 1), date(1974, 12, 31))
    parsed = parse_date(text, today=TODAY, period=period)
    assert (parsed.value, parsed.error, parsed.suggestion) == (None, "invalid_date", None)


def test_leap_day_without_year_is_not_invalid() -> None:
    assert parse_date("29.2.", today=TODAY).error == "no_year"
