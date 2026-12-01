"""PasswordChecker, hash_password and validate_hash (admin login rules 1 and 3)."""

import logging

import pytest
from argon2 import PasswordHasher

from ota_server.web import auth_password
from ota_server.web.auth_password import PasswordChecker, hash_password, validate_hash

PW = "test-password-correct-horse"
WRONG = "test-password-wrong"


def test_hash_is_argon2id_and_verifies() -> None:
    h = hash_password(PW)
    assert h.startswith("$argon2id$")
    assert PasswordChecker(h).verify(PW) is True
    assert PasswordChecker(h).verify(WRONG) is False


def test_validate_accepts_good_hash() -> None:
    h = hash_password(PW)
    assert validate_hash(h) == h


@pytest.mark.parametrize(
    "text", ["", "plain", "$argon2i$v=19$m=8,t=1,p=1$YWJj$YWJj", "$argon2id$garbage", "$2b$12$abc"]
)
def test_validate_rejects_bad(text: str) -> None:
    with pytest.raises(ValueError, match="OTA_ADMIN_PASSWORD_HASH") as exc:
        validate_hash(text)
    if text:
        assert text not in str(exc.value)


@pytest.mark.parametrize("stored", ["", "garbage", "$argon2id$garbage", "$argon2id$v=19$m=8"])
def test_unusable_hash_returns_false_and_still_verifies_once(
    stored: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    real = PasswordHasher.verify

    def spy(self: PasswordHasher, hash_: str | bytes, password: str | bytes) -> bool:
        calls.append(str(hash_))
        return real(self, hash_, password)

    monkeypatch.setattr(PasswordHasher, "verify", spy)
    assert PasswordChecker(stored).verify(PW) is False
    assert len(calls) == 1
    assert calls[0] == auth_password.DUMMY_HASH


def test_wrong_password_performs_one_verify(monkeypatch: pytest.MonkeyPatch) -> None:
    checker = PasswordChecker(hash_password(PW))
    calls: list[int] = []
    real = PasswordHasher.verify

    def spy(self: PasswordHasher, hash_: str | bytes, password: str | bytes) -> bool:
        calls.append(1)
        return real(self, hash_, password)

    monkeypatch.setattr(PasswordHasher, "verify", spy)
    assert checker.verify(WRONG) is False
    assert len(calls) == 1


def test_dummy_hash_never_matches() -> None:
    assert PasswordChecker("").verify("") is False
    assert PasswordChecker("").verify(auth_password.DUMMY_HASH) is False


def test_password_not_in_logs_or_errors(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    PasswordChecker("garbage").verify(PW)
    with pytest.raises(ValueError) as exc:
        validate_hash("garbage")
    assert PW not in caplog.text
    assert PW not in str(exc.value)
