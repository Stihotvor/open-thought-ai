"""Regenerate the device token (T5): atomic hash and audit, plaintext once, guards (fakes)."""

import hashlib
import logging
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from web_auth_support import HASH

from ota_server import gateway
from ota_server.config import Settings
from ota_server.db.settings import DbSettings
from ota_server.hub.token_holder import TokenHolder
from ota_server.main import create_app
from ota_server.web import page_data, writes
from ota_server.web.auth_audit import AuditWriter
from ota_server.web.auth_deps import require_session
from ota_server.web.auth_sessions import Session

OLD_HASH = "a" * 64
ORIGIN = {"Origin": "http://testserver"}
TOKEN = re.compile(r"<code>([A-Za-z0-9_-]{43})</code>")


class Result:
    rowcount = 1


class FakeDb:
    """The settings hash and the audit table, committed or rolled back together."""

    def __init__(self) -> None:
        self.token_hash = OLD_HASH
        self.audit: list[dict[str, Any]] = []
        self.sql: list[str] = []
        self.pending: str | None = None
        self.pending_audit: list[dict[str, Any]] = []
        self.fail_audit = False

    def execute(self, statement: Any, params: Any = None) -> Result:
        sql = str(statement)
        self.sql.append(sql)
        if sql.startswith("UPDATE"):
            self.pending = dict(params)["h"]
        elif "INSERT INTO admin_audit" in sql:
            if self.fail_audit:
                raise RuntimeError("audit down")
            self.pending_audit.append(dict(params))
        return Result()

    def commit(self) -> None:
        self.token_hash = self.pending or self.token_hash
        self.audit += self.pending_audit
        self.rollback()

    def rollback(self) -> None:
        self.pending = None
        self.pending_audit = []

    def close(self) -> None:
        pass


class Env:
    def __init__(self, app: FastAPI, client: TestClient, db: FakeDb, holder: TokenHolder) -> None:
        self.app, self.client, self.db, self.holder = app, client, db, holder
        self.reauth_at = app.state.auth.clock()

    def session(self, reauth_at: float) -> None:
        self.app.dependency_overrides[require_session] = lambda: Session(
            "sid", "test-csrf", 0.0, 0.0, reauth_at
        )

    def post(self, csrf: bool = True) -> Any:
        return self.client.post(
            "/device/token", data={"csrf": "test-csrf"} if csrf else {}, headers=ORIGIN
        )


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Env:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OTA_DEVICE_ID", "test")
    monkeypatch.setenv("OTA_DEVICE_TOKEN_SHA256", OLD_HASH)
    monkeypatch.setenv("OTA_WEB_ENABLED", "true")
    monkeypatch.setenv("OTA_ADMIN_PASSWORD_HASH", HASH)
    monkeypatch.delenv("OTA_DATABASE_URL", raising=False)
    db = FakeDb()
    settings = DbSettings(device_id="test", database_url=SecretStr("postgresql://u:pw@h/d"))
    monkeypatch.setattr(writes, "db_settings", lambda: settings)
    monkeypatch.setattr(writes, "open_write", lambda _s: db)
    app: FastAPI = create_app(Settings())  # type: ignore[call-arg]
    app.state.auth.audit = AuditWriter(lambda _s: db, settings)  # type: ignore[arg-type,return-value]
    holder = TokenHolder(OLD_HASH)
    app.state.token_holder = holder
    app.dependency_overrides[page_data.db_settings] = lambda: settings
    monkeypatch.setattr(gateway, "slot", gateway.SessionSlot())
    client = TestClient(app, client=("127.0.0.1", 5000), follow_redirects=False)
    state = Env(app, client, db, holder)
    state.session(state.reauth_at)
    return state


def test_regenerate_shows_plaintext_once(env: Env) -> None:
    response = env.post()
    assert response.status_code == 200
    tokens = TOKEN.findall(response.text)
    assert len(tokens) == 1
    assert response.text.count(tokens[0]) == 1
    assert env.db.token_hash == hashlib.sha256(tokens[0].encode()).hexdigest()
    assert env.holder.value() == env.db.token_hash
    assert [row["event"] for row in env.db.audit] == ["token_regenerated"]
    assert "<script" not in response.text and "location" not in response.headers


def test_get_page_has_form_and_no_token(env: Env) -> None:
    response = env.client.get("/device")
    assert response.status_code == 200
    assert '<form method="post" action="/device/token">' in response.text
    assert '<input type="hidden" name="csrf" value="' in response.text
    assert TOKEN.search(response.text) is None


def test_hash_and_audit_in_one_transaction(env: Env) -> None:
    env.db.fail_audit = True
    response = env.post()
    assert response.status_code == 503
    assert env.db.token_hash == OLD_HASH and env.db.audit == []
    assert env.holder.value() == OLD_HASH


def test_update_leaves_updated_at_alone(env: Env) -> None:
    env.post()
    update = next(s for s in env.db.sql if s.startswith("UPDATE"))
    assert "device_token_changed_at" in update and "updated_at" not in update.replace(
        "device_token_changed_at", ""
    )


def test_plaintext_not_logged_or_stored(env: Env, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        response = env.post()
    plain = TOKEN.findall(response.text)[0]
    assert plain not in caplog.text
    assert plain not in str(env.db.audit) and plain not in env.db.token_hash
    assert plain not in str(env.db.sql)
    assert env.db.audit[0]["detail"] in ("null", "{}", "")


def test_live_socket_closed_after_commit(env: Env) -> None:
    sockets: list[int] = []

    class Socket:
        async def close(self, code: int) -> None:
            sockets.append(code)

    gateway.slot.ws = Socket()  # type: ignore[assignment]
    env.post()
    assert sockets == [1000]


def test_socket_kept_when_write_fails(env: Env) -> None:
    sockets: list[int] = []

    class Socket:
        async def close(self, code: int) -> None:
            sockets.append(code)

    gateway.slot.ws = Socket()  # type: ignore[assignment]
    env.db.fail_audit = True
    env.post()
    assert sockets == []


def test_requires_reauth(env: Env) -> None:
    env.session(env.reauth_at - 1000)
    response = env.post()
    assert response.status_code == 303
    assert response.headers["location"].startswith("/reauth?next=%2Fdevice")
    assert env.db.token_hash == OLD_HASH and env.db.audit == []


def test_requires_csrf(env: Env) -> None:
    response = env.post(csrf=False)
    assert response.status_code == 403
    assert env.db.token_hash == OLD_HASH
    assert env.holder.value() == OLD_HASH


def test_503_without_database(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    empty = DbSettings(device_id="test", database_url=None)
    monkeypatch.setattr(writes, "db_settings", lambda: empty)
    assert env.post().status_code == 503
    assert env.holder.value() == OLD_HASH
