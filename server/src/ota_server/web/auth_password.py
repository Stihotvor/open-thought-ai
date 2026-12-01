"""Admin password hashing and checking with argon2id (admin login rules 1 and 3)."""

import secrets

from argon2 import PasswordHasher, extract_parameters
from argon2.exceptions import InvalidHashError, VerificationError

ENV_NAME = "OTA_ADMIN_PASSWORD_HASH"
_PREFIX = "$argon2id$"
_HASHER = PasswordHasher()
# Verified when the stored hash is unusable: a bad config costs the same as a wrong password.
DUMMY_HASH = _HASHER.hash(secrets.token_urlsafe(32))


def hash_password(password: str) -> str:
    return _HASHER.hash(password)


def validate_hash(text: str) -> str:
    """Return text if it is a parseable argon2id hash; else ValueError (never echoing the value)."""
    if text.startswith(_PREFIX):
        try:
            extract_parameters(text)
        except (InvalidHashError, ValueError):
            pass
        else:
            return text
    raise ValueError(f"{ENV_NAME} is not a valid argon2id hash; create one with ota-admin-hash")


class PasswordChecker:
    def __init__(self, hash_text: str) -> None:
        try:
            self._hash: str | None = validate_hash(hash_text)
        except ValueError:
            self._hash = None

    def verify(self, password: str) -> bool:
        """One argon2 verify at normal cost, whatever the state of the stored hash."""
        usable = self._hash is not None
        target = self._hash if self._hash is not None else DUMMY_HASH
        try:
            _HASHER.verify(target, password)
        except (VerificationError, InvalidHashError, ValueError):
            return False
        return usable
