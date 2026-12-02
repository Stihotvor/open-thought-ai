"""Web pages T1: the guarded, off-by-default shell (guard, headers, mount, proxy headers)."""

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from web_auth_support import HASH, bypass_session

from ota_server.config import Settings
from ota_server.main import create_app
from ota_server.web.guard import admin_guard

DIGEST = "0" * 64
CSP = (
    "default-src 'none'; style-src 'self'; img-src 'self'; form-action 'self'; "
    "frame-ancestors 'none'; base-uri 'none'"
)
SERVER_DIR = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def required(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The required fields, and an empty working directory so no env file is read."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OTA_DEVICE_ID", "test")
    monkeypatch.setenv("OTA_DEVICE_TOKEN_SHA256", DIGEST)
    monkeypatch.delenv("OTA_WEB_ENABLED", raising=False)
    monkeypatch.delenv("OTA_WEB_ALLOWED_CLIENTS", raising=False)


def load() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment


class WithPeer:
    """ASGI wrapper that sets the peer address the guard sees (None means no client)."""

    def __init__(self, app: FastAPI, peer: str | None) -> None:
        self.app = app
        self.peer = peer

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] in ("http", "websocket"):
            scope = {**scope, "client": None if self.peer is None else (self.peer, 5000)}
        await self.app(scope, receive, send)


def enabled_app(monkeypatch: pytest.MonkeyPatch, clients: str | None = None) -> FastAPI:
    monkeypatch.setenv("OTA_WEB_ENABLED", "true")
    monkeypatch.setenv("OTA_ADMIN_PASSWORD_HASH", HASH)
    if clients is not None:
        monkeypatch.setenv("OTA_WEB_ALLOWED_CLIENTS", clients)
    app = create_app(load())
    bypass_session(app)  # these tests are about the guard, not the login
    return app


def client_for(app: FastAPI, peer: str | None) -> TestClient:
    return TestClient(WithPeer(app, peer), raise_server_exceptions=False)


def web_paths(app: FastAPI) -> dict[str, list[str]]:
    """Method list per web path (all but /healthz), from the OpenAPI document."""
    paths: dict[str, dict[str, Any]] = app.openapi()["paths"]
    return {p: list(m) for p, m in paths.items() if p != "/healthz"}


def unguarded(app: FastAPI) -> list[str]:
    """Paths of web routes that do not depend on admin_guard (M6).

    admin_guard is replaced by a dependency that answers 418: a route that still answers
    something else does not run the guard."""

    def refuse() -> None:
        raise HTTPException(status_code=418)

    app.dependency_overrides[admin_guard] = refuse
    client = client_for(app, "127.0.0.1")
    found = [
        path
        for path, methods in web_paths(app).items()
        for method in methods
        if client.request(method, path.replace("{", "").replace("}", "")).status_code != 418
    ]
    del app.dependency_overrides[admin_guard]
    return found


def test_guard_table(monkeypatch: pytest.MonkeyPatch) -> None:
    app = enabled_app(monkeypatch)
    assert client_for(app, "127.0.0.1").get("/").status_code == 200
    assert client_for(app, "::1").get("/").status_code == 200
    assert client_for(app, "192.168.1.5").get("/").status_code == 404
    assert client_for(app, None).get("/").status_code == 404


def test_forged_forwarded_header(monkeypatch: pytest.MonkeyPatch) -> None:
    app = enabled_app(monkeypatch)
    response = client_for(app, "192.168.1.5").get("/", headers={"X-Forwarded-For": "127.0.0.1"})
    assert response.status_code == 404


def test_custom_allowlist(monkeypatch: pytest.MonkeyPatch) -> None:
    app = enabled_app(monkeypatch, "127.0.0.1,172.18.0.1")
    assert client_for(app, "172.18.0.1").get("/").status_code == 200
    assert client_for(app, "::1").get("/").status_code == 404


def test_bad_ip_in_allowlist(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTA_WEB_ALLOWED_CLIENTS", "127.0.0.1,not-an-ip")
    with pytest.raises(ValidationError):
        load()


def test_security_headers_on_every_web_response(monkeypatch: pytest.MonkeyPatch) -> None:
    app = enabled_app(monkeypatch)

    def boom() -> None:
        raise RuntimeError("boom")

    app.add_api_route("/tools/boom", boom)
    client = client_for(app, "127.0.0.1")
    for path, status in (("/", 200), ("/static/no-such", 404), ("/tools/boom", 500)):
        response = client.get(path)
        assert response.status_code == status
        assert response.headers["content-security-policy"] == CSP
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert response.headers["cache-control"] == "no-store"


def test_healthz_has_no_web_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    app = enabled_app(monkeypatch)
    response = client_for(app, "127.0.0.1").get("/healthz")
    assert response.status_code == 200
    assert "content-security-policy" not in response.headers
    assert "cache-control" not in response.headers


def test_every_stub_page_is_guarded_and_served(monkeypatch: pytest.MonkeyPatch) -> None:
    app = enabled_app(monkeypatch)
    paths = set(web_paths(app))
    assert {"/", "/mcp", "/tools", "/settings", "/history"} <= paths
    assert unguarded(app) == []
    assert client_for(app, "127.0.0.1").get("/static/app.css").status_code == 200


def test_web_disabled() -> None:
    app = create_app(load())
    assert web_paths(app) == {}
    assert not any(getattr(r, "path", "") == "/static" for r in app.routes)
    assert TestClient(app).get("/healthz").status_code == 200
    assert TestClient(app).get("/").status_code == 404


def test_route_without_guard_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    app = enabled_app(monkeypatch)
    app.add_api_route("/rogue", lambda: "x")
    assert unguarded(app) == ["/rogue"]


def test_bad_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTA_WEB_ENABLED", "maybe")
    with pytest.raises(ValidationError):
        load()


def test_proxy_headers_off() -> None:
    cmd = next(
        line
        for line in (SERVER_DIR / "Dockerfile").read_text().splitlines()
        if line.startswith("CMD")
    )
    assert '"--no-proxy-headers"' in cmd
