"""Restore check (backup-restore T5): guard, command, drop, compare, Qdrant URL, no secrets."""

import logging
import re
import subprocess
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy.engine import make_url

from ota_server.db import restore_check
from ota_server.db.backup_settings import BackupSettings
from ota_server.db.restore_check import RestoreError, run_qdrant_check, run_restore_check

PW = "admin-pw-marker-3301"
SRC_PW = "src-pw-marker-4412"
QDRANT_KEY = "qdrant-key-marker-5523"
ADMIN_URL = f"postgresql+psycopg://admin:{PW}@scratch.example:5432/postgres"
SOURCE_URL = f"postgresql+psycopg://app:{SRC_PW}@prod.example:5432/otadb"


def _state() -> dict[str, Any]:
    return {
        "counts": {
            "conversation": 3,
            "turn": 9,
            "settings": 1,
            "mcp_server": 1,
            "tool": 2,
            "alembic_version": 1,
        },
        "constraints": [("turn", "pk_turn", "PRIMARY KEY (id)")],
        "indexes": [("turn", "ix_turn", "CREATE INDEX ix_turn ON turn (id)")],
        "identity": "a",
        "last_value": 9,
        "max_turn": 9,
    }


class Cursor:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self.rows = rows

    def fetchall(self) -> list[tuple[Any, ...]]:
        return self.rows

    def fetchone(self) -> tuple[Any, ...] | None:
        return self.rows[0] if self.rows else None


class FakeServer:
    """Fake connect. Each connection acts on the database named in its URL."""

    def __init__(self, marker: bool = True, existing: tuple[str, ...] = ()) -> None:
        self.databases: set[str] = {"postgres", *existing}
        if marker:
            self.databases.add("ota_scratch_allowed")
        self.states: dict[str, dict[str, Any]] = {"otadb": _state()}
        self.statements: list[str] = []
        self.current = ""

    @contextmanager
    def connect(self, url: SecretStr, *, autocommit: bool = False) -> Iterator["FakeServer"]:
        self.current = make_url(url.get_secret_value()).database or ""
        yield self

    def execute(self, query: str, params: tuple[Any, ...] = ()) -> Cursor:
        self.statements.append(query)
        return self._dispatch(query, params)

    def _dispatch(self, query: str, params: tuple[Any, ...]) -> Cursor:
        state = self.states.get(self.current, {})
        if "FROM pg_database" in query:
            return Cursor([(1,)] if params[0] in self.databases else [])
        if query.startswith("CREATE DATABASE"):
            self.databases.add(self._quoted(query))
            return Cursor([])
        if query.startswith("DROP DATABASE"):
            self.databases.discard(self._quoted(query))
            return Cursor([])
        if "INSERT INTO" in query:
            return Cursor([(state["last_value"] + 1,)] if "turn" in query else [("cid",)])
        if "max(id)" in query:
            return Cursor([(state["max_turn"],)])
        if "count(*)" in query:
            table = re.search(r'\."(\w+)"', query).group(1)  # type: ignore[union-attr]
            return Cursor([(state["counts"][table],)])
        return Cursor(self._catalog(query, state))

    @staticmethod
    def _quoted(query: str) -> str:
        return re.search(r'"(.+?)"', query).group(1)  # type: ignore[union-attr]

    @staticmethod
    def _catalog(query: str, state: dict[str, Any]) -> list[tuple[Any, ...]]:
        if "pg_constraint" in query:
            return list(state["constraints"])
        if "pg_indexes" in query:
            return list(state["indexes"])
        if "attidentity" in query:
            return [(state["identity"],)]
        return [(state["last_value"],)]  # pg_sequences


