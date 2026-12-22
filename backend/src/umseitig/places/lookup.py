import logging
import re
import sqlite3
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from umseitig.models import CustomPlace
from umseitig.places.normalise import normalise, place_key

log = logging.getLogger(__name__)
_warned: set[Path] = set()

__all__ = [
    "Candidate",
    "clear",
    "exact",
    "is_clear",
    "lookup",
    "normalise",
    "rank_custom",
    "search",
]

# lower is better; every other feature code (PPL, PPLX, ...) ranks last
FEATURE_RANK = {"PPLC": 0, "PPLA": 1, "PPLA2": 2, "PPLA3": 3, "PPLA4": 4, "PPLA5": 5}
OTHER_RANK = 6
# a place in the preferred country counts as twice as big: a tie-break, not a rule
COUNTRY_BOOST = 2
CLEAR_FACTOR = 10
SIMILAR = 0.6
# words that say what kind of place it is, not which one
FILLER = frozenset(
    ("s the of at house place haus bei beim zu zum zur der die das des von vom im am").split()
)


@dataclass(frozen=True)
class Candidate:
    place_id: int | str
    name: str
    country: str | None
    admin1: str | None
    latitude: float
    longitude: float
    population: int
    feature_code: str
    matched_name: str
    historic: bool
    source: Literal["custom", "geonames"] = "geonames"
    match: Literal["exact", "prefix", "words", "similar"] = "exact"


def lookup(
    q: str,
    *,
    db_path: Path,
    limit: int = 5,
    near_country: str | None = None,
    prefix: bool = False,
) -> list[Candidate]:
    """Places whose current or alternative name equals `q` after folding, best first.

    With `prefix`, names that start with `q` count too (one row per place, exact matches first).
    A missing or unusable database gives no candidates (the latter is logged once per file), the
    app then runs without places.
    """
    norm = normalise(q)
    if not norm or not db_path.is_file():
        return []
    uri = f"{db_path.resolve().as_uri()}?mode=ro&immutable=1"
    where = "n.norm >= :q AND n.norm < :q || char(1114111)" if prefix else "n.norm = :q"
    cap = " LIMIT 50" if prefix else ""
    try:
        with closing(sqlite3.connect(uri, uri=True)) as conn:
            rows = conn.execute(
                "SELECT p.id, p.name, p.country, p.admin1, p.latitude, p.longitude, p.population,"  # noqa: S608
                " p.feature_code, n.name, n.historic, n.norm = :q"
                f" FROM place_name n JOIN place p ON p.id = n.place_id WHERE {where}"
                " ORDER BY n.norm = :q DESC, p.population DESC, p.id, n.norm, n.name" + cap,
                {"q": norm},
            ).fetchall()
    except sqlite3.DatabaseError as error:
        if db_path not in _warned:
            _warned.add(db_path)
            log.warning("place database %s is unusable, place lookup is off: %s", db_path, error)
        return []
    seen: dict[int, Candidate] = {}
    for r in rows:
        seen.setdefault(
            r[0],
            Candidate(
                r[0],
                r[1],
                r[2],
                r[3],
                r[4],
                r[5],
                r[6],
                r[7],
                r[8],
                bool(r[9]),
                match="exact" if r[10] else "prefix",
            ),
        )

    def rank(c: Candidate) -> tuple[bool, int, int, int]:
        boost = COUNTRY_BOOST if near_country and c.country == near_country else 1
        return (
            c.match != "exact",
            -c.population * boost,
            FEATURE_RANK.get(c.feature_code, OTHER_RANK),
            int(c.place_id),
        )

    return sorted(seen.values(), key=rank)[:limit]


RULES: tuple[Literal["exact", "prefix", "words", "similar"], ...] = (
    "exact",
    "prefix",
    "words",
    "similar",
)


def _words(key: str) -> set[str]:
    return set(re.findall(r"\w+", key)) - FILLER


# shortcut: all custom places are loaded and ranked per call, slow beyond a few thousand; move to a place and alias table matched in SQL then  # noqa: E501
def rank_custom(
    q: str, places: Sequence[CustomPlace], *, exact_only: bool = False
) -> list[Candidate]:
    """Custom places by the first rule that matches, then by name."""
    key = place_key(q)
    if not key:
        return []
    found: list[Candidate] = []
    for place in places:
        names = [place.name, *place.aliases]
        keys = [place_key(n) for n in names]
        for match in RULES[:1] if exact_only else RULES:
            scores: list[float]
            if match == "exact":
                scores = [k == key for k in keys]
            elif match == "prefix":
                scores = [k.startswith(key) for k in keys]
            elif match == "words":
                scores = [len(_words(key) & _words(k)) for k in keys]
            else:
                scores = [SequenceMatcher(None, key, k).ratio() for k in keys]
            best = max(scores)
            if best >= (SIMILAR if match == "similar" else 1):
                matched = names[scores.index(best)]
                found.append(
                    Candidate(
                        str(place.id),
                        place.name,
                        None,
                        None,
                        place.latitude,
                        place.longitude,
                        0,
                        "",
                        matched,
                        False,
                        "custom",
                        match,
                    )
                )
                break
    return sorted(found, key=lambda c: (RULES.index(c.match), c.name))


def search(
    q: str, db: Session, *, places_db: Path, prefix: bool, limit: int = 10
) -> list[Candidate]:
    """Custom places first, then GeoNames; `prefix` adds the GeoNames names that start with `q`."""
    custom = rank_custom(q, list(db.scalars(select(CustomPlace))))
    return (custom + lookup(q, db_path=places_db, limit=limit, prefix=prefix))[:limit]


def exact(q: str, db: Session, *, places_db: Path) -> list[Candidate]:
    """The one custom place named `q` (if any), then the GeoNames places named `q`."""
    custom = rank_custom(q, list(db.scalars(select(CustomPlace))), exact_only=True)
    return custom[:1] + lookup(q, db_path=places_db, limit=5)


def clear(found: list[Candidate]) -> bool:
    """True if the first candidate matches exactly and is a custom place or clearly the biggest."""
    if not found or found[0].match != "exact":
        return False
    return found[0].source == "custom" or is_clear(found)


def is_clear(candidates: list[Candidate]) -> bool:
    """True if the first candidate is the only one or at least ten times bigger than the second.

    Judge the list `lookup` returned with a `limit` of at least 2, or a cut-off list looks clear.
    """
    if len(candidates) < 2:
        return len(candidates) == 1
    top, second = candidates[0].population, candidates[1].population
    return top > 0 and top >= CLEAR_FACTOR * second
