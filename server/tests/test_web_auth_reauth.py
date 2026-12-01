"""Admin login T4: re-auth, require_recent_auth (test-only dangerous route) and next."""

from pathlib import Path
from typing import Any

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from web_auth_support import (
    ORIGIN,
    PASSWORD,
    WRONG,
    Clock,
    RecordingAudit,
    configure,
    get_cookie,
    login,
    make_app,
    make_client,
    set_cookie,
    token_of,
)

from ota_server.web import auth_deps
from ota_server.web.auth_deps import require_recent_auth, safe_next
from ota_server.web.guard import admin_guard

DANGER = "/danger-test"


@pytest.fixture(autouse=True)
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    configure(monkeypatch, tmp_path)
    monkeypatch.setattr(auth_deps, "NEXT_PATHS", (*auth_deps.NEXT_PATHS, DANGER))


def danger_app(clock: Clock) -> tuple[FastAPI, TestClient, RecordingAudit]:
    """A test-only route behind require_recent_auth: the product has no such route yet."""
    app, _auth, audit = make_app(clock)
    app.add_api_route(
        DANGER,
        lambda: {"done": True},
        dependencies=[Depends(admin_guard), Depends(require_recent_auth)],
    )
    client = make_client(app)
    assert login(client).status_code == 303
    audit.rows.clear()
    return app, client, audit


def reauth(client: TestClient, password: str = PASSWORD, next_: str | None = None) -> Any:
    query = "" if next_ is None else f"?next={next_}"
    page = client.get(f"/reauth{query}")
    assert page.status_code == 200
    data = {"password": password, "csrf": token_of(page.text)}
    if next_ is not None:
        data["next"] = next_
    return client.post("/reauth", data=data, headers=ORIGIN)


def test_reauth_window() -> None:
    """QA-128, QA-129"""
    clock = Clock(0.0)
    _app, client, _audit = danger_app(clock)
    clock.now = 400
    stale = client.get(DANGER)
    assert stale.status_code == 303
    assert stale.headers["location"] == "/reauth?next=%2Fdanger-test"
    assert reauth(client, next_=DANGER).headers["location"] == DANGER
    clock.now = 400 + 299
    assert client.get(DANGER).status_code == 200
    clock.now = 400 + 301
    assert client.get(DANGER).status_code == 303


def test_reauth_rotates_and_audits() -> None:
    """QA-130"""
    clock = Clock(0.0)
    _app, client, audit = danger_app(clock)
    old = get_cookie(client, "ota_session") or ""
    clock.now = 400
    response = reauth(client)
    assert response.status_code == 303
    new = get_cookie(client, "ota_session")
    assert new and new != old
    assert audit.events() == ["reauth_ok"]
    set_cookie(client, "ota_session", old)
    assert client.get(DANGER).status_code == 303
    set_cookie(client, "ota_session", new)
    assert client.get(DANGER).status_code == 200


def test_reauth_wrong_password_counts_toward_throttle() -> None:
    """QA-131"""
    _app, client, audit = danger_app(Clock())
    response = reauth(client, WRONG)
    assert response.status_code == 401
    assert audit.events() == ["reauth_failed"]
    for _ in range(4):
        last = reauth(client, WRONG)
    assert last.status_code == 401
    assert reauth(client, PASSWORD).status_code == 429
    assert "lockout" in audit.events()


@pytest.mark.parametrize("bad", ["https://evil.example", "//evil.example", "/not-a-page"])
def test_open_redirect_is_refused(bad: str) -> None:
    """QA-132"""
    _app, client, _audit = danger_app(Clock())
    response = reauth(client, next_=bad)
    assert response.status_code == 303
    assert response.headers["location"] == "/"


def test_allowlisted_next_is_honored() -> None:
    """QA-133"""
    _app, client, _audit = danger_app(Clock())
    assert reauth(client, next_="/tools").headers["location"] == "/tools"


def test_reauth_page_escapes_next() -> None:
    _app, client, _audit = danger_app(Clock())
    page = client.get('/reauth?next="><script>x</script>')
    assert "<script>x" not in page.text
    assert 'value="/"' in page.text


def test_safe_next_table() -> None:
    assert safe_next(None) == "/"
    assert safe_next("/history") == "/history"
    assert safe_next("/history/abc") == "/"
    assert safe_next("\\\\evil") == "/"
    assert safe_next("/tools?x=1") == "/"


def test_origin_rules() -> None:
    allowed = auth_deps.origin_allowed
    assert allowed("h:80", "http://h:80", None)
    assert not allowed("h:80", "http://evil", None)
    assert not allowed("h:80", "null", None)
    assert allowed("h:80", None, "http://h:80/x")
    assert not allowed("h:80", None, "http://evil/x")
    assert not allowed("h:80", None, None)
    assert not allowed(None, "http://h:80", None)
    assert not allowed("h:80", "http://evil", "http://h:80/x")
