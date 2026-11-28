"""Settings for ota-db-setup, read from environment variables with the OTA_ prefix."""

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from ota_server.config import ENV_FILE
from ota_server.db.names import DEVICE_ID_PATTERN


class SetupSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="OTA_", env_file=ENV_FILE, extra="ignore")

    device_id: str = Field(pattern=f"^{DEVICE_ID_PATTERN.pattern}$")
    # Admin URL, direct to Postgres. Secrets are hidden from repr and str.
    admin_database_url: SecretStr | None = None
    owner_db_password: SecretStr
    app_db_password: SecretStr
