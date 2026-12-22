from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.suggesthelpers import add_custom, all_places
from umseitig.config import Settings
from umseitig.places.lookup import clear, exact, lookup, rank_custom, search
from umseitig.places.normalise import place_key


@pytest.fixture(autouse=True)
def places(db: Session) -> None:
    add_custom(db, "Grandma's house", ["Oma's"])
    add_custom(db, "Gartenhaus Müller")
    add_custom(db, "Ferienhaus am See", ["Seehaus"])


def ranked(db: Session, q: str, **kw: bool) -> list[tuple[str, str, str]]:
    return [(c.name, c.match, c.matched_name) for c in rank_custom(q, all_places(db), **kw)]


def test_rule_1_exact_name_or_alias(db: Session) -> None:
    assert ranked(db, "oma's") == [("Grandma's house", "exact", "Oma's")]
    assert ranked(db, "GRANDMA'S HOUSE") == [("Grandma's house", "exact", "Grandma's house")]


def test_rule_2_name_or_alias_starts_with_the_input(db: Session) -> None:
    assert ranked(db, "Grand") == [("Grandma's house", "prefix", "Grandma's house")]
    assert ranked(db, "seeh") == [("Ferienhaus am See", "prefix", "Seehaus")]


def test_rule_3_shared_words_without_filler(db: Session) -> None:
    assert ranked(db, "Grandma's place") == [("Grandma's house", "words", "Grandma's house")]
    assert ranked(db, "der die das") == []  # filler words only; best ratio 0.5


def test_rule_4_similar_spelling(db: Session) -> None:
    assert ranked(db, "Gartnhaus Muler") == [
        ("Gartenhaus Müller", "similar", "Gartenhaus Müller")
    ]  # no shared word, ratio 0.938
    assert ranked(db, "Feriehaus")[0][:2] == ("Ferienhaus am See", "similar")
    assert ranked(db, "Gartenzwerg") == []  # best ratio 0.571 (Gartenhaus Müller), below 0.6


def test_the_first_rule_sets_the_rank_and_ties_go_by_name(db: Session) -> None:
    add_custom(db, "Grandpa's garden", lat=1.0, lon=1.0)
    assert [r[1] for r in ranked(db, "Grand")] == ["prefix", "prefix"]
    assert [r[0] for r in ranked(db, "Grand")] == ["Grandma's house", "Grandpa's garden"]


def test_exact_only_skips_rules_2_to_4(db: Session) -> None:
    assert ranked(db, "Grandma's place", exact_only=True) == []
    assert ranked(db, "Oma's", exact_only=True) == [("Grandma's house", "exact", "Oma's")]


def test_umlauts_sharp_s_and_curly_apostrophes_are_one_name(db: Session) -> None:
    add_custom(db, "Großmutters Garten", lat=2.0, lon=2.0)
    assert ranked(db, "OMA’S")[0][1] == "exact"
    assert ranked(db, "Oma´s")[0][:2] == ("Grandma's house", "exact")  # ´ folded before NFKD
    assert place_key("Oma´s") == place_key("oma's") == "oma's"
    assert ranked(db, "Grossmutters Garten")[0][:2] == ("Großmutters Garten", "exact")


def test_geonames_prefix_search(places_db: Path) -> None:
    found = lookup("Bresl", db_path=places_db, prefix=True)
    assert [(c.name, c.matched_name, c.match) for c in found] == [
        ("Wrocław", "Breslau", "prefix"),
        ("Lindenhurst", "Breslau", "prefix"),
        ("Breslau", "Breslau", "prefix"),
    ]
    assert [c.match for c in lookup("Neustadt", db_path=places_db, prefix=True)] == ["exact"] * 4
    assert [c.name for c in lookup("wr", db_path=places_db, prefix=True)] == ["Wrocław"]


def test_search_lists_custom_places_first(db: Session, places_db: Path) -> None:
    add_custom(db, "Breslau Hinterhof", lat=3.0, lon=3.0)
    found = search("Bresl", db, places_db=places_db, prefix=True)
    assert [(c.source, c.name) for c in found][:2] == [
        ("custom", "Breslau Hinterhof"),
        ("geonames", "Wrocław"),
    ]


def test_one_exact_custom_match_is_clear(db: Session, places_db: Path) -> None:
    place = add_custom(db, "Neustadt", lat=4.0, lon=4.0)
    found = exact("neustadt", db, places_db=places_db)
    assert (found[0].source, found[0].place_id, len(found), clear(found)) == (
        "custom",
        str(place.id),
        5,
        True,
    )
    assert not clear(exact("Neustadt an der Kuh", db, places_db=places_db))


def test_api_prefix(
    client: TestClient,
    login_as: Callable[[str], TestClient],
    settings: Settings,
    places_db: Path,
    db: Session,
) -> None:
    settings.places_db = places_db  # "Grandma's house" comes from the autouse fixture
    body = (
        login_as("editor")
        .get("/api/v1/places", params={"q": "Grandma's place", "prefix": "true"})
        .json()
    )
    first = body["candidates"][0]
    assert (first["source"], first["match"], body["clear"]) == ("custom", "words", False)
