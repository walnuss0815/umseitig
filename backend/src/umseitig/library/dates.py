import re
import unicodedata
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from functools import partial
from typing import Literal, NoReturn

Precision = Literal["minute", "day", "part_of_day", "month", "season", "year", "decade"]
DateError = Literal["invalid_date", "future", "unrecognised", "no_year", "part_of_day_needs_day"]


@dataclass(frozen=True)
class Period:
    start: date
    end: date


@dataclass(frozen=True)
class ParsedDate:
    value: datetime | None
    precision: Precision | None
    approximate: bool
    text: str
    error: DateError | None
    suggestion: datetime | None
    # the last day of a written range such as 1974–76, else None
    end: datetime | None = None


class _Reject(Exception):
    def __init__(self, error: DateError, suggestion: datetime | None = None) -> None:
        self.error = error
        self.suggestion = suggestion


_MONTHS = {
    word: number
    for number, words in enumerate(
        [
            "jan januar jänner jaenner january",
            "feb februar february",
            "mär mar mrz märz maerz march",
            "apr april",
            "mai may",
            "jun juni june",
            "jul juli july",
            "aug august",
            "sep sept september",
            "okt oct oktober october",
            "nov november",
            "dez dec dezember december",
        ],
        start=1,
    )
    for word in words.split()
}


def _easter(year: int) -> date:
    # Meeus/Jones/Butcher computus for the Gregorian calendar
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    g = (b - (b + 8) // 25 + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    el = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * el) // 451
    month, day = divmod(h + el - 7 * m + 114, 31)
    return date(year, month, day + 1)


def _pentecost(year: int) -> date:
    return _easter(year) + timedelta(days=49)


def _christmas(year: int) -> date:
    return date(year, 12, 24)


_SEASONS = {
    "frühjahr": 3,
    "frühling": 3,
    "fruehjahr": 3,
    "spring": 3,
    "sommer": 6,
    "summer": 6,
    "herbst": 9,
    "autumn": 9,
    "fall": 9,
    "winter": 12,
}
_HOLIDAYS = {
    "ostern": _easter,
    "easter": _easter,
    "pfingsten": _pentecost,
    "pentecost": _pentecost,
    "weihnachten": _christmas,
    "christmas": _christmas,
}
_SPECIAL: dict[str, tuple[Precision, Callable[[int], date]]] = {
    word: ("season", partial(date, month=month, day=1)) for word, month in _SEASONS.items()
} | {word: ("day", holiday) for word, holiday in _HOLIDAYS.items()}

PARTS_OF_DAY = {
    "morgens": 9,
    "morning": 9,
    "mittags": 12,
    "noon": 12,
    "nachmittags": 15,
    "afternoon": 15,
    "abends": 19,
    "evening": 19,
    "nachts": 22,
    "night": 22,
}

_YEAR = r"(\d{4}|['’]?\d{2})"
_MONTH = r"(0?[1-9]|1[0-2])"
_TIME = r"(?:(?:\s+|t)(\d{1,2}):(\d{2}))?"
_WORD = r"([^\W\d_]+)"

_APPROX = re.compile(r"(?:ca\.\s*|ca\s+|circa\s+|um\s+|around\s+|about\s+)")
_PART = re.compile(rf"(.+?),?\s+({'|'.join(PARTS_OF_DAY)})")
_NO_YEAR = re.compile(rf"(\d{{1,2}})\.{_MONTH}(\.?)")
_ISO = re.compile(rf"(\d{{4}})[-./](\d{{1,2}})[-./](\d{{1,2}}){_TIME}")
_NUMERIC = re.compile(rf"(\d{{1,2}})[./-](\d{{1,2}})[./-]{_YEAR}{_TIME}")
_ISO_MONTH = re.compile(rf"(\d{{4}})[-./]{_MONTH}")
_MONTH_YEAR = re.compile(rf"(\d{{1,2}})[./-]{_YEAR}")
_ORDINAL = r"(?:st|nd|rd|th)"
_NAMED = re.compile(rf"(?:(\d{{1,2}})(?:{_ORDINAL}|\.)?\s*)?{_WORD}\.?(?:\s+{_YEAR})?{_TIME}")
_MONTH_FIRST = re.compile(rf"{_WORD}\.?\s+(\d{{1,2}}){_ORDINAL}?,\s*{_YEAR}{_TIME}")
_SPECIAL_DATE = re.compile(rf"{_WORD}\.?(?:\s+{_YEAR}(?:/(\d{{4}}|\d{{2}}))?)?")
_YEAR_FIRST = re.compile(rf"(\d{{4}}|['’]\d{{2}})\s+{_WORD}\.?")
_RANGE = re.compile(r"(\d{4})\s*[–—-]\s*(\d{4}|\d{2})")
_DECADE = re.compile(r"['’]?(\d{2}|\d{4})(?:er(?:[\s-]+jahre)?|s)")
_YEAR_ONLY = re.compile(_YEAR)


def _range_years(m: re.Match[str]) -> tuple[int, int]:
    start, end = int(m[1]), int(m[2])
    if len(m[2]) == 2:
        end += start // 100 * 100 + (100 if end <= start % 100 else 0)
    return start, end


def _normalise(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).lower().split())


