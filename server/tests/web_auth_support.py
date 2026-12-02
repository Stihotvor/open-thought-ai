"""Shared helpers of the admin login tests. Test values only."""

import re
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Connection

from ota_server.config import Settings, get_settings
from ota_server.db.settings import DbSettings
from ota_server.main import create_app
from ota_server.web.auth_audit import AuditWriter
from ota_server.web.auth_deps import require_session
from ota_server.web.auth_password import hash_password
from ota_server.web.auth_sessions import Session
from ota_server.web.auth_state import AuthState, build_auth_state

PASSWORD = "Tr0ub4dor-test-9"
WRONG = "wrong-pass-1"
HASH = hash_password(PASSWORD)
DIGEST = "0" * 64
ORIGIN = {"Origin": "http://testserver"}
TOKEN = re.compile(r'name="csrf" value="([^"]+)"')


class Clock:
    """A settable clock for the stores."""

    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def _no_connection(_settings: DbSettings) -> Connection:
    raise AssertionError("RecordingAudit never opens a database")


class RecordingAudit(AuditWriter):
    """Keeps events in a list instead of writing them."""

    def __init__(self) -> None:
        super().__init__(_no_connection, DbSettings(device_id="test"))
        self.rows: list[tuple[str, str | None, dict[str, Any]]] = []

    def record(
        self, event: str, client_ip: str | None, detail: Mapping[str, str | int] | None = None
    ) -> None:
        self.rows.append((event, client_ip, dict(detail or {})))

    def events(self) -> list[str]:
        return [row[0] for row in self.rows]


def configure(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, secure: bool = False) -> None:
    """Environment of a web-enabled app with a known admin hash and no database."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OTA_DEVICE_ID", "test")
    monkeypatch.setenv("OTA_DEVICE_TOKEN_SHA256", DIGEST)
    monkeypatch.setenv("OTA_WEB_ENABLED", "true")
    monkeypatch.setenv("OTA_ADMIN_PASSWORD_HASH", HASH)
    monkeypatch.setenv("OTA_WEB_COOKIE_SECURE", "true" if secure else "false")
    monkeypatch.delenv("OTA_DATABASE_URL", raising=False)
    monkeypatch.delenv("OTA_MCP_SERVERS_FILE", raising=False)
    monkeypatch.delenv("OTA_WEB_ALLOWED_CLIENTS", raising=False)
    get_settings.cache_clear()


def load_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment


def make_app(clock: Callable[[], float] | None = None) -> tuple[FastAPI, AuthState, RecordingAudit]:
    """An app with a recording audit and, when given, a fake clock in every store."""
    settings = load_settings()
    app = create_app(settings)
    app.state.mcp_sources = []
    auth = build_auth_state(settings, clock) if clock else app.state.auth
    audit = RecordingAudit()
    auth.audit = audit
    app.state.auth = auth
    return app, auth, audit


def make_client(app: FastAPI, peer: str = "127.0.0.1") -> TestClient:
    return TestClient(app, client=(peer, 5000), follow_redirects=False)


def token_of(html: str) -> str:
    match = TOKEN.search(html)
    assert match is not None, "no csrf field in the page"
    return match.group(1)


def login(client: TestClient, password: str = PASSWORD, **headers: str) -> Any:
    token = token_of(client.get("/login").text)
    return client.post(
        "/login", data={"password": password, "csrf": token}, headers={**ORIGIN, **headers}
    )


def bypass_session(app: FastAPI) -> None:
    """For the page tests that are not about login: every request has a session."""
    session = Session("test-sid", "test-csrf", 0.0, 0.0, 0.0)
    app.dependency_overrides[require_session] = lambda: session


def get_cookie(client: TestClient, name: str) -> str | None:
    """The last cookie of that name in the jar (the jar may hold one per domain)."""
    values = [c.value for c in client.cookies.jar if c.name == name]
    return values[-1] if values else None


def set_cookie(client: TestClient, name: str, value: str) -> None:
    client.cookies.delete(name)
    client.cookies.set(name, value)
