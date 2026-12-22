"""Settings for ota-db-setup, read from environment variables with the OTA_ prefix."""

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from ota_server.db.names import DEVICE_ID_PATTERN


class SetupSettings(BaseSettings):
    # Process environment only: the admin secrets come from the shell, never from a file.
    model_config = SettingsConfigDict(
        env_prefix="OTA_", env_file=None, extra="ignore", hide_input_in_errors=True
    )

    device_id: str = Field(pattern=f"^{DEVICE_ID_PATTERN.pattern}$")
    # Admin URL, direct to Postgres. Secrets are hidden from repr and str.
    admin_database_url: SecretStr | None = None
    owner_db_password: SecretStr
    app_db_password: SecretStr
