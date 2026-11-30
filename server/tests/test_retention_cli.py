"""The retention CLI: exit codes, --dry-run, missing URL, no URL in output (faked run)."""

import tomllib
from pathlib import Path

import pytest

from ota_server.db import retention_cli
from ota_server.db.retention import RetentionResult
from ota_server.db.retention_cli import main
from ota_server.db.settings import DbSettings

URL = "postgresql+psycopg://user:s3cretpw@db.example:5432/ota"


def load() -> DbSettings:
    return DbSettings(device_id="dev1", database_url=URL)  # type: ignore[arg-type]


def load_no_url() -> DbSettings:
    return DbSettings(device_id="dev1")


class FakeRun:
    def __init__(self, result: RetentionResult) -> None:
        self.result = result
        self.calls: list[bool] = []

    def __call__(self, settings: DbSettings, *, dry_run: bool = False) -> RetentionResult:
        self.calls.append(dry_run)
        return self.result


def patch(monkeypatch: pytest.MonkeyPatch, status: str, deleted: int = 7) -> FakeRun:
    fake = FakeRun(RetentionResult(status, deleted))
    monkeypatch.setattr(retention_cli, "run_retention", fake)
    return fake


@pytest.mark.parametrize(
    ("status", "code"), [("ok", 0), ("skipped", 0), ("busy", 0), ("failed", 1)]
)
def test_exit_codes(monkeypatch: pytest.MonkeyPatch, status: str, code: int) -> None:
    patch(monkeypatch, status)
    assert main([], load=load) == code


def test_dry_run(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    fake = patch(monkeypatch, "ok", 42)
    assert main(["--dry-run"], load=load) == 0
    assert fake.calls == [True]
    assert "42" in capsys.readouterr().out


def test_unknown_option_exits_2(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = patch(monkeypatch, "ok")  # QA-029
    with pytest.raises(SystemExit) as exc:
        main(["--force"], load=load)
    assert exc.value.code == 2
    assert fake.calls == []


def test_normal_run(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = patch(monkeypatch, "ok")
    assert main([], load=load) == 0
    assert fake.calls == [False]


def test_entry_point() -> None:
    path = Path(__file__).resolve().parent.parent / "pyproject.toml"
    scripts = tomllib.loads(path.read_text())["project"]["scripts"]
    assert scripts["ota-retention"] == "ota_server.db.retention_cli:main"


def test_no_url_in_output(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    patch(monkeypatch, "failed")
    main([], load=load)
    out = capsys.readouterr()
    assert "s3cretpw" not in out.out + out.err
    assert "db.example" not in out.out + out.err


def test_missing_url_exits_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = patch(monkeypatch, "ok")
    assert main([], load=load_no_url) == 1
    assert fake.calls == []
    assert "OTA_DATABASE_URL" in capsys.readouterr().err


def test_settings_failure_exits_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    patch(monkeypatch, "ok")

    def bad() -> DbSettings:
        raise ValueError(f"bad {URL}")

    assert main([], load=bad) == 1
    out = capsys.readouterr()
    assert "s3cretpw" not in out.out + out.err