def _noon(day: date) -> datetime:
    return datetime.combine(day, time(12))


def _year(token: str, period: Period | None, width: int = 0) -> int:
    digits = token.lstrip("'’")
    if len(digits) == 4:
        return int(digits)
    yy = int(digits)
    if period:
        for year in (1900 + yy, 2000 + yy, 1800 + yy):
            if period.start.year <= year + width and year <= period.end.year:
                return year
    return 1900 + yy


def _no_year(build: Callable[[int], date], period: Period | None) -> NoReturn:
    build(2000)  # a leap year, so only a day and month that never exist raise ValueError
    fits = []
    if period:
        for year in range(period.start.year, period.end.year + 1):
            with suppress(ValueError):
                if period.start <= build(year) <= period.end:
                    fits.append(year)
    suggestion = _noon(build(fits[0])) if len(fits) == 1 else None
    raise _Reject("no_year", suggestion)


def _stamp(
    year: int, month: int, day: int, hour: str | None, minute: str | None
) -> tuple[datetime, Precision]:
    if hour is None or minute is None:
        return datetime(year, month, day, 12), "day"
    return datetime(year, month, day, int(hour), int(minute)), "minute"


def _interpret(
    s: str, period: Period | None, today: date
) -> tuple[datetime, Precision, bool, datetime | None]:
    approximate = False
    if m := _APPROX.match(s):
        approximate, s = True, s[m.end() :]
    if m := _PART.fullmatch(s):
        hour = PARTS_OF_DAY[m[2]]
        try:
            value, precision, inner, _ = _interpret(m[1], period, today)
        except _Reject as rejected:
            suggestion = rejected.suggestion and rejected.suggestion.replace(hour=hour)
            raise _Reject(rejected.error, suggestion) from None
        if precision in ("minute", "part_of_day"):  # a time already, or a second part of the day
            raise _Reject("unrecognised")
        if precision != "day":
            raise _Reject("part_of_day_needs_day")
        # noon is an exact time, the other parts are only a guess at the hour
        precision = "minute" if hour == 12 else "part_of_day"
        return value.replace(hour=hour, minute=0), precision, approximate or inner, None
    # `13.5` is a day and month only when it cannot be month and year, `13.5.` always is
    if (m := _NO_YEAR.fullmatch(s)) and (m[3] or int(m[1]) > 12):
        day, month = int(m[1]), int(m[2])
        _no_year(lambda y: date(y, month, day), period)
    s = s.rstrip(".")

    if m := _ISO.fullmatch(s):
        value, precision = _stamp(int(m[1]), int(m[2]), int(m[3]), m[4], m[5])
        return value, precision, approximate, None
    if m := _NUMERIC.fullmatch(s):
        year = _year(m[3], period)
        value, precision = _stamp(year, int(m[2]), int(m[1]), m[4], m[5])
        return value, precision, approximate, None
    if m := _ISO_MONTH.fullmatch(s):
        return datetime(int(m[1]), int(m[2]), 1, 12), "month", approximate, None
    if m := _MONTH_YEAR.fullmatch(s):
        return datetime(_year(m[2], period), int(m[1]), 1, 12), "month", approximate, None
    if (m := _MONTH_FIRST.fullmatch(s)) and m[1] in _MONTHS:
        value, precision = _stamp(_year(m[3], period), _MONTHS[m[1]], int(m[2]), m[4], m[5])
        return value, precision, approximate, None
    if (m := _NAMED.fullmatch(s)) and m[2] in _MONTHS:
        month, day = _MONTHS[m[2]], int(m[1] or 1)
        if m[3] is None:
            if m[1] is None:
                raise _Reject("no_year")
            _no_year(lambda y: date(y, month, day), period)
        year = _year(m[3], period)
        if m[1] is None and m[4] is None:
            return datetime(year, month, 1, 12), "month", approximate, None
        if m[1] is None:
            raise _Reject("unrecognised")
        value, precision = _stamp(year, month, day, m[4], m[5])
        return value, precision, approximate, None
    if (m := _SPECIAL_DATE.fullmatch(s)) and m[1] in _SPECIAL:
        precision, make = _SPECIAL[m[1]]
        if m[2] is None:
            raise _Reject("no_year")
        year = _year(m[2], period)
        # only winter spans two years, and the second must be the one right after the first
        if m[3] and (m[1] != "winter" or int(m[3]) != (year + 1) % 10 ** len(m[3])):
            raise _Reject("unrecognised")
        return _noon(make(year)), precision, True, None
    # `1974 Sommer` reads like `Sommer 1974`; a two-digit year needs its apostrophe, else `12 Juni`
    # would be a day
    if (m := _YEAR_FIRST.fullmatch(s)) and (m[2] in _MONTHS or m[2] in _SPECIAL):
        value, precision, inner, last = _interpret(f"{m[2]} {m[1]}", period, today)
        return value, precision, approximate or inner, last
    if m := _RANGE.fullmatch(s):
        start, end = _range_years(m)
        if end <= start:
            raise _Reject("unrecognised")
        if end > today.year:
            raise _Reject("future")
        return datetime(start, 1, 1, 12), "year", True, datetime(end, 12, 31, 12)
    if m := _DECADE.fullmatch(s):
        year = _year(m[1], period, width=9)
        if year % 10:
            raise _Reject("unrecognised")
        return datetime(year, 1, 1, 12), "decade", True, None
    if _YEAR_ONLY.fullmatch(s):
        return datetime(_year(s, period), 1, 1, 12), "year", approximate, None
    raise _Reject("unrecognised")


