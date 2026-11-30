"""Backup core (backup-restore T3): command, env, version check, atomic write, prune, modes."""

import logging
import os
import re
import stat
import subprocess
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from ota_server.db import backup
from ota_server.db.backup import BackupError, dump_schema, prune

MARKER = "pw-marker-5519"
URL = f"postgresql+psycopg://appuser:{MARKER}@db.example:5433/otadb?sslmode=require"
SERVER_V16 = 160004


class FakeRunner:
    """Stands in for subprocess.run. Records calls; writes the dump into the stdout file."""

    def __init__(
        self, client_major: int = 17, dump_rc: int = 0, stderr: bytes = b"", half: bool = False
    ) -> None:
        self.client_major = client_major
        self.dump_rc = dump_rc
        self.stderr = stderr
        self.half = half
        self.calls: list[tuple[list[str], dict[str, Any]]] = []

    def __call__(self, argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        self.calls.append((list(argv), kwargs))
        if "--version" in argv:
            out = f"pg_dump (PostgreSQL) {self.client_major}.2\n".encode()
            return subprocess.CompletedProcess(argv, 0, out, b"")
        kwargs["stdout"].write(b"PGDMP-half" if self.half else b"PGDMP-data")
        kwargs["stdout"].flush()
        return subprocess.CompletedProcess(argv, self.dump_rc, b"", self.stderr)

    @property
    def dump_call(self) -> tuple[list[str], dict[str, Any]]:
        return next(c for c in self.calls if "--version" not in c[0])


def probe_ok(url: SecretStr, schema: str) -> tuple[int, int]:
    return SERVER_V16, 5


def run(
    tmp_path: Path,
    runner: FakeRunner,
    kind: str = "nightly",
    url: str = URL,
    keep: int = 7,
    probe: Any = probe_ok,
) -> Path:
    return dump_schema(
        SecretStr(url), "kitchen", tmp_path / "bk", kind, keep, runner=runner, probe=probe
    )


def test_command_and_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PGPASSWORD", raising=False)
    runner = FakeRunner()
    run(tmp_path, runner)
    argv, kwargs = runner.dump_call
    assert argv == ["pg_dump", "-n", "ota_kitchen", "-Fc", "--no-owner", "--no-acl"]
    env = kwargs["env"]
    assert env["PGHOST"] == "db.example"
    assert env["PGPORT"] == "5433"
    assert env["PGUSER"] == "appuser"
    assert env["PGDATABASE"] == "otadb"
    assert env["PGPASSWORD"] == MARKER
    assert env["PGSSLMODE"] == "require"
    assert "PGPASSWORD" not in os.environ
    assert not any(MARKER in part for call in runner.calls for part in call[0])


def test_no_sslmode_means_no_pgsslmode(tmp_path: Path) -> None:
    runner = FakeRunner()
    run(tmp_path, runner, url=f"postgresql://u:{MARKER}@h/db")
    env = runner.dump_call[1]["env"]
    assert "PGSSLMODE" not in env
    assert "PGPORT" not in env


@pytest.mark.parametrize("query", ["options=x", "sslmode=require&options=x", "sslrootcert=/x"])
def test_unknown_url_option_fails_before_any_dump(tmp_path: Path, query: str) -> None:
    runner = FakeRunner()
    with pytest.raises(BackupError) as info:
        run(tmp_path, runner, url=f"postgresql://u:{MARKER}@h/db?{query}")
    assert runner.calls == []
    assert str(info.value) == backup.MSG_URL_OPTION
    assert MARKER not in repr(info.value)


def test_unparsable_url_fails_with_fixed_message(tmp_path: Path) -> None:
    runner = FakeRunner()
    with pytest.raises(BackupError) as info:
        run(tmp_path, runner, url=f"not a url {MARKER}")
    assert str(info.value) == backup.MSG_URL_INVALID
    assert info.value.__cause__ is None
    assert runner.calls == []


def test_old_client_stops(tmp_path: Path) -> None:
    runner = FakeRunner(client_major=15)
    with pytest.raises(BackupError) as info:
        run(tmp_path, runner)
    assert str(info.value) == backup.MSG_OLD_CLIENT
    assert all("--version" in c[0] for c in runner.calls)


def test_newer_client_is_fine(tmp_path: Path) -> None:
    assert run(tmp_path, FakeRunner(client_major=17)).exists()


def test_unreadable_version_fails(tmp_path: Path) -> None:
    class Garbage(FakeRunner):
        def __call__(self, argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
            return subprocess.CompletedProcess(argv, 0, b"nonsense", b"")

    with pytest.raises(BackupError) as info:
        run(tmp_path, Garbage())
    assert str(info.value) == backup.MSG_VERSION


def test_missing_pg_dump_binary_fails(tmp_path: Path) -> None:
    def gone(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        raise FileNotFoundError(argv[0])

    with pytest.raises(BackupError) as info:
        dump_schema(
            SecretStr(URL), "kitchen", tmp_path / "bk", "nightly", 7, runner=gone, probe=probe_ok
        )
    assert str(info.value) == backup.MSG_VERSION
    assert info.value.__cause__ is None


@pytest.mark.parametrize("half", [True, False])
def test_failed_dump_leaves_no_file(tmp_path: Path, half: bool) -> None:
    runner = FakeRunner(dump_rc=1, stderr=b"pg_dump: error: boom\nsecond line", half=half)
    with pytest.raises(BackupError) as info:
        run(tmp_path, runner)
    assert str(info.value) == backup.MSG_DUMP_FAILED
    left = [p.name for p in (tmp_path / "bk").iterdir() if p.name != backup.LOCK_NAME]
    assert left == []


def test_runner_exception_leaves_no_file(tmp_path: Path) -> None:
    def boom(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        if "--version" in argv:
            return subprocess.CompletedProcess(argv, 0, b"pg_dump (PostgreSQL) 17.0\n", b"")
        kwargs["stdout"].write(b"x")
        raise OSError(MARKER)

    with pytest.raises(BackupError) as info:
        dump_schema(
            SecretStr(URL), "kitchen", tmp_path / "bk", "nightly", 7, runner=boom, probe=probe_ok
        )
    assert MARKER not in repr(info.value)
    assert [p.name for p in (tmp_path / "bk").iterdir() if p.name != backup.LOCK_NAME] == []


def test_failed_run_does_not_prune(tmp_path: Path) -> None:
    directory = tmp_path / "bk"
    directory.mkdir()
    old = directory / "ota_kitchen.nightly.20200101T000000000000Z.dump"
    old.write_bytes(b"x")
    with pytest.raises(BackupError):
        run(tmp_path, FakeRunner(dump_rc=1), keep=1)
    assert old.exists()


def make_files(directory: Path, kind: str, count: int) -> list[Path]:
    directory.mkdir(exist_ok=True)
    files = []
    for i in range(count):
        path = directory / f"ota_kitchen.{kind}.202001{i + 1:02d}T000000000000Z.dump"
        path.write_bytes(b"x")
        files.append(path)
    return files


def test_prune_keeps_newest_and_other_files(tmp_path: Path) -> None:
    files = make_files(tmp_path, "nightly", 10)
    others = [tmp_path / "notes.txt", tmp_path / "ota_kitchen.nightly.bad.dump"]
    for other in others:
        other.write_text("keep me")
    pre = make_files(tmp_path, "pre-migration", 4)
    prune(tmp_path, "nightly", 7)
    assert [p.exists() for p in files] == [False] * 3 + [True] * 7
    assert all(o.exists() for o in others)
    assert all(p.exists() for p in pre)


def test_prune_is_scoped_by_device(tmp_path: Path) -> None:
    mine = make_files(tmp_path, "nightly", 3)
    foreign = tmp_path / "ota_other.nightly.20190101T000000000000Z.dump"
    foreign.write_bytes(b"x")
    prune(tmp_path, "nightly", 1, device_id="kitchen")
    assert [p.exists() for p in mine] == [False, False, True]
    assert foreign.exists()


def test_prune_rejects_bad_kind_and_keep(tmp_path: Path) -> None:
    with pytest.raises(BackupError):
        prune(tmp_path, "weekly", 3)
    with pytest.raises(BackupError):
        prune(tmp_path, "nightly", 0)


def test_prune_on_missing_dir_is_a_noop(tmp_path: Path) -> None:
    prune(tmp_path / "nope", "nightly", 3)


def test_success_prunes_to_keep(tmp_path: Path) -> None:
    make_files(tmp_path / "bk", "nightly", 3)
    path = run(tmp_path, FakeRunner(), keep=2)
    names = sorted(p.name for p in (tmp_path / "bk").glob("*.dump"))
    assert len(names) == 2
    assert path.name in names


def test_final_name_and_content(tmp_path: Path) -> None:
    path = run(tmp_path, FakeRunner(), kind="pre-migration")
    assert re.fullmatch(r"ota_kitchen\.pre-migration\.\d{8}T\d{6}\d{6}Z\.dump", path.name)
    assert path.read_bytes() == b"PGDMP-data"


def test_modes_and_dir_created(tmp_path: Path) -> None:
    old_umask = os.umask(0o022)
    try:
        path = run(tmp_path, FakeRunner())
    finally:
        os.umask(old_umask)
    assert stat.S_IMODE((tmp_path / "bk").stat().st_mode) == 0o700
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


@pytest.mark.parametrize("count", [0])
def test_empty_or_missing_schema_raises(tmp_path: Path, count: int) -> None:
    runner = FakeRunner()
    with pytest.raises(BackupError) as info:
        run(tmp_path, runner, probe=lambda url, schema: (SERVER_V16, count))
    assert str(info.value) == backup.MSG_EMPTY
    assert all("--version" in c[0] for c in runner.calls)
    assert list((tmp_path / "bk").glob("*.dump")) == []


def test_probe_failure_has_fixed_message(tmp_path: Path) -> None:
    def broken(url: SecretStr, schema: str) -> tuple[int, int]:
        raise RuntimeError(f"cannot reach {MARKER}")

    with pytest.raises(BackupError) as info:
        run(tmp_path, FakeRunner(), probe=broken)
    assert str(info.value) == backup.MSG_PROBE
    assert info.value.__cause__ is None
    assert MARKER not in repr(info.value)


def test_invalid_kind_and_device(tmp_path: Path) -> None:
    with pytest.raises(BackupError):
        run(tmp_path, FakeRunner(), kind="weekly")
    with pytest.raises(ValueError):
        dump_schema(
            SecretStr(URL), "Bad Id", tmp_path, "nightly", 7, runner=FakeRunner(), probe=probe_ok
        )


def test_second_run_is_refused_while_locked(tmp_path: Path) -> None:
    import fcntl

    directory = tmp_path / "bk"
    directory.mkdir()
    with open(directory / backup.LOCK_NAME, "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        runner = FakeRunner()
        with pytest.raises(BackupError) as info:
            run(tmp_path, runner)
    assert str(info.value) == backup.MSG_LOCKED
    assert runner.calls == []


def test_no_secret_leaks(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    runner = FakeRunner()
    run(tmp_path, runner)
    failing = FakeRunner(dump_rc=2, stderr=b"pg_dump: error: connection failed\nline2")
    with pytest.raises(BackupError) as info:
        run(tmp_path, failing)
    assert MARKER not in caplog.text
    assert "exit code 2" in caplog.text
    assert "connection failed" in caplog.text
    assert "line2" not in caplog.text
    assert MARKER not in repr(info.value) + str(info.value)
    assert info.value.__cause__ is None
    assert info.value.__suppress_context__
    for fake in (runner, failing):
        assert not any(MARKER in part for call in fake.calls for part in call[0])
    assert MARKER not in repr(SecretStr(URL))


def test_default_probe_reads_version_and_table_count(monkeypatch: pytest.MonkeyPatch) -> None:
    class Result:
        def __init__(self, value: object) -> None:
            self.value = value

        def scalar_one(self) -> object:
            return self.value

    statements: list[str] = []

    class Conn:
        def __init__(self) -> None:
            self.values = iter(["160004", 5])

        def __enter__(self) -> "Conn":
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def execute(self, *args: object) -> Result:
            statements.append(str(args[0]))
            return Result(next(self.values))

    class Engine:
        def begin(self) -> Conn:
            return Conn()

        def dispose(self) -> None:
            return None

    engine_kwargs: dict[str, Any] = {}

    def make_engine(*args: object, **kwargs: Any) -> Engine:
        engine_kwargs.update(kwargs)
        return Engine()

    monkeypatch.setattr(backup, "create_engine", make_engine)
    assert backup._probe(SecretStr(URL), "ota_kitchen") == (160004, 5)
    options = engine_kwargs["connect_args"]["options"]
    assert "-c statement_timeout=30s" in options
    assert "-c idle_in_transaction_session_timeout=30s" in options
    assert not any("SET LOCAL" in statement for statement in statements)


def test_existing_dir_is_tightened_to_700(tmp_path: Path) -> None:
    directory = tmp_path / "bk"
    directory.mkdir()
    directory.chmod(0o755)
    run(tmp_path, FakeRunner())
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700


def test_dump_gets_timeout_and_connect_timeout(tmp_path: Path) -> None:
    runner = FakeRunner()
    run(tmp_path, runner)
    _, kwargs = runner.dump_call
    assert kwargs["timeout"] == backup.DUMP_TIMEOUT_SECONDS == 3600
    assert kwargs["env"]["PGCONNECT_TIMEOUT"] == "10"


def test_dump_timeout_removes_partial_and_does_not_prune(tmp_path: Path) -> None:
    directory = tmp_path / "bk"
    directory.mkdir()
    old = directory / "ota_kitchen.nightly.20200101T000000000000Z.dump"
    old.write_bytes(b"x")

    def slow(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        if "--version" in argv:
            return subprocess.CompletedProcess(argv, 0, b"pg_dump (PostgreSQL) 17.0\n", b"")
        kwargs["stdout"].write(b"partial")
        raise subprocess.TimeoutExpired(argv, kwargs["timeout"], output=MARKER.encode())

    with pytest.raises(BackupError) as info:
        dump_schema(SecretStr(URL), "kitchen", directory, "nightly", 1, runner=slow, probe=probe_ok)
    assert str(info.value) == backup.MSG_TIMEOUT
    assert info.value.__cause__ is None
    assert sorted(p.name for p in directory.iterdir()) == sorted([backup.LOCK_NAME, old.name])


def test_lock_file_open_error_is_fixed_message(tmp_path: Path) -> None:
    directory = tmp_path / "bk"
    directory.mkdir()
    (directory / backup.LOCK_NAME).mkdir()  # opening a directory read-write fails
    runner = FakeRunner()
    with pytest.raises(BackupError) as info:
        run(tmp_path, runner)
    assert str(info.value) == backup.MSG_LOCK_FILE
    assert runner.calls == []
