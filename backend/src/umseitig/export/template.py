import re
from collections.abc import Mapping

from umseitig.models import Photo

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
    month = MONTHS[language].split()[date.month - 1]
    shown = {
        "decade": f"{date.year // 10 * 10}{words['decade_suffix']}",
        "season": f"{SEASONS[language][date.month % 12 // 3]} {date.year}",
        "month": f"{month} {date.year}",
        "year": str(date.year),
    }.get(precision, f"{date.day}{words['day_dot']} {month} {date.year}")
    if precision == "part_of_day":
        shown += f", {PARTS[language].get(date.hour, f'{date.hour:02d}:00')}"
    # a decade is approximate by nature, so it is named as what it is
    label = words["approximate" if photo.date_approximate and precision != "decade" else precision]
    return f"{words['date']}: {shown} ({label})"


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