def parse_date(text: str, *, today: date, period: Period | None = None) -> ParsedDate:
    s = _normalise(text)
    if not s:
        return ParsedDate(None, None, False, text, None, None)
    try:
        value, precision, approximate, end = _interpret(s, period, today)
    except _Reject as rejected:
        suggestion = rejected.suggestion
        if suggestion and suggestion.date() > today:
            suggestion = None
        return ParsedDate(None, None, False, text, rejected.error, suggestion)
    except ValueError:
        return ParsedDate(None, None, False, text, "invalid_date", None)
    if value.date() > today:
        return ParsedDate(None, None, False, text, "future", None)
    return ParsedDate(value, precision, approximate, text, None, None, end)


def _last_day_within(start: date, months: int) -> date:
    month = start.month - 1 + months
    return date(start.year + month // 12, month % 12 + 1, 1) - timedelta(days=1)


def period_of(parsed: ParsedDate) -> Period:
    """The days a successfully parsed date covers: its unit, or the whole written range."""
    if parsed.value is None or parsed.precision is None:
        raise ValueError("only a parsed date has a period")
    start = parsed.value.date()
    if parsed.end is not None:
        return Period(start, parsed.end.date())
    match parsed.precision:
        case "month":
            return Period(start, _last_day_within(start, 1))
        case "season":
            return Period(start, _last_day_within(start, 3))
        case "year":
            return Period(start, date(start.year, 12, 31))
        case "decade":
            return Period(start, date(start.year + 9, 12, 31))
        case _:
            return Period(start, start)
