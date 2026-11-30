"""Backup settings, read from environment variables with the OTA_ prefix (env only, no env file)."""

from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from ota_server.db.names import DEVICE_ID_PATTERN


class BackupSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="OTA_", extra="ignore")

    device_id: str = Field(pattern=f"^{DEVICE_ID_PATTERN.pattern}$")
    # URLs and the Qdrant secret are hidden from repr and str.
    database_url: SecretStr | None = None
    backup_dir: Path | None = None
    qdrant_url: SecretStr | None = None
    qdrant_api_key: SecretStr | None = None
    scratch_admin_url: SecretStr | None = None
    test_qdrant_url: SecretStr | None = None
    test_qdrant_api_key: SecretStr | None = None
    keep_nightly: int = Field(default=7, ge=1)
    keep_pre_migration: int = Field(default=3, ge=1)
