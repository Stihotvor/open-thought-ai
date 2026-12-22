"""Logging setup (issue #85): no secret value reaches an error text or a log line."""

from pathlib import Path

import pytest
from pydantic import ValidationError
from pydantic_settings import BaseSettings

from ota_server.config import Settings
from ota_server.db.check import _UrlOnly
from ota_server.db.settings import DbSettings
from ota_server.db.setup_settings import SetupSettings

SECRET = "S3cretValue"


@pytest.fixture(autouse=True)
def required(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Valid required fields, and an empty working directory so no env file is read."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OTA_DEVICE_ID", "test")
    monkeypatch.setenv("OTA_DEVICE_TOKEN_SHA256", "0" * 64)
    monkeypatch.setenv("OTA_OWNER_DB_PASSWORD", "x")
    monkeypatch.setenv("OTA_APP_DB_PASSWORD", "x")


@pytest.mark.parametrize(
    ("cls", "field", "value"),
    [
        (Settings, "device_token_sha256", SECRET),
        (DbSettings, "device_id", SECRET),
        # Any string is a valid URL here, so only a wrong type fails.
        (_UrlOnly, "database_url", [SECRET]),
        (SetupSettings, "device_id", SECRET),
    ],
)
def test_bad_value_in_a_settings_class(cls: type[BaseSettings], field: str, value: object) -> None:
    with pytest.raises(ValidationError) as caught:
        cls.model_validate({field: value})
    assert SECRET not in str(caught.value)
    assert field in str(caught.value)


@pytest.mark.parametrize(
    ("variable", "message"),
    [
        ("OTA_WEB_TRUSTED_PROXIES", "must be a comma list of IP addresses or CIDR ranges"),
        ("OTA_WEB_ALLOWED_CLIENTS", "must be a comma list of IP addresses"),
    ],
)
def test_bad_proxy_or_client_list(
    monkeypatch: pytest.MonkeyPatch, variable: str, message: str
) -> None:
    monkeypatch.setenv(variable, SECRET)
    with pytest.raises(ValidationError) as caught:
        Settings()  # type: ignore[call-arg]  # values come from the environment
    assert SECRET not in str(caught.value)
    assert message in str(caught.value)
