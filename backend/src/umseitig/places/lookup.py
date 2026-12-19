import logging
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from umseitig.places.normalise import normalise

log = logging.getLogger(__name__)
_warned: set[Path] = set()

__all__ = ["Candidate", "is_clear", "lookup", "normalise"]

# lower is better; every other feature code (PPL, PPLX, ...) ranks last
FEATURE_RANK = {"PPLC": 0, "PPLA": 1, "PPLA2": 2, "PPLA3": 3, "PPLA4": 4, "PPLA5": 5}
OTHER_RANK = 6
# a place in the preferred country counts as twice as big: a tie-break, not a rule
COUNTRY_BOOST = 2
CLEAR_FACTOR = 10


@dataclass(frozen=True)
class Candidate:
    place_id: int
    name: str
    country: str
    admin1: str | None
    latitude: float
    longitude: float
    population: int
    feature_code: str
    matched_name: str
    historic: bool


def lookup(
    q: str, *, db_path: Path, limit: int = 5, near_country: str | None = None
) -> list[Candidate]:
    """Places whose current or alternative name equals `q` after folding, best first.

    A missing or unusable database gives no candidates (the latter is logged once per file), the
    app then runs without places.
    """
    norm = normalise(q)
    if not norm or not db_path.is_file():
        return []
    uri = f"{db_path.resolve().as_uri()}?mode=ro&immutable=1"
    try:
        with closing(sqlite3.connect(uri, uri=True)) as conn:
            rows = conn.execute(
                "SELECT p.id, p.name, p.country, p.admin1, p.latitude, p.longitude, p.population,"
                " p.feature_code, n.name, n.historic"
                " FROM place_name n JOIN place p ON p.id = n.place_id WHERE n.norm = ?",
                (norm,),
            ).fetchall()
    except sqlite3.DatabaseError as error:
        if db_path not in _warned:
            _warned.add(db_path)
            log.warning("place database %s is unusable, place lookup is off: %s", db_path, error)
        return []
    found = [
        Candidate(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8], bool(r[9])) for r in rows
    ]

    def rank(c: Candidate) -> tuple[int, int, int]:
        boost = COUNTRY_BOOST if near_country and c.country == near_country else 1
        return (-c.population * boost, FEATURE_RANK.get(c.feature_code, OTHER_RANK), c.place_id)

    return sorted(found, key=rank)[:limit]


def is_clear(candidates: list[Candidate]) -> bool:
    """True if the first candidate is the only one or at least ten times bigger than the second.

    Judge the list `lookup` returned with a `limit` of at least 2, or a cut-off list looks clear.
    """
    if len(candidates) < 2:
        return len(candidates) == 1
    top, second = candidates[0].population, candidates[1].population
    return top > 0 and top >= CLEAR_FACTOR * second
