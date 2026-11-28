"""The setup CLI: exit codes, rotate flag, validation before connect, no secret in logs."""

import logging
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from ota_server.db.setup import SetupError
from ota_server.db.setup_cli import main
from ota_server.db.setup_settings import SetupSettings

PW = "m4rk3rpw"
URL = "postgresql://admin:m4rk3rurl@h/db"
ENV = {
    "OTA_DEVICE_ID": "dev1",
    "OTA_ADMIN_DATABASE_URL": URL,
    "OTA_OWNER_DB_PASSWORD": PW,
    "OTA_APP_DB_PASSWORD": PW + "2",
}


@pytest.fixture(autouse=True)
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    for key, value in ENV.items():
        monkeypatch.setenv(key, value)


class FakeSetup:
    def __init__(self, result: list[str] | None = None, error: Exception | None = None) -> None:
        self.result = [] if result is None else result
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def __call__(self, settings: SetupSettings, **kwargs: Any) -> list[str]:
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.result


def test_missing_password_exits_nonzero_without_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OTA_APP_DB_PASSWORD")
    fake = FakeSetup()
    assert main([], setup_fn=fake) != 0
    assert fake.calls == []


@pytest.mark.parametrize("bad", ["", "a" * 41, "Dev", "d'ev"])
def test_invalid_device_id_exits_nonzero_without_connection(
    monkeypatch: pytest.MonkeyPatch, bad: str
) -> None:
    monkeypatch.setenv("OTA_DEVICE_ID", bad)
    fake = FakeSetup()
    assert main([], setup_fn=fake) != 0
    assert fake.calls == []


def test_rotate_flag() -> None:
    fake = FakeSetup()
    assert main([], setup_fn=fake) == 0
    assert main(["--rotate-passwords"], setup_fn=fake) == 0
    assert [c["rotate_passwords"] for c in fake.calls] == [False, True]


@pytest.mark.parametrize("result", [["roles", "schema"], []])
def test_success_and_no_change_exit_zero(result: list[str]) -> None:
    assert main([], setup_fn=FakeSetup(result)) == 0


@pytest.mark.parametrize("error", [SetupError("setup failed"), RuntimeError(f"boom {URL} {PW}")])
def test_failure_exit_and_no_secret(error: Exception, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    assert main([], setup_fn=FakeSetup(error=error)) != 0
    assert "m4rk3r" not in caplog.text


def test_load_failure_logs_no_secret(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("OTA_DEVICE_ID", "Bad")
    caplog.set_level(logging.DEBUG)
    assert main([], setup_fn=FakeSetup()) != 0
    assert "m4rk3r" not in caplog.text


def test_entry_point_help() -> None:
    exe = Path(sys.executable).parent / "ota-db-setup"
    if not exe.exists():
        pytest.skip("package not installed with the entry point")
    assert subprocess.run([str(exe), "--help"], check=False).returncode == 0
