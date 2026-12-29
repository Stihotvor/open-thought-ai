"""Settings (tool-safety T7, D8): the MCP host allowlist from OTA_MCP_ALLOWED_HOSTS."""

from pathlib import Path

import pytest

from ota_server.config import Settings

DIGEST = "0" * 64


@pytest.fixture(autouse=True)
def required(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The required fields, and an empty working directory so no env file is read."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OTA_DEVICE_ID", "test")
    monkeypatch.setenv("OTA_DEVICE_TOKEN_SHA256", DIGEST)
    monkeypatch.delenv("OTA_MCP_ALLOWED_HOSTS", raising=False)


def load() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment


def test_allowlist_parsing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTA_MCP_ALLOWED_HOSTS", " N8N, 10.0.0.5,")
    assert load().allowed_hosts == frozenset({"n8n", "10.0.0.5"})


def test_empty_default() -> None:
    assert load().allowed_hosts == frozenset()


def test_voice_fields_are_gone() -> None:
    for name in ("language", "volume", "tts_voice"):
        assert name not in Settings.model_fields


def test_a_bad_time_zone_stops_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    assert load().timezone == "UTC"
    for name in ("Europe/Nowhere", "../etc/passwd", ""):
        monkeypatch.setenv("OTA_TIMEZONE", name)
        with pytest.raises(ValueError, match="IANA time zone"):
            load()


def test_bad_trusted_proxy_stops_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTA_WEB_TRUSTED_PROXIES", "10.0.0.x")
    with pytest.raises(ValueError):
        load()


def test_trusted_proxies_default_empty_and_cidr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OTA_WEB_TRUSTED_PROXIES", raising=False)
    assert load().trusted_proxies == frozenset()
    monkeypatch.setenv("OTA_WEB_TRUSTED_PROXIES", "10.0.0.0/24, fd00::1")
    assert len(load().trusted_proxies) == 2


def test_global_limit_default_20(monkeypatch: pytest.MonkeyPatch) -> None:
    from ota_server.web.auth_throttle import LoginThrottle

    monkeypatch.delenv("OTA_WEB_LOGIN_GLOBAL_LIMIT", raising=False)
    assert load().web_login_global_limit == 20
    t = LoginThrottle(lambda: 1.0)
    results = [t.record_failure(f"1.1.{i // 200}.{i % 200}") for i in range(20)]
    assert results[-1] == "global_lock"


def test_global_limit_zero_turns_lock_off(monkeypatch: pytest.MonkeyPatch) -> None:
    from ota_server.web.auth_throttle import LoginThrottle

    monkeypatch.setenv("OTA_WEB_LOGIN_GLOBAL_LIMIT", "0")
    limit = load().web_login_global_limit
    t = LoginThrottle(lambda: 1.0, limit)
    results = [t.record_failure(f"2.2.2.{i}") for i in range(50)]
    assert "global_lock" not in results
    assert t.check("9.9.9.9") == 0


def test_turn_deadline_default_and_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OTA_TURN_DEADLINE_S", raising=False)
    assert load().turn_deadline_s == 8.0
    monkeypatch.setenv("OTA_TURN_DEADLINE_S", "30")
    assert load().turn_deadline_s == 30.0
    for bad in ("0", "-1", "301"):
        monkeypatch.setenv("OTA_TURN_DEADLINE_S", bad)
        with pytest.raises(ValueError):
            load()
