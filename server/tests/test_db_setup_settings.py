"""Setup settings: env names, required passwords, device id check, no secret in repr."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from ota_server.db.setup_settings import SetupSettings

MARKER = "m4rk3rpw"
URL = "postgresql://admin:m4rk3rurl@h/db"


@pytest.fixture(autouse=True)
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OTA_DEVICE_ID", "dev1")
    monkeypatch.setenv("OTA_ADMIN_DATABASE_URL", URL)
    monkeypatch.setenv("OTA_OWNER_DB_PASSWORD", MARKER)
    monkeypatch.setenv("OTA_APP_DB_PASSWORD", MARKER + "2")


def load() -> SetupSettings:
    return SetupSettings()  # type: ignore[call-arg]


def test_values_are_read() -> None:
    s = load()
    assert s.device_id == "dev1"
    assert s.admin_database_url is not None
    assert s.admin_database_url.get_secret_value() == URL
    assert s.owner_db_password.get_secret_value() == MARKER
    assert s.app_db_password.get_secret_value() == MARKER + "2"


def test_secrets_hidden_in_repr_and_str() -> None:
    s = load()
    for text in (repr(s), str(s)):
        assert "m4rk3r" not in text


@pytest.mark.parametrize("name", ["OTA_OWNER_DB_PASSWORD", "OTA_APP_DB_PASSWORD"])
def test_missing_password_fails(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    monkeypatch.delenv(name)
    with pytest.raises(ValidationError):
        load()


@pytest.mark.parametrize("bad", ["", "a" * 41, "Dev", "d'ev"])
def test_invalid_device_id_fails(monkeypatch: pytest.MonkeyPatch, bad: str) -> None:
    monkeypatch.setenv("OTA_DEVICE_ID", bad)
    with pytest.raises(ValidationError):
        load()


def test_only_the_process_environment_is_read() -> None:
    assert SetupSettings.model_config.get("env_file") is None
