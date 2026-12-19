from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from umseitig.export.settings import (
    DEFAULT_TEMPLATE,
    PLACEHOLDERS,
    get_content_language,
    get_template,
    set_content_language,
    set_template,
)
from umseitig.models import AppSetting

URL = "/api/v1/settings/export"


def test_default_template_lists_the_five_placeholders_on_separate_lines() -> None:
    assert DEFAULT_TEMPLATE.split("\n") == [f"{{{name}}}" for name in PLACEHOLDERS]
    assert set(PLACEHOLDERS) == {"own_description", "back_text", "names", "caption", "date_note"}


def test_getters_default(db: Session) -> None:
    assert get_content_language(db) == "de"
    assert get_template(db) == DEFAULT_TEMPLATE


def test_setters_round_trip_in_app_setting(db: Session) -> None:
    set_content_language(db, "en", None)
    set_template(db, "{caption}", None)
    db.commit()
    assert get_content_language(db) == "en"
    assert get_template(db) == "{caption}"
    assert db.get_one(AppSetting, "content_language").value == "en"
    assert db.get_one(AppSetting, "export.template").value == "{caption}"
    set_content_language(db, "de", None)
    db.commit()
    assert get_content_language(db) == "de"


def test_get_returns_defaults(login_as: Callable[[str], TestClient]) -> None:
    response = login_as("admin").get(URL)
    assert response.status_code == 200
    assert response.json() == {"content_language": "de", "template": DEFAULT_TEMPLATE}


def test_put_changes_one_or_both(login_as: Callable[[str], TestClient]) -> None:
    client = login_as("admin")
    response = client.put(URL, json={"content_language": "en"})
    assert response.json() == {"content_language": "en", "template": DEFAULT_TEMPLATE}
    response = client.put(URL, json={"template": "{caption}\n{names}"})
    assert response.json() == {"content_language": "en", "template": "{caption}\n{names}"}
    assert client.get(URL).json() == response.json()


def test_put_records_who_changed_it(login_as: Callable[[str], TestClient], db: Session) -> None:
    login_as("admin").put(URL, json={"template": "{caption}"})
    assert db.get_one(AppSetting, "export.template").updated_by is not None


@pytest.mark.parametrize("body", [{"content_language": "fr"}, {"template": "x" * 2001}])
def test_put_validates(login_as: Callable[[str], TestClient], body: dict[str, str]) -> None:
    response = login_as("admin").put(URL, json=body)
    assert response.status_code == 422


def test_template_of_2000_characters_is_accepted(login_as: Callable[[str], TestClient]) -> None:
    assert login_as("admin").put(URL, json={"template": "x" * 2000}).status_code == 200


def test_unknown_placeholders_are_listed(login_as: Callable[[str], TestClient]) -> None:
    client = login_as("admin")
    response = client.put(URL, json={"template": "{caption}\n{foo} {bar} {foo} {names}"})
    assert response.status_code == 422
    assert response.json() == {"detail": "unknown_placeholder", "placeholders": ["bar", "foo"]}
    assert client.get(URL).json()["template"] == DEFAULT_TEMPLATE


def test_empty_template_is_allowed(login_as: Callable[[str], TestClient]) -> None:
    client = login_as("admin")
    assert client.put(URL, json={"template": ""}).json()["template"] == ""
