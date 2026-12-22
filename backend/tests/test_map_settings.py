from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient

URL = "/api/v1/settings/map"
DARK = "https://tiles.openfreemap.org/styles/dark"
LIGHT = "https://tiles.openfreemap.org/styles/liberty"


def test_defaults_for_everyone(login_as: Callable[[str], TestClient]) -> None:
    assert login_as("viewer").get(URL).json() == {
        "enabled": True,
        "light_style": LIGHT,
        "dark_style": DARK,
    }


def test_admin_saves_and_everyone_reads(login_as: Callable[[str], TestClient]) -> None:
    body = {"enabled": False, "light_style": "https://tiles.example.org/light.json"}
    assert login_as("admin").put(URL, json=body).json() == body | {"dark_style": DARK}
    assert login_as("viewer").get(URL).json() == body | {"dark_style": DARK}


@pytest.mark.parametrize(
    "url",
    [
        "http://tiles.example.org/style.json",
        "javascript:alert(1)",
        "https:///nohost",
        "//tiles.example.org/s.json",
        "https://" + "a" * 2000,
        "https://[::1",
        "https://:443/x",
        "https://@/x",
        "https://a b/",
        "https://a.org:abc/s",
        "https://u:p@a.org/s",
        "https://u@a.org/s",
        "https://:@a.org/s",
        " https://a.org/s",
        "\thttps://a.org",
        "https://a.org/\nx",
        "https://a.org/s ",
        "\x00",
        "https://a.org/\x7f",
    ],
)
@pytest.mark.parametrize(("key", "default"), [("light_style", LIGHT), ("dark_style", DARK)])
def test_style_urls_must_be_https(
    login_as: Callable[[str], TestClient], key: str, default: str, url: str
) -> None:
    admin = login_as("admin")
    assert admin.put(URL, json={key: url}).status_code == 422
    assert admin.get(URL).json()[key] == default


def test_the_refusal_is_named(login_as: Callable[[str], TestClient]) -> None:
    r = login_as("admin").put(URL, json={"dark_style": "http://tiles.example.org/s.json"})
    assert r.json() == {"detail": "style_url_not_https"}


def test_a_refused_url_saves_nothing(login_as: Callable[[str], TestClient]) -> None:
    admin = login_as("admin")
    body = {"enabled": False, "dark_style": "http://tiles.example.org/s.json"}
    assert admin.put(URL, json=body).status_code == 422
    assert admin.get(URL).json()["enabled"] is True


def test_editors_cannot_change_the_map(login_as: Callable[[str], TestClient]) -> None:
    assert login_as("editor").put(URL, json={"enabled": False}).status_code == 403
