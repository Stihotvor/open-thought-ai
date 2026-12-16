"""Delete stale tools (T6): server-side age check, live check, atomic audit, guards (fakes)."""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from web_auth_support import HASH

from ota_server.config import Settings
from ota_server.db.settings import DbSettings
from ota_server.hub.types import ToolSpec
from ota_server.main import create_app
from ota_server.web import page_data, queries, writes
from ota_server.web.auth_audit import AuditWriter
from ota_server.web.auth_deps import require_session
from ota_server.web.auth_sessions import Session

STALE_ID = "11111111-1111-1111-1111-111111111111"
RECENT_ID = "22222222-2222-2222-2222-222222222222"
LIVE_ID = "33333333-3333-3333-3333-333333333333"
ORIGIN = {"Origin": "http://testserver"}


class Result:
    def __init__(self, rows: list[Any]) -> None:
        self.rows = rows

    def first(self) -> Any:
        return self.rows[0] if self.rows else None

    def mappings(self) -> "Result":
        return self


class FakeDb:
    """tool rows {id: (server, name, age_days)} and an audit table with commit and rollback."""

    def __init__(self) -> None:
        self.tools = {
            STALE_ID: ("srv", "old", 31),
            RECENT_ID: ("srv", "new", 5),
            LIVE_ID: ("srv", "live", 40),
        }
        self.audit: list[dict[str, Any]] = []
        self.pending_delete: list[str] = []
        self.pending_audit: list[dict[str, Any]] = []
        self.fail_audit = False
        self.sql: list[str] = []

    def execute(self, statement: Any, params: Any = None) -> Result:
        sql = str(statement)
        self.sql.append(sql)
        if sql.startswith("DELETE"):
            return self._delete(dict(params)["id"])
        if sql.startswith("SELECT s.name"):
            row = self.tools.get(dict(params)["id"])
            return Result([{"server": row[0], "name": row[1]}] if row else [])
        if "INSERT INTO admin_audit" in sql:
            if self.fail_audit:
                raise RuntimeError("audit down")
            self.pending_audit.append(dict(params))
        return Result([])

    def _delete(self, tool_id: str) -> Result:
        row = self.tools.get(tool_id)
        if row is None or row[2] < queries.STALE_DAYS:
            return Result([])
        self.pending_delete.append(tool_id)
        return Result([(tool_id,)])

    def commit(self) -> None:
        for tool_id in self.pending_delete:
            self.tools.pop(tool_id)
        self.audit += self.pending_audit
        self.rollback()

    def rollback(self) -> None:
        self.pending_delete = []
        self.pending_audit = []

    def close(self) -> None:
        pass


class Source:
    name = "srv"

    def specs(self) -> list[ToolSpec]:
        return [ToolSpec("srv", "live", "", {}, False)]


class Env:
    def __init__(self, app: FastAPI, client: TestClient, db: FakeDb) -> None:
        self.app, self.client, self.db = app, client, db
        self.reauth_at = app.state.auth.clock()

    def session(self, reauth_at: float) -> None:
        self.app.dependency_overrides[require_session] = lambda: Session(
            "sid", "test-csrf", 0.0, 0.0, reauth_at
        )

    def post(self, tool_id: str, csrf: bool = True, **extra: str) -> Any:
        data = {"csrf": "test-csrf", **extra} if csrf else dict(extra)
        return self.client.post(f"/tools/{tool_id}/delete", data=data, headers=ORIGIN)


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Env:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OTA_DEVICE_ID", "test")
    monkeypatch.setenv("OTA_DEVICE_TOKEN_SHA256", "a" * 64)
    monkeypatch.setenv("OTA_WEB_ENABLED", "true")
    monkeypatch.setenv("OTA_ADMIN_PASSWORD_HASH", HASH)
    monkeypatch.delenv("OTA_DATABASE_URL", raising=False)
    db = FakeDb()
    settings = DbSettings(device_id="test", database_url=SecretStr("postgresql://u:pw@h/d"))
    monkeypatch.setattr(writes, "db_settings", lambda: settings)
    monkeypatch.setattr(writes, "open_write", lambda _s: db)
    app: FastAPI = create_app(Settings())  # type: ignore[call-arg]
    app.state.auth.audit = AuditWriter(lambda _s: db, settings)  # type: ignore[arg-type,return-value]
    app.state.mcp_sources = [Source()]
    app.dependency_overrides[page_data.db_settings] = lambda: settings
    client = TestClient(app, client=("127.0.0.1", 5000), follow_redirects=False)
    state = Env(app, client, db)
    state.session(state.reauth_at)
    return state


def test_delete_stale_tool_redirects_and_audits(env: Env) -> None:
    response = env.post(STALE_ID)
    assert response.status_code == 303
    assert response.headers["location"] == "/tools"
    assert STALE_ID not in env.db.tools
    assert [(r["event"], r["detail"]) for r in env.db.audit] == [
        ("tool_deleted", f'{{"tool_id": "{STALE_ID}"}}')
    ]


def test_recent_tool_refused_404(env: Env) -> None:
    # decision amendment 3 overrides the spec: no row deleted gives 404, no audit row
    response = env.post(RECENT_ID)
    assert response.status_code == 404
    assert RECENT_ID in env.db.tools and env.db.audit == []


def test_unknown_id_404_and_bad_id_422(env: Env) -> None:
    assert env.post("44444444-4444-4444-4444-444444444444").status_code == 404
    assert env.post("abc").status_code == 422
    assert env.db.audit == []


def test_live_tool_refused_409(env: Env) -> None:
    response = env.post(LIVE_ID)
    assert response.status_code == 409
    assert LIVE_ID in env.db.tools and env.db.audit == []


def test_requires_reauth(env: Env) -> None:
    env.session(env.reauth_at - 1000)
    response = env.post(STALE_ID)
    assert response.status_code == 303
    assert response.headers["location"].startswith("/reauth")
    assert STALE_ID in env.db.tools and env.db.audit == []


def test_requires_csrf(env: Env) -> None:
    assert env.post(STALE_ID, csrf=False).status_code == 403
    assert STALE_ID in env.db.tools


def test_extra_form_fields_ignored(env: Env) -> None:
    response = env.post(RECENT_ID, stale="true", seen_at="2000-01-01", age="99")
    assert response.status_code == 404
    assert RECENT_ID in env.db.tools and env.db.audit == []


def test_audit_failure_keeps_tool(env: Env) -> None:
    env.db.fail_audit = True
    assert env.post(STALE_ID).status_code == 503
    assert STALE_ID in env.db.tools and env.db.audit == []


def test_only_stale_rows_have_form(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [
        {"id": STALE_ID, "server": "srv", "name": "old", "confirm": True, "stale": True},
        {"id": RECENT_ID, "server": "srv", "name": "new", "confirm": True, "stale": False},
    ]
    monkeypatch.setattr(queries, "stored_tools", lambda _c: rows)

    @contextmanager
    def opener(_settings: DbSettings) -> Iterator[None]:
        yield None

    env.app.dependency_overrides[page_data.conn_factory] = lambda: opener
    body = env.client.get("/tools").text
    assert re.findall(r'action="(/tools/[^"]+/delete)"', body) == [f"/tools/{STALE_ID}/delete"]
    assert body.count('<input type="hidden" name="csrf" value=') == 1  # the one stale row
    assert "<script" not in body
