import os
import re
import unicodedata
import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime

DEFAULT_PATTERN = "{date}_{number}.jpg"
PATTERN_PLACEHOLDERS = ("date", "number", "album")
NO_ALBUM = {"de": "Ohne Album", "en": "No album"}
UNDATED = "undated"
MAX_NAME_BYTES = 150
MAX_PATTERN_BYTES = 100
NUMBER_WIDTH = 3

_UNSAFE = re.compile(r'[/\\\x00-\x1f\x7f-\x9f:*?"<>|]')  # control characters, what Windows refuses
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
    return chosen or origin or first or NO_ALBUM.get(language, NO_ALBUM["de"])


def check_pattern(pattern: str) -> None:
    if len(pattern.encode()) > MAX_PATTERN_BYTES:
        raise ValueError(f"pattern may hold at most {MAX_PATTERN_BYTES} bytes")
    names = _PLACEHOLDER.findall(pattern)
    if not set(names) <= set(PATTERN_PLACEHOLDERS) or names.count("number") != 1:
        raise ValueError("pattern needs one {number} and may only use {date}, {number}, {album}")
    if not pattern.lower().endswith(".jpg") or "/" in pattern or "\\" in pattern:
        raise ValueError("pattern must be a file name ending in .jpg")
    if _clean(pattern) != pattern:
        raise ValueError("pattern must not start with a space or dot, hold .. or odd characters")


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
        name = render(_clip(album, max(len(album.encode()) - over, 0)).rstrip(" ."))
    return name or "_"


def _matcher(pattern: str, album: str) -> re.Pattern[str]:
    parts = {
        "date": rf"(?:\d{{4}}-\d{{2}}-\d{{2}}|{UNDATED})",
        "number": rf"(?P<number>\d{{{NUMBER_WIDTH},}})",
        "album": album,
    }
    expression, last = "", 0
    for found in _PLACEHOLDER.finditer(pattern):
        expression += re.escape(pattern[last : found.start()]) + parts[found[1]]
        last = found.end()
    return re.compile(expression + re.escape(pattern[last:]))


def renumbered(pattern: str, name: str, album: str, extra: int) -> str | None:
    """`name` with its number raised by `extra`, or None when `name` does not fit the pattern."""
    if extra == 0:
        return name
    # the album as it is, or anything when the name had to cut it short
    for part in (re.escape(sanitize(album)), ".*?"):
        if match := _matcher(pattern, part).fullmatch(name):
            number = int(match["number"]) + extra
            first, last = match.span("number")
            return name[:first] + f"{number:0{NUMBER_WIDTH}d}" + name[last:]
    return None


@dataclass(frozen=True)
class NameInput:
    photo_id: uuid.UUID
    folder: str
    date: datetime | None
    scanned_at: datetime


@dataclass(frozen=True)
class Named:
    photo_id: uuid.UUID
    folder: str
    name: str


def _grid_order(item: NameInput) -> tuple[bool, datetime, datetime, uuid.UUID]:
    return (item.date is None, item.date or datetime.min, item.scanned_at, item.photo_id)


def _unique(name: str, taken: set[str]) -> str:
    stem, extension = os.path.splitext(name)
    candidate, n = name, 1
    while candidate.casefold() in taken:
        n += 1
        tail = f"-{n}{extension}"
        candidate = _clip(stem, MAX_NAME_BYTES - len(tail.encode())).rstrip(" .") + tail
    taken.add(candidate.casefold())
    return candidate


def assign_names(
    items: Sequence[NameInput], pattern: str, *, reserved: Collection[str] = ()
) -> list[Named]:
    """Folder and file name per photo, ordered by folder and then like the grid.

    Folders that differ only in case are one folder, named like the first photo's. `{number}`
    counts per folder. A folder named like one of `reserved` (compared without case) gets a `_`
    suffix, and a name that is taken in its folder gets `-2`, `-3` and so on.
    """
    held = {name.casefold() for name in reserved}
    keyed = []
    for item in items:
        folder = sanitize(item.folder)
        keyed.append((sanitize(f"{folder}_") if folder.casefold() in held else folder, item))
    keyed.sort(key=lambda pair: (pair[0].casefold(), _grid_order(pair[1])))
    spelling: dict[str, str] = {}
    counts: dict[str, int] = {}
    taken: dict[str, set[str]] = {}
    named = []
    for found, item in keyed:
        key = found.casefold()
        folder = spelling.setdefault(key, found)
        counts[key] = counts.get(key, 0) + 1
        name = file_name_for(pattern, date=item.date, number=counts[key], album=folder)
        named.append(Named(item.photo_id, folder, _unique(name, taken.setdefault(key, set()))))
    return named