class FakeRunner:
    def __init__(self, server: FakeServer, rc: int = 0, tweak: Callable[..., Any] | None = None):
        self.server = server
        self.rc = rc
        self.tweak = tweak
        self.calls: list[tuple[list[str], dict[str, Any]]] = []

    def __call__(self, argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        self.calls.append((list(argv), kwargs))
        state = _state()
        if self.tweak:
            self.tweak(state)
        self.server.states[kwargs["env"]["PGDATABASE"]] = state
        return subprocess.CompletedProcess(argv, self.rc, b"", f"boom {PW}".encode())


@pytest.fixture
def dump(tmp_path: Path) -> Path:
    path = tmp_path / "ota_kitchen.nightly.dump"
    path.write_bytes(b"PGDMP")
    return path


@pytest.fixture
def archive(tmp_path: Path) -> Path:
    path = tmp_path / "c--s.archive"
    path.write_bytes(b"data")
    return path


def _settings(monkeypatch: pytest.MonkeyPatch, **env: str | None) -> BackupSettings:
    values: dict[str, str | None] = {
        "OTA_DEVICE_ID": "kitchen",
        "OTA_DATABASE_URL": SOURCE_URL,
        "OTA_SCRATCH_ADMIN_URL": ADMIN_URL,
        "OTA_TEST_QDRANT_URL": "http://test-qdrant.example:6333",
        "OTA_QDRANT_URL": "http://prod-qdrant.example:6333",
        "OTA_QDRANT_API_KEY": QDRANT_KEY,
        **env,
    }
    for key, value in values.items():
        if value is None:
            monkeypatch.delenv(key, raising=False)
        else:
            monkeypatch.setenv(key, value)
    return BackupSettings()  # type: ignore[call-arg]


def _run(server: FakeServer, settings: BackupSettings, dump: Path, runner: FakeRunner) -> Any:
    return run_restore_check(settings, dump, connect=server.connect, runner=runner)


# --- Guard refusals -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("env", "marker"),
    [
        ({"OTA_SCRATCH_ADMIN_URL": None}, True),
        ({"OTA_SCRATCH_ADMIN_URL": "postgresql://a:x@prod.example:5432/postgres"}, True),
        ({}, False),
    ],
    ids=["missing", "production", "no-marker"],
)
def test_guard_refuses(
    monkeypatch: pytest.MonkeyPatch, dump: Path, env: dict[str, str | None], marker: bool
) -> None:
    server = FakeServer(marker=marker)
    runner = FakeRunner(server)
    with pytest.raises(RestoreError) as info:
        _run(server, _settings(monkeypatch, **env), dump, runner)
    assert str(info.value) in restore_check.REFUSALS
    assert runner.calls == []
    assert not any(s.startswith("CREATE") for s in server.statements)


def test_guard_refuses_existing_target(monkeypatch: pytest.MonkeyPatch, dump: Path) -> None:
    server = FakeServer(existing=("ota_scratch_taken",))
    runner = FakeRunner(server)
    monkeypatch.setattr(restore_check, "scratch_database_name", lambda: "ota_scratch_taken")
    with pytest.raises(RestoreError) as info:
        _run(server, _settings(monkeypatch), dump, runner)
    assert str(info.value) == restore_check.MSG_EXISTS
    assert runner.calls == []
    assert "ota_scratch_taken" in server.databases  # not dropped


