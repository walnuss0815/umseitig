from pathlib import Path

import pytest
from pydantic import ValidationError

from umseitig.config import Settings

KEY = "k" * 32


def make(**kwargs: object) -> Settings:
    kwargs.setdefault("secret_key", KEY)
    return Settings(**kwargs)  # type: ignore[arg-type]


def test_secret_required() -> None:
    with pytest.raises(ValidationError):
        Settings()


def test_secret_min_length() -> None:
    with pytest.raises(ValidationError):
        make(secret_key="a" * 31)
    assert make(secret_key="a" * 32).secret_key.get_secret_value() == "a" * 32


def test_short_secret_is_not_echoed() -> None:
    short = "sEcReT-too-short"
    with pytest.raises(ValidationError) as error:
        make(secret_key=short)
    assert short not in str(error.value)


def test_file_variant_wins(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    secret_file = tmp_path / "secret"
    secret_file.write_text("b" * 40 + "\n")
    monkeypatch.setenv("UMSEITIG_SECRET_KEY", "a" * 40)
    monkeypatch.setenv("UMSEITIG_SECRET_KEY_FILE", str(secret_file))
    assert Settings().secret_key.get_secret_value() == "b" * 40


def test_env_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("UMSEITIG_SECRET_KEY", KEY)
    s = Settings()
    assert (s.data_dir, s.import_dir, s.export_dir) == (
        Path("/data"),
        Path("/import"),
        Path("/export"),
    )
    assert (s.poll_seconds, s.max_file_mb, s.max_megapixels) == (3, 300, 200)
    assert (s.stable_seconds, s.decode_timeout_seconds) == (30, 300)
    assert s.base_url is None
    assert s.trusted_proxies == []


def test_database_url_default(tmp_path: Path) -> None:
    assert make(data_dir=tmp_path).database_url == f"sqlite:///{tmp_path}/umseitig.db"


def test_database_url_explicit() -> None:
    assert make(database_url="postgresql+psycopg://x/y").database_url == "postgresql+psycopg://x/y"


def test_trusted_proxies_split(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("UMSEITIG_SECRET_KEY", KEY)
    monkeypatch.setenv("UMSEITIG_TRUSTED_PROXIES", "10.0.0.1, 10.0.0.2")
    assert Settings().trusted_proxies == ["10.0.0.1", "10.0.0.2"]


@pytest.mark.parametrize(
    ("base_url", "expected"),
    [(None, True), ("https://x", True), ("http://192.168.1.5:8080", False)],
)
def test_secure_cookies(base_url: str | None, expected: bool) -> None:
    assert make(base_url=base_url).secure_cookies is expected


@pytest.mark.parametrize(
    ("base_url", "warns"),
    [
        (None, False),
        ("http://localhost:8080", False),
        ("http://127.0.0.1:8080", False),
        ("http://[::1]:8080", False),
        ("http://192.168.1.5:8080", True),
        ("https://photos.example", False),
    ],
)
def test_plain_http_warning(base_url: str | None, warns: bool) -> None:
    warning = make(base_url=base_url).plain_http_warning()
    if warns:
        assert isinstance(warning, str) and warning
    else:
        assert warning is None


@pytest.mark.parametrize(
    "name",
    [
        "poll_seconds",
        "load_pause_seconds",
        "decode_timeout_seconds",
        "max_file_mb",
        "max_megapixels",
    ],
)
@pytest.mark.parametrize("value", [0, -1])
def test_numeric_settings_must_be_positive(name: str, value: int) -> None:
    with pytest.raises(ValidationError):
        make(**{name: value})


def test_stable_seconds_may_be_zero_but_not_negative() -> None:
    assert make(stable_seconds=0).stable_seconds == 0
    with pytest.raises(ValidationError):
        make(stable_seconds=-1)


def test_exiftool_path(monkeypatch: pytest.MonkeyPatch) -> None:
    assert make().exiftool == "exiftool"
    monkeypatch.setenv("UMSEITIG_EXIFTOOL", "/opt/exiftool")
    assert make().exiftool == "/opt/exiftool"
