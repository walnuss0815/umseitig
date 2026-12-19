import re
import unicodedata
from collections.abc import Collection
from datetime import datetime

DEFAULT_PATTERN = "{date}_{number}.jpg"
PATTERN_PLACEHOLDERS = ("date", "number", "album")
NO_ALBUM = {"de": "Ohne Album", "en": "No album"}
UNDATED = "undated"
MAX_NAME_BYTES = 150
NUMBER_WIDTH = 3

_UNSAFE = re.compile(r"[/\\\x00-\x1f\x7f]")
_PLACEHOLDER = re.compile(r"\{([^{}]*)\}")


def _clip(text: str, limit: int) -> str:
    return text.encode()[:limit].decode(errors="ignore")


def _clean(name: str) -> str:
    return unicodedata.normalize("NFC", _UNSAFE.sub("_", name)).replace("..", "_").strip(" .")


def sanitize(name: str) -> str:
    """A single path part: no separators or control characters, no `..`, not hidden, NFC."""
    return _clip(_clean(name), MAX_NAME_BYTES).strip(" .") or "_"


def album_for(
    *, chosen: str | None, origin: str | None, albums: Collection[str], language: str
) -> str:
    """The album a photo is filed under: the one asked for, its origin, its first, or none."""
    first = min(albums, key=lambda name: (name.casefold(), name), default=None)
    return chosen or origin or first or NO_ALBUM[language]


def check_pattern(pattern: str) -> None:
    names = _PLACEHOLDER.findall(pattern)
    if not set(names) <= set(PATTERN_PLACEHOLDERS) or names.count("number") != 1:
        raise ValueError("pattern needs one {number} and may only use {date}, {number}, {album}")
    if not pattern.lower().endswith(".jpg") or "/" in pattern or "\\" in pattern:
        raise ValueError("pattern must be a file name ending in .jpg")


def _date_part(date: datetime | None) -> str:
    return UNDATED if date is None else f"{date.year:04d}-{date.month:02d}-{date.day:02d}"


def file_name_for(pattern: str, *, date: datetime | None, number: int, album: str) -> str:
    """The file name for a photo: `album` is the folder name, `number` counts within the folder."""

    def render(album: str) -> str:
        values = {"date": _date_part(date), "number": f"{number:0{NUMBER_WIDTH}d}", "album": album}
        return _clean(_PLACEHOLDER.sub(lambda m: values.get(m[1], m[0]), pattern))

    name = render(album)
    if (over := len(name.encode()) - MAX_NAME_BYTES) > 0:
        # the album gives way: the number and the extension must survive
        name = render(_clip(album, max(len(album.encode()) - over, 0)))
    return name


def renumbered(pattern: str, name: str, album: str, extra: int) -> str | None:
    """`name` with its number raised by `extra`, or None when `name` does not fit the pattern."""
    parts = {
        "date": rf"(?:\d{{4}}-\d{{2}}-\d{{2}}|{UNDATED})",
        "number": rf"(?P<number>\d{{{NUMBER_WIDTH},}})",
        "album": re.escape(sanitize(album)),
    }
    expression, last = "", 0
    for found in _PLACEHOLDER.finditer(pattern):
        expression += (
            re.escape(pattern[last : found.start()]) + parts[found[1]]
        )  # check_pattern allowed only these
        last = found.end()
    match = re.fullmatch(expression + re.escape(pattern[last:]), name)
    if match is None:
        return None
    number = int(match["number"]) + extra
    return (
        name[: match.start("number")] + f"{number:0{NUMBER_WIDTH}d}" + name[match.end("number") :]
    )
