import importlib.util
import logging
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from umseitig.config import Settings
from umseitig.models import User
from umseitig.places.lookup import Candidate, is_clear, lookup, normalise

FIXTURES = Path(__file__).parent / "fixtures" / "geonames"
SCRIPT = Path(__file__).parents[1] / "scripts" / "build_places.py"


def _load_script() -> object:
    spec = importlib.util.spec_from_file_location("build_places", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def places_db(tmp_path: Path) -> Path:
    out = tmp_path / "places.sqlite"
    _load_script().build(  # type: ignore[attr-defined]
        FIXTURES / "cities500.txt",
        FIXTURES / "alternateNamesV2.txt",
        out,
        admin1_file=FIXTURES / "admin1CodesASCII.txt",
        date="2026-12-01",
    )
    return out


def names(db: Path, q: str, near_country: str | None = None) -> list[str]:
    return [c.name for c in lookup(q, db_path=db, near_country=near_country)]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("München", "munchen"),
        ("MÜNCHEN", "munchen"),
        ("Weißenfels", "weissenfels"),
        ("Groß-Gerau", "gross gerau"),
        ("  Gross   Gerau ", "gross gerau"),
        ("Wrocław", "wroclaw"),
        ("Saint–Étienne", "saint etienne"),
        ("Muenchen", "muenchen"),
    ],
)
def test_normalise(raw: str, expected: str) -> None:
    assert normalise(raw) == expected


def test_breslau_is_wroclaw_and_clear(places_db: Path) -> None:
    found = lookup("Breslau", db_path=places_db)
    assert [c.name for c in found] == ["Wrocław", "Lindenhurst", "Breslau"]
    top = found[0]
    assert (top.country, top.admin1, top.population) == ("PL", "Lower Silesia", 674079)
    assert (top.matched_name, top.historic) == ("Breslau", True)
    assert (top.latitude, top.longitude) == (51.1, 17.03333)
    assert is_clear(found)


def test_unknown_admin1_is_none(places_db: Path) -> None:
    assert [c.admin1 for c in lookup("Neustadt", db_path=places_db)] == [
        None,
        None,
        "Bavaria",
        None,
    ]
    with sqlite3.connect(places_db) as conn:
        assert conn.execute("SELECT admin1 FROM place WHERE id = 2808000").fetchone() == (None,)


def test_neustadt_is_not_clear(places_db: Path) -> None:
    found = lookup("Neustadt", db_path=places_db)
    assert [c.population for c in found] == [14200, 12500, 9800, 9000]
    assert not is_clear(found)


def test_limit(places_db: Path) -> None:
    assert len(lookup("Neustadt", db_path=places_db, limit=2)) == 2


def test_historic_names(places_db: Path) -> None:
    assert names(places_db, "Lemberg") == ["Lviv"]
    assert names(places_db, "lwow") == ["Lviv"]
    assert names(places_db, "Лемберг") == ["Lviv"]
    assert is_clear(lookup("Lemberg", db_path=places_db))


def test_current_name_is_not_historic(places_db: Path) -> None:
    (found,) = lookup("Munich", db_path=places_db)
    assert (found.name, found.historic) == ("München", False)


@pytest.mark.parametrize("q", ["München", "munchen", "MÜNCHEN", "Münchén"])
def test_umlaut_folding(places_db: Path, q: str) -> None:
    assert names(places_db, q) == ["München"]


@pytest.mark.parametrize(
    ("q", "name"), [("Wuestenrot", "Wüstenrot"), ("MUENCHEN", "München"), ("Koeln", "Köln")]
)
def test_ae_oe_ue_spellings_are_found(places_db: Path, q: str, name: str) -> None:
    (found,) = lookup(q, db_path=places_db)
    assert (found.name, found.matched_name, found.historic) == (name, name, False)


def test_ae_oe_ue_spelling_keeps_historic_flag(places_db: Path) -> None:
    assert [(c.name, c.historic) for c in lookup("Coeln", db_path=places_db)] == [("Köln", True)]


@pytest.mark.parametrize("q", ["Weißenfels", "weissenfels", "WEISSENFELS"])
def test_sharp_s(places_db: Path, q: str) -> None:
    assert names(places_db, q) == ["Weißenfels"]


@pytest.mark.parametrize("q", ["Groß-Gerau", "gross gerau", "Gross  Gerau"])
def test_hyphens_and_spaces(places_db: Path, q: str) -> None:
    assert names(places_db, q) == ["Groß-Gerau"]


