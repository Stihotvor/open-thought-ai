"""Review fixes of the admin login (decision.md, 'Review fixes (2026-12-02)')."""

import asyncio
import logging
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
from web_auth_support import (
    ORIGIN,
    PASSWORD,
    WRONG,
    configure,
    login,
    make_app,
    make_client,
    token_of,
)

from ota_server.web import page_auth
from ota_server.web.auth_deps import MAX_FORM_BYTES


@pytest.fixture(autouse=True)
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    configure(monkeypatch, tmp_path)


def test_burst_of_wrong_guesses_runs_at_most_five_verifies(monkeypatch: pytest.MonkeyPatch) -> None:
    app, auth, _audit = make_app()
    calls: list[str] = []
    barrier = threading.Barrier(30)
    real = auth.checker.verify

    def spy(pw: str) -> bool:
        calls.append(pw)
        return real(pw)

    monkeypatch.setattr(auth.checker, "verify", spy)
    client = make_client(app)
    token = token_of(client.get("/login").text)
    codes: list[int] = []

    def shoot() -> None:
        barrier.wait()
        r = client.post("/login", data={"password": WRONG, "csrf": token}, headers=ORIGIN)
        codes.append(r.status_code)

    threads = [threading.Thread(target=shoot) for _ in range(30)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(calls) <= 5
    assert codes.count(401) <= 5
    assert codes.count(429) >= 25
    assert login(client, PASSWORD).status_code == 429


def test_correct_password_after_limit_never_logs_in_concurrently() -> None:
    app, auth, _audit = make_app()
    for _ in range(4):
        auth.throttle.record_failure("127.0.0.1")
    client = make_client(app)
    token = token_of(client.get("/login").text)
    barrier = threading.Barrier(12)
    codes: list[int] = []

    def shoot(password: str) -> None:
        barrier.wait()
        r = client.post("/login", data={"password": password, "csrf": token}, headers=ORIGIN)
        codes.append(r.status_code)

    passwords = [WRONG] * 6 + [PASSWORD] * 6
    threads = [threading.Thread(target=shoot, args=(p,)) for p in passwords]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert codes.count(303) <= 1  # only a reserved slot may win, and 4 failures were booked
    assert login(client, PASSWORD).status_code in (429, 303)


def test_lock_created_during_verify_refuses_matching_password(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, auth, _audit = make_app()
    real = auth.checker.verify

    def slow(pw: str) -> bool:
        for _ in range(5):
            auth.throttle.record_failure("127.0.0.1")  # concurrent failures lock the IP
        return real(pw)

    monkeypatch.setattr(auth.checker, "verify", slow)
    client = make_client(app)
    response = login(client, PASSWORD)
    assert response.status_code == 429
    assert "ota_session" not in client.cookies


def test_waiter_cap_answers_429_at_once() -> None:
    _app, auth, _audit = make_app()
    auth.verify_waiting = 10  # 2 running + 8 waiting
    outcome = asyncio.run(page_auth.attempt(auth, "9.9.9.9", PASSWORD))
    assert outcome == ("locked", 1)
    assert auth.throttle.begin("9.9.9.9") == 0  # nothing was reserved


def test_oversized_form_is_413(monkeypatch: pytest.MonkeyPatch) -> None:
    app, auth, _audit = make_app()
    calls: list[str] = []

    def refuse(pw: str) -> bool:
        calls.append(pw)
        return False

    monkeypatch.setattr(auth.checker, "verify", refuse)
    client = make_client(app)
    token = token_of(client.get("/login").text)
    big = {"password": "x" * (MAX_FORM_BYTES + 1), "csrf": token}
    assert client.post("/login", data=big, headers=ORIGIN).status_code == 413
    assert calls == []


def test_oversized_streamed_form_is_413() -> None:
    app, _auth, _audit = make_app()
    client = make_client(app)

    def chunks() -> Iterator[bytes]:
        for _ in range(10):
            yield b"a=" + b"x" * 1000 + b"&"

    response = client.post(
        "/login",
        content=chunks(),
        headers={**ORIGIN, "content-type": "application/x-www-form-urlencoded"},
    )
    assert response.status_code == 413


def test_oversized_reauth_form_is_413() -> None:
    app, _auth, _audit = make_app()
    client = make_client(app)
    assert login(client).status_code == 303
    page = client.get("/reauth").text
    big = {"password": "x" * (MAX_FORM_BYTES + 1), "csrf": token_of(page)}
    assert client.post("/reauth", data=big, headers=ORIGIN).status_code == 413


def test_csrf_rejected_audit_is_rate_limited(caplog: pytest.LogCaptureFixture) -> None:
    app, auth, audit = make_app()
    client = make_client(app)
    with caplog.at_level(logging.INFO):
        for _ in range(25):
            assert client.post("/login", data={"password": "x"}).status_code == 403
    assert audit.events().count("csrf_rejected") == 10
    assert any("csrf_rejected" in r.getMessage() for r in caplog.records)


def test_warning_for_remote_allowlist_without_secure_cookie(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("OTA_WEB_ALLOWED_CLIENTS", "127.0.0.1,192.168.1.5")
    with caplog.at_level(logging.WARNING):
        make_app()
    assert any("COOKIE_SECURE" in r.getMessage() for r in caplog.records)
    caplog.clear()
    monkeypatch.setenv("OTA_WEB_COOKIE_SECURE", "true")
    with caplog.at_level(logging.WARNING):
        make_app()
    assert not any("COOKIE_SECURE" in r.getMessage() for r in caplog.records)


def test_no_warning_for_loopback_only(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        make_app()
    assert not any("COOKIE_SECURE" in r.getMessage() for r in caplog.records)
