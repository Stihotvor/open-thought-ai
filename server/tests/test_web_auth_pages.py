"""Admin login T4: login, logout, sessions, CSRF and guard order over HTTP."""

import re
import statistics
import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from web_auth_support import (
    ORIGIN,
    PASSWORD,
    WRONG,
    Clock,
    RecordingAudit,
    configure,
    get_cookie,
    load_settings,
    login,
    make_app,
    make_client,
    set_cookie,
    token_of,
)

from ota_server.web.auth_audit import AuditWriter
from ota_server.web.auth_state import build_auth_state


@pytest.fixture(autouse=True)
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    configure(monkeypatch, tmp_path)


def logged_in(clock: Clock | None = None) -> tuple[FastAPI, TestClient, RecordingAudit]:
    app, _auth, audit = make_app(clock)
    client = make_client(app)
    assert login(client).status_code == 303
    audit.rows.clear()
    return app, client, audit


def body_text(html: str) -> str:
    return re.sub(r'value="[^"]*"', "", html)


def test_login_ok() -> None:
    """QA-100"""
    app, _auth, audit = make_app()
    client = make_client(app)
    response = login(client)
    assert response.status_code == 303
    assert response.headers["location"] == "/"
    assert "ota_session" in client.cookies
    assert client.get("/").status_code == 200
    assert audit.rows[0] == ("login_ok", "127.0.0.1", {})


def test_wrong_password() -> None:
    """QA-101"""
    app, _auth, audit = make_app()
    client = make_client(app)
    response = login(client, WRONG)
    assert response.status_code == 401
    assert "Invalid password" in response.text
    assert "ota_session" not in client.cookies
    assert audit.events() == ["login_failed"]


def test_same_message_and_time() -> None:
    """QA-102"""
    app, _auth, _audit = make_app()
    client = make_client(app)
    times: dict[str, list[float]] = {WRONG: [], "": []}
    seen = set()
    for password in (WRONG, "") * 5:
        start = time.perf_counter()
        response = login(client, password)
        times[password].append(time.perf_counter() - start)
        seen.add((response.status_code, body_text(response.text)))
        client.cookies.clear()
        app.state.auth.throttle.record_success("127.0.0.1")
    assert len(seen) == 1
    assert abs(statistics.median(times[WRONG]) - statistics.median(times[""])) < 0.05


def test_missing_password_field() -> None:
    """QA-103"""
    app, _auth, _audit = make_app()
    client = make_client(app)
    token = token_of(client.get("/login").text)
    response = client.post("/login", data={"csrf": token}, headers=ORIGIN)
    assert response.status_code in (401, 422)
    assert "ota_session" not in client.cookies
    assert "Traceback" not in response.text


