import pytest
from cryptography.fernet import InvalidToken
from pydantic import SecretStr

from umseitig.config import Settings
from umseitig.export.secrets import SecretUnreadable, decrypt, encrypt


def with_key(settings: Settings, key: str) -> Settings:
    return settings.model_copy(update={"secret_key": SecretStr(key)})


def test_round_trip(settings: Settings) -> None:
    assert decrypt(settings, encrypt(settings, "api-key-ä")) == "api-key-ä"


def test_token_is_not_plaintext(settings: Settings) -> None:
    token = encrypt(settings, "api-key")
    assert isinstance(token, bytes)
    assert b"api-key" not in token


def test_wrong_key_is_unreadable(settings: Settings) -> None:
    token = encrypt(settings, "api-key")
    other = with_key(settings, settings.secret_key.get_secret_value() + "x")
    with pytest.raises(SecretUnreadable) as caught:
        decrypt(other, token)
    assert not isinstance(caught.value, InvalidToken)
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__


@pytest.mark.parametrize("token", [b"", b"not a token", b"\xff\x00"])
def test_garbage_is_unreadable(settings: Settings, token: bytes) -> None:
    with pytest.raises(SecretUnreadable):
        decrypt(settings, token)


def test_same_secret_key_decrypts_in_a_new_settings_object(settings: Settings) -> None:
    token = encrypt(settings, "api-key")
    again = with_key(settings, settings.secret_key.get_secret_value())
    assert decrypt(again, token) == "api-key"
