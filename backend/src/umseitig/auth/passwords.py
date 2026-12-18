import re

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

USERNAME_RE = r"^[a-z0-9_-]{1,32}$"
PASSWORD_MIN = 8

_hasher = PasswordHasher()
# Verified against when the user is unknown, so both failures cost the same time.
DUMMY_HASH = _hasher.hash("dummy-password")


def hash_password(pw: str) -> str:
    return _hasher.hash(pw)


def verify_password(hash: str, pw: str) -> bool:
    try:
        return _hasher.verify(hash, pw)
    except VerifyMismatchError, InvalidHashError:
        return False


def normalise_username(s: str) -> str:
    return s.strip().lower()


def valid_username(s: str) -> bool:
    return re.fullmatch(USERNAME_RE, s) is not None
