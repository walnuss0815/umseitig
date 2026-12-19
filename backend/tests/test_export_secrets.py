import pytest
from cryptography.fernet import InvalidToken
from pydantic import SecretStr

from umseitig.config import Settings
from umseitig.export.secrets import decrypt, encrypt


def test_round_trip(settings: Settings) -> None:
    assert decrypt(settings, encrypt(settings, "api-key-ä")) == "api-key-ä"


def test_token_is_not_plaintext(settings: Settings) -> None:
    token = encrypt(settings, "api-key")
    assert isinstance(token, bytes)
    assert b"api-key" not in token


def test_wrong_key_fails(settings: Settings) -> None:
    token = encrypt(settings, "api-key")
    other = settings.model_copy(update={"secret_key": SecretStr("u" * 32)})
    with pytest.raises(InvalidToken):
        decrypt(other, token)


def test_same_secret_key_decrypts_in_a_new_settings_object(settings: Settings) -> None:
    token = encrypt(settings, "api-key")
    again = settings.model_copy(update={"secret_key": SecretStr("t" * 32)})
    assert decrypt(again, token) == "api-key"
