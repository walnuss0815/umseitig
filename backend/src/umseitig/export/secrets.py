import base64

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from umseitig.config import Settings


class SecretUnreadable(Exception):
    """The stored secret does not decrypt: the secret key changed or the data is damaged."""


def _fernet(settings: Settings) -> Fernet:
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=b"umseitig-secrets-v1").derive(
        settings.secret_key.get_secret_value().encode()
    )
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt(settings: Settings, plaintext: str) -> bytes:
    return _fernet(settings).encrypt(plaintext.encode())


def decrypt(settings: Settings, token: bytes) -> str:
    try:
        return _fernet(settings).decrypt(token).decode()
    except InvalidToken:
        raise SecretUnreadable from None