def test_lockout_blocks_the_correct_password(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QA-104, QA-109, QA-110"""
    app, auth, audit = make_app()
    client = make_client(app)
    for _ in range(5):
        assert login(client, WRONG).status_code == 401
    assert audit.events().count("lockout") == 1
    calls: list[str] = []
    real = auth.checker.verify

    def spy(pw: str) -> bool:
        calls.append(pw)
        return real(pw)

    monkeypatch.setattr(auth.checker, "verify", spy)
    wrong = login(client, WRONG)
    right = login(client, PASSWORD)
    assert wrong.status_code == right.status_code == 429
    assert 1 <= int(right.headers["retry-after"]) <= 900
    assert "ota_session" not in client.cookies
    assert body_text(wrong.text) == body_text(right.text)
    assert calls == []  # a locked IP is refused before any verify (review fix)


def test_four_failures_do_not_lock_and_success_clears() -> None:
    """QA-105, QA-111"""
    app, _auth, _audit = make_app()
    client = make_client(app)
    for _ in range(4):
        login(client, WRONG)
    assert login(client).status_code == 303
    client.cookies.clear()
    for _ in range(4):
        assert login(client, WRONG).status_code == 401


def test_lock_ends_after_15_minutes() -> None:
    """QA-107"""
    clock = Clock()
    app, _auth, _audit = make_app(clock)
    client = make_client(app)
    for _ in range(5):
        login(client, WRONG)
    assert login(client).status_code == 429
    clock.now += 901
    assert login(client).status_code == 303


def test_missing_and_wrong_csrf_on_session_route() -> None:
    """QA-113, QA-114"""
    _app, client, audit = logged_in()
    assert client.post("/logout", headers=ORIGIN).status_code == 403
    assert client.post("/logout", data={"csrf": "AAAA-wrong"}, headers=ORIGIN).status_code == 403
    assert audit.events() == ["csrf_rejected", "csrf_rejected"]
    assert client.get("/").status_code == 200


def test_forged_origin_and_referer() -> None:
    """QA-115, QA-116"""
    _app, client, audit = logged_in()
    token = token_of(client.get("/").text)
    forged = client.post("/logout", data={"csrf": token}, headers={"Origin": "http://evil.example"})
    assert forged.status_code == 403
    assert audit.events() == ["csrf_rejected"]
    bad_ref = client.post(
        "/logout", data={"csrf": token}, headers={"Referer": "http://evil.example/x"}
    )
    assert bad_ref.status_code == 403
    no_headers = client.post("/logout", data={"csrf": token})
    assert no_headers.status_code == 403
    good_ref = client.post(
        "/logout", data={"csrf": token}, headers={"Referer": "http://testserver/page"}
    )
    assert good_ref.status_code == 303


def test_login_double_submit() -> None:
    """QA-117, QA-118, QA-119"""
    app, _auth, audit = make_app()
    client = make_client(app)
    first = client.get("/login")
    cookie_one = first.headers["set-cookie"]
    old_token = token_of(first.text)
    second = client.get("/login")
    assert second.headers["set-cookie"].split(";")[0] != cookie_one.split(";")[0]
    flags = second.headers["set-cookie"].lower()
    assert "httponly" in flags and "samesite=strict" in flags
    response = client.post("/login", data={"password": PASSWORD, "csrf": old_token}, headers=ORIGIN)
    assert response.status_code == 403
    assert "ota_session" not in client.cookies
    client.cookies.clear()
    bare = client.post("/login", data={"password": PASSWORD, "csrf": "x"}, headers=ORIGIN)
    assert bare.status_code == 403
    assert audit.events() == ["csrf_rejected", "csrf_rejected"]


@pytest.mark.parametrize("secure", [False, True])
def test_session_cookie_flags(
    secure: bool, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """QA-120"""
    configure(monkeypatch, tmp_path, secure)
    app, _auth, _audit = make_app()
    client = make_client(app)
    token = token_of(client.get("/login").text)
    cookie = get_cookie(client, "ota_login_csrf")
    response = client.post(
        "/login",
        data={"password": PASSWORD, "csrf": token},
        headers=ORIGIN,
        cookies={"ota_login_csrf": cookie or ""},
    )
    header = next(h for h in response.headers.get_list("set-cookie") if "ota_session=" in h)
    low = header.lower()
    assert "httponly" in low and "samesite=strict" in low and "path=/" in low
    assert ("secure" in low) is secure


def test_idle_expiry() -> None:
    """QA-122"""
    clock = Clock(0.0)
    _app, client, _audit = logged_in(clock)
    clock.now = 29 * 60
    assert client.get("/").status_code == 200
    clock.now = 29 * 60 + 30 * 60 + 1
    response = client.get("/")
    assert response.status_code == 303
    assert response.headers["location"] == "/login"
    assert "ota_session=" in response.headers["set-cookie"]
    assert "max-age=0" in response.headers["set-cookie"].lower()


def test_absolute_expiry() -> None:
    """QA-123"""
    clock = Clock(0.0)
    _app, client, _audit = logged_in(clock)
    for minute in range(20, 8 * 60, 20):
        clock.now = minute * 60
        assert client.get("/").status_code == 200
    clock.now = 8 * 3600 + 1
    assert client.get("/").status_code == 303


def test_unknown_cookie() -> None:
    """QA-124"""
    app, _auth, _audit = make_app()
    client = make_client(app)
    set_cookie(client, "ota_session", "forged-value-123")
    get = client.get("/settings")
    assert (get.status_code, get.headers["location"]) == (303, "/login")
    assert "ota_session=" in get.headers["set-cookie"]
    post = client.post("/logout", data={"csrf": "x"}, headers=ORIGIN)
    assert (post.status_code, post.headers["location"]) == (303, "/login")
    assert "ota_session=" in post.headers["set-cookie"]


def test_new_id_on_login() -> None:
    """QA-125"""
    app, _auth, _audit = make_app()
    client = make_client(app)
    set_cookie(client, "ota_session", "attacker-set-id")
    response = login(client)
    assert response.status_code == 303
    assert get_cookie(client, "ota_session") != "attacker-set-id"
    set_cookie(client, "ota_session", "attacker-set-id")
    assert client.get("/").status_code == 303


def test_logout_and_repeat() -> None:
    """QA-126, QA-127"""
    _app, client, audit = logged_in()
    old = get_cookie(client, "ota_session") or ""
    token = token_of(client.get("/").text)
    response = client.post("/logout", data={"csrf": token}, headers=ORIGIN)
    assert (response.status_code, response.headers["location"]) == (303, "/login")
    assert audit.events() == ["logout"]
    set_cookie(client, "ota_session", old)
    assert client.get("/").status_code == 303
    again = client.post("/logout", data={"csrf": token}, headers=ORIGIN)
    assert (again.status_code, again.headers["location"]) == (303, "/login")


def test_other_peer_gets_404() -> None:
    """QA-134"""
    app, auth, _audit = make_app()
    outsider = make_client(app, "10.0.0.5")
    assert outsider.get("/login").status_code == 404
    assert outsider.post("/login", data={"password": PASSWORD}).status_code == 404
    outsider.cookies.set("ota_session", "x")
    assert outsider.get("/").status_code == 404
    assert len(auth.sessions) == 0


def test_guard_before_session_and_every_page() -> None:
    """QA-135, QA-137"""
    app, _auth, _audit = make_app()
    client = make_client(app)
    assert client.get("/").headers["location"] == "/login"
    assert make_client(app, "10.0.0.5").get("/").status_code == 404
    uid = "00000000-0000-0000-0000-000000000001"
    for path in ("/", "/settings", "/mcp", "/tools", "/history", f"/history/{uid}", "/reauth"):
        response = client.get(path)
        assert (response.status_code, response.headers["location"]) == (303, "/login"), path
    for path in ("/logout", "/reauth"):
        response = client.post(path, data={"csrf": "x"}, headers=ORIGIN)
        assert (response.status_code, response.headers["location"]) == (303, "/login"), path


def test_static_needs_only_the_allowlist() -> None:
    """QA-138"""
    app, _auth, _audit = make_app()
    assert make_client(app).get("/static/app.css").status_code == 200
    assert make_client(app, "10.0.0.5").get("/static/app.css").status_code == 404


def test_database_down_login_still_works(caplog: pytest.LogCaptureFixture) -> None:
    """QA-142"""
    caplog.set_level("INFO")
    app, _auth, _audit = make_app()
    real = build_auth_state(load_settings())
    assert isinstance(real.audit, AuditWriter)
    app.state.auth = real
    client = make_client(app)
    assert login(client).status_code == 303
    assert "audit event=login_ok ip=127.0.0.1" in caplog.text
    assert PASSWORD not in caplog.text


def test_forwarded_for_is_ignored() -> None:
    """QA-150"""
    app, _auth, audit = make_app()
    client = make_client(app)
    for n in range(5):
        login(client, WRONG, **{"X-Forwarded-For": f"198.51.100.{n}"})
    response = login(client, PASSWORD, **{"X-Forwarded-For": "203.0.113.9"})
    assert response.status_code == 429
    assert {row[1] for row in audit.rows} == {"127.0.0.1"}


def test_csp_form_action() -> None:
    """QA-151"""
    _app, client, _audit = logged_in()
    for path, wanted in (
        ("/login", "form-action 'self'"),
        ("/reauth", "form-action 'self'"),
        ("/", "form-action 'self'"),
        ("/settings", "form-action 'self'"),
    ):
        response = client.get(path)
        assert wanted in response.headers["content-security-policy"], path
        assert "<script" not in response.text and "style=" not in response.text