def test_guard_refuses_missing_dump(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    server = FakeServer()
    runner = FakeRunner(server)
    with pytest.raises(RestoreError) as info:
        _run(server, _settings(monkeypatch), tmp_path / "none.dump", runner)
    assert str(info.value) in restore_check.REFUSALS
    assert runner.calls == []


# --- Restore command ------------------------------------------------------------------------


def test_restore_command(monkeypatch: pytest.MonkeyPatch, dump: Path) -> None:
    server = FakeServer()
    runner = FakeRunner(server)
    _run(server, _settings(monkeypatch), dump, runner)
    created = [s for s in server.statements if s.startswith("CREATE DATABASE")]
    assert len(created) == 1
    assert re.fullmatch(r'CREATE DATABASE "ota_scratch_[0-9a-f]{16}"', created[0])
    argv, kwargs = runner.calls[0]
    assert argv[0] == "pg_restore"
    assert {"--no-owner", "--no-acl", "--exit-on-error"} <= set(argv)
    assert "--clean" not in argv
    assert "--create" not in argv
    assert argv[-1] == str(dump)
    assert kwargs["env"]["PGDATABASE"] in created[0]
    assert kwargs["env"]["PGHOST"] == "scratch.example"
    assert PW not in " ".join(argv)


# --- Drop only own database -----------------------------------------------------------------


def test_drops_only_own_database(monkeypatch: pytest.MonkeyPatch, dump: Path) -> None:
    server = FakeServer(existing=("ota_scratch_other",))
    _run(server, _settings(monkeypatch), dump, FakeRunner(server))
    drops = [s for s in server.statements if s.startswith("DROP DATABASE")]
    assert len(drops) == 1
    assert "ota_scratch_other" not in drops[0]
    assert server.databases == {"postgres", "ota_scratch_allowed", "ota_scratch_other"}


def test_drops_on_failure(monkeypatch: pytest.MonkeyPatch, dump: Path) -> None:
    server = FakeServer()
    with pytest.raises(RestoreError) as info:
        _run(server, _settings(monkeypatch), dump, FakeRunner(server, rc=1))
    assert str(info.value) == restore_check.MSG_RESTORE
    assert len([s for s in server.statements if s.startswith("DROP DATABASE")]) == 1
    assert server.databases == {"postgres", "ota_scratch_allowed"}


def test_never_drops_foreign_name(monkeypatch: pytest.MonkeyPatch, dump: Path) -> None:
    server = FakeServer()
    monkeypatch.setattr(restore_check, "scratch_database_name", lambda: "production")
    with pytest.raises(RestoreError):
        _run(server, _settings(monkeypatch), dump, FakeRunner(server))
    assert not any(s.startswith(("CREATE", "DROP")) for s in server.statements)


# --- Compare --------------------------------------------------------------------------------


def test_compare_ok_returns_counts(monkeypatch: pytest.MonkeyPatch, dump: Path) -> None:
    server = FakeServer()
    counts = _run(server, _settings(monkeypatch), dump, FakeRunner(server))
    assert counts["turn"] == 9
    assert counts["alembic_version"] == 1


def test_compare_mismatch_shows_count_diff(monkeypatch: pytest.MonkeyPatch, dump: Path) -> None:
    server = FakeServer()
    runner = FakeRunner(server, tweak=lambda s: s["counts"].update(turn=8))
    with pytest.raises(RestoreError) as info:
        _run(server, _settings(monkeypatch), dump, runner)
    assert "turn: source 9, restored 8" in str(info.value)


@pytest.mark.parametrize(
    "tweak",
    [
        lambda s: s.update(constraints=[]),
        lambda s: s.update(indexes=[]),
        lambda s: s.update(identity=""),
        lambda s: s.update(last_value=1),
    ],
    ids=["constraints", "indexes", "identity", "sequence"],
)
def test_compare_catalog_mismatch(
    monkeypatch: pytest.MonkeyPatch, dump: Path, tweak: Callable[..., Any]
) -> None:
    server = FakeServer()
    with pytest.raises(RestoreError):
        _run(server, _settings(monkeypatch), dump, FakeRunner(server, tweak=tweak))


def test_new_turn_id_must_continue(monkeypatch: pytest.MonkeyPatch, dump: Path) -> None:
    server = FakeServer()
    server.states["otadb"]["max_turn"] = 20  # restored sequence would hand out 10
    runner = FakeRunner(server)
    with pytest.raises(RestoreError) as info:
        _run(server, _settings(monkeypatch), dump, runner)
    assert str(info.value) == restore_check.MSG_SEQUENCE


# --- Qdrant URL choice ----------------------------------------------------------------------


def _transport(seen: list[httpx.Request], count: int = 4) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/points/count"):
            return httpx.Response(200, json={"result": {"count": count}})
        return httpx.Response(200, json={"result": True})

    return httpx.MockTransport(handler)


def test_qdrant_uses_only_test_url(monkeypatch: pytest.MonkeyPatch, archive: Path) -> None:
    seen: list[httpx.Request] = []
    count = run_qdrant_check(_settings(monkeypatch), archive, 4, transport=_transport(seen))
    assert count == 4
    assert seen
    assert {r.url.host for r in seen} == {"test-qdrant.example"}
    assert all("api-key" not in r.headers for r in seen)
    assert any(r.method == "DELETE" and "ota_scratch_" in r.url.path for r in seen)


def test_qdrant_count_mismatch(monkeypatch: pytest.MonkeyPatch, archive: Path) -> None:
    with pytest.raises(RestoreError) as info:
        run_qdrant_check(_settings(monkeypatch), archive, 5, transport=_transport([], 4))
    assert "source 5, restored 4" in str(info.value)


@pytest.mark.parametrize(
    "env",
    [{"OTA_TEST_QDRANT_URL": None}, {"OTA_TEST_QDRANT_URL": "http://prod-qdrant.example:6333"}],
    ids=["missing", "same-as-production"],
)
def test_qdrant_refuses_bad_url(
    monkeypatch: pytest.MonkeyPatch, archive: Path, env: dict[str, str | None]
) -> None:
    seen: list[httpx.Request] = []
    with pytest.raises(RestoreError) as info:
        run_qdrant_check(_settings(monkeypatch, **env), archive, 4, transport=_transport(seen))
    assert str(info.value) == restore_check.MSG_QDRANT_URL
    assert seen == []


def test_qdrant_failure_is_fixed_message(monkeypatch: pytest.MonkeyPatch, archive: Path) -> None:
    transport = httpx.MockTransport(lambda r: httpx.Response(500, text=QDRANT_KEY))
    with pytest.raises(RestoreError) as info:
        run_qdrant_check(_settings(monkeypatch), archive, 4, transport=transport)
    assert QDRANT_KEY not in repr(info.value)
    assert info.value.__cause__ is None


# --- No secrets -----------------------------------------------------------------------------


def test_no_secrets_anywhere(
    monkeypatch: pytest.MonkeyPatch, dump: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    server = FakeServer()
    settings = _settings(monkeypatch)
    runner = FakeRunner(server, rc=1)
    with pytest.raises(RestoreError) as info:
        _run(server, settings, dump, runner)
    seen = " ".join([caplog.text, repr(info.value), str(info.value), repr(settings), str(settings)])
    for marker in (PW, SRC_PW, QDRANT_KEY):
        assert marker not in seen
        assert marker not in " ".join(runner.calls[0][0])
    assert info.value.__cause__ is None


def test_connect_failure_is_fixed(monkeypatch: pytest.MonkeyPatch, dump: Path) -> None:
    def boom(url: SecretStr, *, autocommit: bool = False) -> Any:
        raise OSError(f"cannot reach {url.get_secret_value()}")

    with pytest.raises(RestoreError) as info:
        run_restore_check(
            _settings(monkeypatch), dump, connect=boom, runner=FakeRunner(FakeServer())
        )
    assert PW not in repr(info.value)
    assert info.value.__cause__ is None
