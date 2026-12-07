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


def patch_both(
    monkeypatch: pytest.MonkeyPatch,
    status: str,
    deleted: int = 7,
    audit: RetentionResult | None = None,
) -> tuple[FakeRun, FakeRun]:
    fake = FakeRun(RetentionResult(status, deleted))
    audit_fake = FakeRun(audit or RetentionResult("ok", 0))
    monkeypatch.setattr(retention_cli, "run_retention", fake)
    monkeypatch.setattr(retention_cli, "run_audit_retention", audit_fake)
    return fake, audit_fake


def patch(monkeypatch: pytest.MonkeyPatch, status: str, deleted: int = 7) -> FakeRun:
    return patch_both(monkeypatch, status, deleted)[0]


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


def test_audit_line_follows_the_conversation_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    patch_both(monkeypatch, "ok", 7, RetentionResult("ok", 3))
    assert main([], load=load) == 0
    assert capsys.readouterr().out.splitlines() == [
        "retention ok: deleted 7",
        "audit retention ok: deleted 3",
    ]


def test_audit_runs_when_the_conversation_phase_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    _, audit = patch_both(monkeypatch, "failed")
    assert main([], load=load) == 1
    assert audit.calls == [False]


def test_exit_1_when_the_audit_phase_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_both(monkeypatch, "ok", 7, RetentionResult("failed", 0))
    assert main([], load=load) == 1


def test_dry_run_reaches_both_phases(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake, audit = patch_both(monkeypatch, "ok", 7, RetentionResult("ok", 3))
    assert main(["--dry-run"], load=load) == 0
    assert fake.calls == [True] and audit.calls == [True]
    assert "audit retention ok: would delete 3" in capsys.readouterr().out


def test_conversation_line_is_unchanged(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    patch_both(monkeypatch, "skipped", 0)
    main([], load=load)
    assert capsys.readouterr().out.splitlines()[0] == "retention skipped: deleted 0"
