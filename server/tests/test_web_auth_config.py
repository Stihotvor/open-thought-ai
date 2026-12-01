"""Settings fields for the admin login (rules 1 and 3)."""

from pathlib import Path

import pytest

from ota_server.config import Settings


@pytest.fixture(autouse=True)
def required(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OTA_DEVICE_ID", "test")
    monkeypatch.setenv("OTA_DEVICE_TOKEN_SHA256", "0" * 64)
    monkeypatch.delenv("OTA_ADMIN_PASSWORD_HASH", raising=False)
    monkeypatch.delenv("OTA_WEB_COOKIE_SECURE", raising=False)


def load() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment


def test_defaults() -> None:
    s = load()
    assert s.admin_password_hash == ""
    assert s.web_cookie_secure is False


def test_read_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTA_ADMIN_PASSWORD_HASH", "$argon2id$x")
    monkeypatch.setenv("OTA_WEB_COOKIE_SECURE", "true")
    s = load()
    assert s.admin_password_hash == "$argon2id$x"
    assert s.web_cookie_secure is True
