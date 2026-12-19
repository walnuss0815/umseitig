"""Build places.sqlite from GeoNames cities500 and alternateNamesV2.

Usage: build_places.py CITIES ALTERNATE_NAMES OUT [--admin1 FILE] [--date YYYY-MM-DD]
(FILE is admin1CodesASCII.txt: it turns region codes into names; unknown codes stay empty)

Stdlib only and not part of the package; it borrows the name folding from the app so lookups and
the index agree.
"""

import argparse
import sqlite3
import sys
import unicodedata
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from umseitig.places.normalise import normalise  # noqa: E402

LANGUAGES = {"de", "en", "pl", "cs", "fr", "it", "nl", ""}  # "" is a name without a language
# alternateNamesV2 also holds links, post codes and airport codes as "languages"
PSEUDO_LANGUAGES = {"link", "post", "iata", "icao", "faac", "wkdt", "abbr", "unlc"}
ATTRIBUTION = (
    "Contains data from GeoNames (https://www.geonames.org/), licensed under CC BY 4.0 "
    "(https://creativecommons.org/licenses/by/4.0/). Changed: reduced to places with at least "
    "500 inhabitants and selected name languages, and converted to a SQLite database with a "
    "folded-name index."
)
SCHEMA = """
CREATE TABLE place (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, ascii_name TEXT NOT NULL, country TEXT NOT NULL,
    admin1 TEXT, feature_code TEXT NOT NULL, population INTEGER NOT NULL,
    latitude REAL NOT NULL, longitude REAL NOT NULL
);
-- clustered on norm, so this is the index on norm; one row per place and folded name
CREATE TABLE place_name (
    norm TEXT NOT NULL, place_id INTEGER NOT NULL, name TEXT NOT NULL, historic INTEGER NOT NULL,
    PRIMARY KEY (norm, place_id)
) WITHOUT ROWID;
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
# people type ae/oe/ue for ä/ö/ü; the query side stays plain, so the index gets these spellings too
UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue"})
ADD_NAME = (
    "INSERT INTO place_name VALUES (?, ?, ?, ?) "
    "ON CONFLICT (norm, place_id) DO UPDATE SET historic = max(historic, excluded.historic)"
)


def read_rows(path: Path, columns: int) -> Iterator[list[str]]:
    with path.open(encoding="utf-8") as file:
        for line in file:
            fields = line.rstrip("\n").split("\t")
            if len(fields) > 1:
                yield fields + [""] * (columns - len(fields))


def add_name(conn: sqlite3.Connection, place_id: int, name: str, historic: bool) -> None:
    for spelling in {name, unicodedata.normalize("NFC", name).translate(UMLAUTS)}:
        if norm := normalise(spelling):
            conn.execute(ADD_NAME, (norm, place_id, name, int(historic)))


def build(
    cities: Path,
    alternates: Path,
    out: Path,
    *,
    admin1_file: Path | None = None,
    date: str | None = None,
) -> None:
    admin1_names = {}
    if admin1_file:
        admin1_names = {f[0]: f[1] for f in read_rows(admin1_file, 2)}
    out.unlink(missing_ok=True)
    conn = sqlite3.connect(out)
    conn.executescript(SCHEMA)
    kept = set()
    for f in read_rows(cities, 19):
        place_id, name, ascii_name, country, admin1 = int(f[0]), f[1], f[2], f[8], f[10]
        admin1 = admin1_names.get(f"{country}.{admin1}")
        conn.execute(
            "INSERT INTO place VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (place_id, name, ascii_name, country, admin1, f[7], int(f[14] or 0), f[4], f[5]),
        )
        for own in (name, ascii_name):
            add_name(conn, place_id, own, False)
        kept.add(place_id)
    for f in read_rows(alternates, 10):
        language, colloquial, historic = f[2], f[6] == "1", f[7] == "1"
        if (
            int(f[1]) in kept
            and language not in PSEUDO_LANGUAGES
            and (historic or (language in LANGUAGES and not colloquial))
        ):
            add_name(conn, int(f[1]), f[3], historic)
    meta = {
        "source": "GeoNames cities500 and alternateNamesV2",
        "source_date": date or datetime.now(UTC).date().isoformat(),
        "attribution": ATTRIBUTION,
    }
    conn.executemany("INSERT INTO meta VALUES (?, ?)", meta.items())
    conn.commit()
    places = conn.execute("SELECT count(*) FROM place").fetchone()[0]
    names = conn.execute("SELECT count(*) FROM place_name").fetchone()[0]
    conn.execute("VACUUM")
    conn.close()
    print(f"{places} places, {names} names, {out.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cities", type=Path)
    parser.add_argument("alternates", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--admin1", type=Path)
    parser.add_argument("--date")
    args = parser.parse_args()
    build(args.cities, args.alternates, args.out, admin1_file=args.admin1, date=args.date)
