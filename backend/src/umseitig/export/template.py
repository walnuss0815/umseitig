import datetime as dt
import re
from collections.abc import Mapping

from umseitig.library.dates import parse_date
from umseitig.models import Album, Photo

PLACEHOLDERS = ("own_description", "back_text", "names", "caption", "date_note")
DEFAULT_TEMPLATE = "\n".join(f"{{{name}}}" for name in PLACEHOLDERS)

PLACEHOLDER = re.compile(r"\{([^{}]*)\}")

MONTHS = {
    "en": "January February March April May June July August September October November December",
    "de": "Januar Februar März April Mai Juni Juli August September Oktober November Dezember",
}
SEASONS = {  # indexed by month // 3 % 4: winter starts in December
    "en": ("Winter", "Spring", "Summer", "Autumn"),
    "de": ("Winter", "Frühling", "Sommer", "Herbst"),
}
WORDS = {
    "en": {
        "date": "Date",
        "period": "Period",
        "place": "Place",
        "approximate": "approximate",
        "year": "year only",
        "month": "month only",
        "season": "season",
        "decade": "decade",
        "decade_suffix": "s",
        "day_dot": "",
        "part_of_day": "part of day",
    },
    "de": {
        "date": "Datum",
        "period": "Zeitraum",
        "place": "Ort",
        "approximate": "ungefähr",
        "year": "nur Jahr",
        "month": "nur Monat",
        "season": "Jahreszeit",
        "decade": "Jahrzehnt",
        "decade_suffix": "er",
        "day_dot": ".",
        "part_of_day": "Tageszeit",
    },
}
PARTS = {  # by the hour a part of the day is stored with
    "en": {9: "morning", 15: "afternoon", 19: "evening", 22: "night"},
    "de": {9: "morgens", 15: "nachmittags", 19: "abends", 22: "nachts"},
}


def unknown_placeholders(template: str) -> list[str]:
    return sorted(set(PLACEHOLDER.findall(template)) - set(PLACEHOLDERS))


def render_template(text: str, values: Mapping[str, str]) -> str:
    """Replaces the known placeholders; lone braces and unknown names stay as they are."""
    return PLACEHOLDER.sub(lambda m: values.get(m[1], m[0]), text)


def _names(photo: Photo) -> str:
    text = photo.back_text or ""
    names = (line.strip() for line in (photo.back_names or "").splitlines())
    missing = (
        name
        for name in names
        if name and not re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text, re.IGNORECASE)
    )
    return ", ".join(missing)


def _date_note(photo: Photo, language: str) -> str:
    date, precision = photo.date_value, photo.date_precision
    if date is None or precision is None:
        return ""
    if precision in ("minute", "day") and not photo.date_approximate:
        return ""
    words = WORDS[language]
    shown = _shown(date, precision, language)
    # a decade is approximate by nature, so it is named as what it is
    label = words["approximate" if photo.date_approximate and precision != "decade" else precision]
    return f"{words['date']}: {shown} ({label})"


def _shown(date: dt.datetime, precision: str, language: str) -> str:
    words = WORDS[language]
    month = MONTHS[language].split()[date.month - 1]
    shown = {
        "decade": f"{date.year // 10 * 10}{words['decade_suffix']}",
        "season": f"{SEASONS[language][date.month % 12 // 3]} {date.year}",
        "month": f"{month} {date.year}",
        "year": str(date.year),
    }.get(precision, f"{date.day}{words['day_dot']} {month} {date.year}")
    if precision == "part_of_day":
        shown += f", {PARTS[language].get(date.hour, f'{date.hour:02d}:00')}"
    return shown


def _period(text: str, language: str) -> str:
    parsed = parse_date(text, today=dt.date.max)  # saved earlier, so never "in the future"
    if parsed.value is None or parsed.precision is None:
        return text
    shown = _shown(parsed.value, parsed.precision, language)
    if parsed.end is not None:
        shown += f"–{_shown(parsed.end, parsed.precision, language)}"
    if parsed.approximate and parsed.precision != "decade":
        shown += f" ({WORDS[language]['approximate']})"
    return shown


def render_album_description(album: Album, language: str) -> str:
    """The text an Immich album gets: description, period, place and notes, one part per line."""
    words = WORDS[language]
    clean = [
        (value or "").replace("\r\n", "\n").strip()
        for value in (album.description, album.period_text, album.place_name, album.notes)
    ]
    description, period, place, notes = clean
    parts = [
        description,
        f"{words['period']}: {_period(period, language)}" if period else "",
        f"{words['place']}: {place}" if place else "",
        notes,
    ]
    return "\n".join(part for part in parts if part)


def render_description(photo: Photo, template: str, language: str) -> str:
    values = {
        "own_description": photo.own_description,
        "back_text": photo.back_text,
        "names": _names(photo),
        "caption": photo.caption,
        "date_note": _date_note(photo, language),
    }
    clean = {k: (v or "").replace("\r\n", "\n").strip() for k, v in values.items()}
    lines = (render_template(line, clean).strip() for line in template.splitlines())
    return "\n".join(line for line in lines if line)
