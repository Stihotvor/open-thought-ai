"""Admin login T4: route list, startup check, secrets, concurrency and headers."""

import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from argon2 import PasswordHasher
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import SecretStr
from web_auth_support import (
    HASH,
    ORIGIN,
    PASSWORD,
    WRONG,
    configure,
    get_cookie,
    load_settings,
    login,
    make_app,
    make_client,
    token_of,
)

from ota_server.db.settings import DbSettings
from ota_server.main import create_app
from ota_server.web.auth_audit import AuditWriter
from ota_server.web.auth_deps import require_session
from ota_server.web.guard import admin_guard
from ota_server.web.headers import is_web_path


@pytest.fixture(autouse=True)
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    configure(monkeypatch, tmp_path)


def web_routes(app: FastAPI) -> list[tuple[str, str]]:
    """(method, path) of every web route, from the OpenAPI document."""
    paths: dict[str, dict[str, Any]] = app.openapi()["paths"]
    return [
        (method.upper(), path.replace("{", "").replace("}", ""))
        for path, methods in paths.items()
        if is_web_path(path)
        for method in methods
    ]


def answers_418(app: FastAPI, dependency: Callable[..., Any]) -> set[tuple[str, str]]:
    """Routes whose answer is 418 when `dependency` is replaced by one that raises 418."""

    def refuse() -> None:
        raise HTTPException(status_code=418)

    app.dependency_overrides[dependency] = refuse
    client = make_client(app)
    found = {(m, p) for m, p in web_routes(app) if client.request(m, p).status_code == 418}
    app.dependency_overrides.clear()
    return found


def test_every_web_route_is_guarded_and_needs_a_session() -> None:
    """QA-136"""
    app, _auth, _audit = make_app()
    routes = set(web_routes(app))
    assert {
        ("GET", "/login"),
        ("POST", "/login"),
        ("POST", "/logout"),
        ("GET", "/reauth"),
    } <= routes
    assert ("POST", "/reauth") in routes and ("GET", "/history/conversation_id") in routes
    assert answers_418(app, admin_guard) == routes
    assert routes - answers_418(app, require_session) == {("GET", "/login"), ("POST", "/login")}


def test_route_without_session_is_named() -> None:
    app, _auth, _audit = make_app()
    app.add_api_route("/tools/rogue", lambda: "x", dependencies=[Depends(admin_guard)])
    missing = set(web_routes(app)) - answers_418(app, require_session)
    assert ("GET", "/tools/rogue") in missing


def test_guard_runs_before_session() -> None:
    """QA-135"""
    app, _auth, _audit = make_app()
    outsider = make_client(app, "10.0.0.5")
    assert {outsider.request(m, p).status_code for m, p in web_routes(app)} == {404}


def test_startup_without_hash(monkeypatch: pytest.MonkeyPatch) -> None:
    """QA-144"""
    for value in ("", None):
        if value is None:
            monkeypatch.delenv("OTA_ADMIN_PASSWORD_HASH")
        else:
            monkeypatch.setenv("OTA_ADMIN_PASSWORD_HASH", value)
        with pytest.raises(ValueError, match="OTA_ADMIN_PASSWORD_HASH"):
            create_app(load_settings())


def test_startup_with_bad_hash_does_not_echo(monkeypatch: pytest.MonkeyPatch) -> None:
    """QA-145"""
    from argon2 import Type

    argon2i = PasswordHasher(type=Type.I).hash("x")
    for bad in ("plaintext-secret-pw", argon2i, "$2b$12$abcdefghijklmnopqrstuuABCDEFGHIJKLMNOP"):
        monkeypatch.setenv("OTA_ADMIN_PASSWORD_HASH", bad)
        with pytest.raises(ValueError, match="OTA_ADMIN_PASSWORD_HASH") as info:
            create_app(load_settings())
        assert bad not in str(info.value)


def test_web_off_needs_no_hash(monkeypatch: pytest.MonkeyPatch) -> None:
    """QA-146"""
    monkeypatch.setenv("OTA_WEB_ENABLED", "false")
    monkeypatch.delenv("OTA_ADMIN_PASSWORD_HASH")
    app = create_app(load_settings())
    assert TestClient(app).get("/healthz").status_code == 200
    assert not hasattr(app.state, "auth")


class FakeConn:
    def __init__(self, log: list[Any]) -> None:
        self.log = log

    def execute(self, statement: Any, params: Any = None) -> None:
        self.log.append((str(statement), params))

    def commit(self) -> None:
        pass

    def close(self) -> None:
        pass


def test_no_secret_in_logs_pages_or_audit(caplog: pytest.LogCaptureFixture) -> None:
    """QA-149"""
    caplog.set_level("DEBUG")
    app, auth, _audit = make_app()
    rows: list[Any] = []
    db = DbSettings(device_id="test", database_url=SecretStr("postgresql://u:p@h/d"))
    auth.audit = AuditWriter(lambda _s: FakeConn(rows), db)  # type: ignore[arg-type,return-value]
    client = make_client(app)
    responses = [login(client, WRONG), login(client)]
    session_id = get_cookie(client, "ota_session") or ""
    page = client.get("/")
    tokens = {token_of(page.text)}
    responses.append(page)
    responses.append(client.post("/logout", data={"csrf": "bad"}, headers=ORIGIN))
    responses.append(client.post("/reauth", data={"csrf": tokens.copy().pop(), "password": WRONG}))
    responses.append(client.post("/reauth", data={"password": PASSWORD, "csrf": "bad"}))
    for _ in range(5):
        responses.append(login(client, WRONG))
    responses.append(login(client))
    secrets = {PASSWORD, HASH, session_id}
    assert rows, "audit rows were written"
    blob = caplog.text + repr(rows)
    for secret in secrets | tokens:
        assert secret not in blob
    for response in responses:
        headers = {k: v for k, v in response.headers.items() if k != "set-cookie"}
        text = response.text + repr(headers)
        for secret in secrets:
            assert secret not in text
        for secret in tokens:
            assert secret not in repr(headers)


def test_verify_is_bounded_to_two(monkeypatch: pytest.MonkeyPatch) -> None:
    """QA-154"""
    app, auth, _audit = make_app()
    state = {"now": 0, "max": 0}
    lock = threading.Lock()

    def slow(_password: str) -> bool:
        with lock:
            state["now"] += 1
            state["max"] = max(state["max"], state["now"])
        time.sleep(0.05)
        with lock:
            state["now"] -= 1
        return False

    monkeypatch.setattr(auth.checker, "verify", slow)

    def attempt() -> None:
        login(make_client(app), WRONG)

    threads = [threading.Thread(target=attempt) for _ in range(10)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert 1 <= state["max"] <= 2


def test_headers_cover_new_paths() -> None:
    for path in ("/login", "/logout", "/reauth"):
        assert is_web_path(path)
    app, _auth, _audit = make_app()
    response = make_client(app).get("/login")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"


def test_logout_form_only_when_logged_in() -> None:
    app, _auth, _audit = make_app()
    client: TestClient = make_client(app)
    assert 'action="/logout"' not in client.get("/login").text
    login(client)
    page = client.get("/")
    assert 'action="/logout"' in page.text and 'method="post"' in page.text


def test_audit_opener_is_a_plain_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    """The audit writer must not use the READ ONLY web transaction."""
    from ota_server.db import engine
    from ota_server.web.auth_state import build_auth_state

    auth = build_auth_state(load_settings())
    assert auth.audit._opener is engine.connect  # noqa: SLF001
    assert isinstance(auth.verify_slots, type(threading.BoundedSemaphore()))
