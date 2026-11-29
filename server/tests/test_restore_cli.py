"""ota-restore-check CLI (backup-restore T5): exit codes, help, no secrets."""

import logging
from pathlib import Path
from typing import Any

import pytest

from ota_server.db import restore_cli
from ota_server.db.backup_settings import BackupSettings
from ota_server.db.restore_check import RestoreError

MARKER = "cli-marker-7781"


def _settings() -> BackupSettings:
    return BackupSettings(device_id="kitchen")


def test_help_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as info:
        restore_cli.main(["--help"])
    assert info.value.code == 0
    assert "ota-restore-check" in capsys.readouterr().out


def test_success_runs_both_parts(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    calls: list[Any] = []

    def pg(settings: BackupSettings, dump: Path) -> dict[str, int]:
        calls.append(("pg", dump))
        return {"turn": 2}

    def qd(settings: BackupSettings, path: Path, expected: int) -> int:
        calls.append(("qdrant", path, expected))
        return expected

    archive = tmp_path / "s.archive"
    code = restore_cli.main(
        [str(tmp_path / "d.dump"), "--qdrant-archive", str(archive), "--expected-points", "3"],
        load=_settings,
        restore_fn=pg,
        qdrant_fn=qd,
    )
    assert code == 0
    assert calls == [("pg", tmp_path / "d.dump"), ("qdrant", archive, 3)]
    assert "restore check passed" in caplog.text


def test_qdrant_needs_expected_points(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as info:
        restore_cli.main([str(tmp_path / "d"), "--qdrant-archive", str(tmp_path / "s")])
    assert info.value.code == 2


def test_refusal_returns_one_with_fixed_message(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    def pg(settings: BackupSettings, dump: Path) -> dict[str, int]:
        raise RestoreError("refused: fixed")

    code = restore_cli.main([str(tmp_path / "d")], load=_settings, restore_fn=pg)
    assert code == 1
    assert "refused: fixed" in caplog.text


def test_unexpected_error_logs_class_only(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    def pg(settings: BackupSettings, dump: Path) -> dict[str, int]:
        raise ValueError(MARKER)

    assert restore_cli.main([str(tmp_path / "d")], load=_settings, restore_fn=pg) == 1
    assert MARKER not in caplog.text
    assert "ValueError" in caplog.text


def test_settings_failure_logs_class_only(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    def load() -> BackupSettings:
        raise ValueError(MARKER)

    assert restore_cli.main([str(tmp_path / "d")], load=load) == 1
    assert MARKER not in caplog.text