def test_country_is_a_weak_boost(places_db: Path) -> None:
    def first(q: str, country: str) -> Candidate:
        return lookup(q, db_path=places_db, near_country=country)[0]

    assert first("Neustadt", "AT").country == "AT"
    assert first("Neustadt", "DE").population == 14200
    assert first("Breslau", "CA").name == "Wrocław"


def test_no_match_and_blank_query(places_db: Path) -> None:
    assert lookup("Atlantis", db_path=places_db) == []
    assert lookup(" - ", db_path=places_db) == []
    assert not is_clear([])


def test_missing_db_gives_nothing(tmp_path: Path) -> None:
    assert lookup("Breslau", db_path=tmp_path / "none.sqlite") == []


def _empty_db(path: Path) -> None:
    sqlite3.connect(path).close()


@pytest.mark.parametrize("make", [lambda p: p.write_bytes(b"junk" * 100), _empty_db])
def test_unusable_db_gives_nothing_and_warns_once(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, make: Callable[[Path], object]
) -> None:
    broken = tmp_path / "broken.sqlite"
    make(broken)
    with caplog.at_level(logging.WARNING, logger="umseitig.places.lookup"):
        assert lookup("Breslau", db_path=broken) == []
        assert lookup("Breslau", db_path=broken) == []
    assert [r.levelno for r in caplog.records] == [logging.WARNING]


def test_database_is_opened_read_only(places_db: Path) -> None:
    before = places_db.read_bytes()
    lookup("Breslau", db_path=places_db)
    assert places_db.read_bytes() == before


def test_api(
    client: TestClient,
    login_as: Callable[[str], TestClient],
    settings: Settings,
    places_db: Path,
) -> None:
    settings.places_db = places_db
    login_as("editor")
    response = client.get("/api/v1/places", params={"q": "Breslau"})
    assert response.status_code == 200
    body = response.json()
    assert body["clear"] is True
    assert body["candidates"][0] | {"place_id": 0} == {
        "place_id": 0,
        "name": "Wrocław",
        "country": "PL",
        "admin1": "Lower Silesia",
        "latitude": 51.1,
        "longitude": 17.03333,
        "population": 674079,
        "feature_code": "PPLA",
        "matched_name": "Breslau",
        "historic": True,
    }
    body = client.get("/api/v1/places", params={"q": "Neustadt"}).json()
    assert body["clear"] is False
    assert len(body["candidates"]) == 4


def test_api_without_database(
    client: TestClient, login_as: Callable[[str], TestClient], settings: Settings, tmp_path: Path
) -> None:
    settings.places_db = tmp_path / "none.sqlite"
    login_as("editor")
    response = client.get("/api/v1/places", params={"q": "Breslau"})
    assert (response.status_code, response.json()) == (200, {"candidates": [], "clear": False})


@pytest.mark.parametrize("q", [None, "", "a", "x" * 101])
def test_api_validates_q(
    client: TestClient, login_as: Callable[[str], TestClient], q: str | None
) -> None:
    login_as("editor")
    params = {} if q is None else {"q": q}
    assert client.get("/api/v1/places", params=params).status_code == 422


def test_api_needs_editor(
    client: TestClient, login_as: Callable[[str], TestClient], make_user: Callable[..., User]
) -> None:
    assert client.get("/api/v1/places", params={"q": "Breslau"}).status_code == 401
    login_as("viewer")
    assert client.get("/api/v1/places", params={"q": "Breslau"}).status_code == 403


def test_build_keeps_only_wanted_names(places_db: Path) -> None:
    with sqlite3.connect(places_db) as conn:
        rows = conn.execute("SELECT name FROM place_name WHERE place_id = 702550").fetchall()
        assert sorted(r[0] for r in rows) == ["Lemberg", "Leopolis", "Lviv", "Lwów", "Лемберг"]
        assert conn.execute("SELECT count(*) FROM place").fetchone() == (13,)
        # one row per place and normalised name; historic wins when both kinds exist
        assert conn.execute(
            "SELECT count(*), max(historic) FROM place_name"
            " WHERE place_id = 2886242 AND norm = 'coln'"
        ).fetchone() == (1, 1)
        assert conn.execute(
            "SELECT count(*) FROM place_name WHERE place_id = 2886242 AND norm = 'koln'"
        ).fetchone() == (1,)
        meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
        assert meta["source_date"] == "2026-12-01"
        assert "CC BY 4.0" in meta["attribution"]
        assert "changed" in meta["attribution"].lower()
