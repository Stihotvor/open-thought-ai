"""Backup settings (backup-restore T1): validation, hidden secrets, defaults, entry points."""

import tomllib
from pathlib import Path

import pytest
from pydantic import ValidationError

from ota_server.db.backup_settings import BackupSettings

URL_MARKER = "url-pw-marker-7431"
SECRET_MARKER = "qdrant-marker-9582"
ENV_NAMES = (
    "BACKUP_DIR",
    "QDRANT_URL",
    "QDRANT_API_KEY",
    "SCRATCH_ADMIN_URL",
    "TEST_QDRANT_URL",
    "TEST_QDRANT_API_KEY",
    "DATABASE_URL",
    "KEEP_NIGHTLY",
    "KEEP_PRE_MIGRATION",
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ENV_NAMES:
        monkeypatch.delenv(f"OTA_{name}", raising=False)
    monkeypatch.setenv("OTA_DEVICE_ID", "kitchen")


@pytest.mark.parametrize("value", ["", "Abc", "a" * 41])
def test_invalid_device_id_is_rejected(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("OTA_DEVICE_ID", value)
    with pytest.raises(ValidationError):
        BackupSettings()  # type: ignore[call-arg]  # values come from the environment


def test_secrets_are_hidden(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTA_DATABASE_URL", f"postgresql://u:{URL_MARKER}@h/db")
    monkeypatch.setenv("OTA_QDRANT_API_KEY", SECRET_MARKER)
    monkeypatch.setenv("OTA_QDRANT_URL", f"http://u:{URL_MARKER}@q:6333")
    monkeypatch.setenv("OTA_SCRATCH_ADMIN_URL", f"postgresql://a:{URL_MARKER}@h/db")
    monkeypatch.setenv("OTA_TEST_QDRANT_URL", f"http://u:{URL_MARKER}@t:6333")
    monkeypatch.setenv("OTA_TEST_QDRANT_API_KEY", SECRET_MARKER + "-test")
    settings = BackupSettings()  # type: ignore[call-arg]  # values come from the environment
    for text in (repr(settings), str(settings)):
        assert URL_MARKER not in text
        assert SECRET_MARKER not in text
    assert settings.test_qdrant_api_key is not None
    assert settings.test_qdrant_api_key.get_secret_value() == SECRET_MARKER + "-test"
    assert settings.qdrant_api_key is not None
    assert settings.qdrant_api_key.get_secret_value() == SECRET_MARKER


def test_defaults() -> None:
    settings = BackupSettings()  # type: ignore[call-arg]  # values come from the environment
    assert settings.keep_nightly == 7
    assert settings.keep_pre_migration == 3
    assert settings.backup_dir is None
    assert settings.qdrant_url is None


def test_values_come_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTA_BACKUP_DIR", "/backup")
    monkeypatch.setenv("OTA_KEEP_NIGHTLY", "2")
    settings = BackupSettings()  # type: ignore[call-arg]  # values come from the environment
    assert settings.backup_dir == Path("/backup")
    assert settings.keep_nightly == 2


def test_entry_points_are_listed() -> None:
    data = tomllib.loads((Path(__file__).parent.parent / "pyproject.toml").read_text())
    scripts = data["project"]["scripts"]
    assert scripts["ota-backup"] == "ota_server.db.backup_cli:main"
    assert scripts["ota-restore-check"] == "ota_server.db.restore_cli:main"
