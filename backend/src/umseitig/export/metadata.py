import datetime as dt
import json
import logging
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from umseitig.export.errors import ExportError

log = logging.getLogger(__name__)

TIMEOUT = 120
GPS_TOLERANCE = 1e-5  # degrees, about a metre
# not photo metadata: the file system, derived values and the colour profile's own dates
IGNORED_GROUPS = {"System", "File", "ExifTool", "Composite", "ICC-header", "ICC_Profile"}
TIME_TAG = re.compile(r"Date|Time")
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")  # all but tab, line feed, return


def _escape(value: str) -> str:
    # the argument file holds one argument per line; -ec reads \n and \\ back
    return value.replace("\\", "\\\\").replace("\r", "\\r").replace("\n", "\\n")


def _stamp(date: dt.datetime) -> str:
    return (
        f"{date.year:04d}:{date.month:02d}:{date.day:02d} "
        f"{date.hour:02d}:{date.minute:02d}:{date.second:02d}"
    )


def _run(exiftool: str, args: list[str]) -> str:
    try:
        result = subprocess.run(  # noqa: S603
            [exiftool, *args],
            capture_output=True,
            encoding="utf-8",
            timeout=TIMEOUT,
            check=False,
        )
    except FileNotFoundError as error:
        raise ExportError("exiftool_missing", exiftool) from error
    except subprocess.TimeoutExpired as error:
        raise ExportError("exiftool_failed", "timeout") from error
    if result.returncode != 0:
        reason = (result.stderr or result.stdout).strip()
        log.error("exiftool failed with exit code %s: %s", result.returncode, reason)
        raise ExportError("exiftool_failed", reason)
    return result.stdout


def read_back(exiftool: str, path: Path) -> dict[str, Any]:
    out = _run(exiftool, ["-j", "-n", "-G1", str(path)])
    # numbers stay as written ("1.50", "1e3", "-0"): a description can look like one
    return json.loads(out, parse_float=str, parse_int=str)[0]  # type: ignore[no-any-return]


def _text(value: Any) -> str:
    return ("true" if value else "false") if isinstance(value, bool) else str(value)


def _values(tags: dict[str, Any], key: str) -> list[str]:
    value = tags.get(key, [])
    return [_text(v) for v in (value if isinstance(value, list) else [value])]


def _check(
    tags: dict[str, Any],
    *,
    date: dt.datetime | None,
    description: str,
    names: list[str],
    place: tuple[float, float] | None,
    city: str | None,
) -> None:
    problems = []
    written = {"DateTimeOriginal", "CreateDate"} if date else set()
    for key in tags:
        group, _, name = key.partition(":")
        if group in IGNORED_GROUPS or not name:  # or SourceFile
            continue
        if (
            (TIME_TAG.search(name) and name not in written)
            or name.startswith(("Thumbnail", "Preview"))
            or (place is None and name.startswith("GPS"))
        ):
            problems.append(f"unexpected {key}")
    if date:
        for key in ("ExifIFD:DateTimeOriginal", "ExifIFD:CreateDate"):
            if _values(tags, key) != [_stamp(date)]:
                problems.append(f"{key} is {tags.get(key)!r}")
    if description:
        for key in ("IFD0:ImageDescription", "XMP-dc:Description"):
            if _values(tags, key) != [description]:
                problems.append(f"{key} differs")
    if names:
        for key in ("XMP-digiKam:TagsList", "XMP-dc:Subject"):
            if sorted(_values(tags, key)) != sorted(names):
                problems.append(f"{key} differs")
    if place:
        for key, value, refs in (
            ("GPS:GPSLatitude", place[0], "NS"),
            ("GPS:GPSLongitude", place[1], "EW"),
        ):
            stored = tags.get(key)
            ref = tags.get(f"{key}Ref")
            try:
                if abs(float(str(stored)) - abs(value)) > GPS_TOLERANCE:
                    problems.append(f"{key} is {stored!r}")
            except TypeError, ValueError:
                problems.append(f"{key} is {stored!r}")
            if ref != refs[0 if value >= 0 else 1]:
                problems.append(f"{key}Ref is {ref!r}")
    if city and _values(tags, "XMP-photoshop:City") != [city]:
        problems.append("XMP-photoshop:City differs")
    if problems:
        raise ExportError("metadata_check_failed", "; ".join(problems))


def write_metadata(
    exiftool: str,
    path: Path,
    *,
    keep_orientation: bool,
    date: dt.datetime | None,
    description: str,
    names: list[str],
    place: tuple[float, float] | None,
    city: str | None,
) -> None:
    """Replaces all metadata of the JPEG at `path` with the photo's and checks it by reading back.

    Everything the scanner wrote is removed first, except the colour profile and, for a file that
    was copied unchanged, its orientation, colour space and interoperability index.
    """
    description = CONTROL.sub("", description).strip()
    names = list(dict.fromkeys(n for n in (CONTROL.sub("", n).strip() for n in names) if n))
    city = CONTROL.sub("", city).strip() if city else None
    args = ["-charset", "exif=UTF8", "-charset", "iptc=UTF8", "-ec", "-overwrite_original"]
    args += ["-all=", "-tagsFromFile", "@", "-ICC_Profile"]
    if keep_orientation:
        args += ["-Orientation", "-ColorSpace", "-InteropIndex"]
    if date:
        args += [f"-EXIF:DateTimeOriginal={_stamp(date)}", f"-EXIF:CreateDate={_stamp(date)}"]
    if description:
        text = _escape(description)
        args += [f"-EXIF:ImageDescription={text}", f"-XMP-dc:Description={text}"]
    for name in names:
        args += [f"-XMP-digiKam:TagsList={_escape(name)}", f"-XMP-dc:Subject={_escape(name)}"]
    if place:
        latitude, longitude = place
        args += [
            f"-GPS:GPSLatitude={abs(latitude):.8f}",
            f"-GPS:GPSLatitudeRef={'N' if latitude >= 0 else 'S'}",
            f"-GPS:GPSLongitude={abs(longitude):.8f}",
            f"-GPS:GPSLongitudeRef={'E' if longitude >= 0 else 'W'}",
        ]
    if city:
        args.append(f"-XMP-photoshop:City={_escape(city)}")
    args += ["-XMP-x:XMPToolkit=", str(path)]  # the ExifTool version must not change the bytes
    fd, argfile = tempfile.mkstemp(suffix=".args")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write("\n".join(args) + "\n")
        _run(exiftool, ["-@", argfile])
    finally:
        Path(argfile).unlink(missing_ok=True)
    _check(
        read_back(exiftool, path),
        date=date,
        description=description,
        names=names,
        place=place,
        city=city,
    )
