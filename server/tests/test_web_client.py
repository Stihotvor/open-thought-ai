"""Trusted proxies (#99): client_info, guard, cookie flag, throttle key."""

from pathlib import Path
from typing import Any

import pytest
from starlette.requests import Request
from web_auth_support import ORIGIN, configure, make_app, make_client, token_of

from ota_server.config import parse_clients, parse_networks
from ota_server.web.client import client_info

PROXY = "10.0.0.2"


def req(peer: str, **headers: str) -> Request:
    raw = [(k.lower().replace("_", "-").encode(), v.encode()) for k, v in headers.items()]
    raw.append((b"host", b"internal"))
    return Request(
        {"type": "http", "client": (peer, 1), "headers": raw, "scheme": "http", "app": None}
    )


def test_untrusted_peer_ignores_forwarded_for() -> None:
    info = client_info(req("203.0.113.9", x_forwarded_for="127.0.0.1"), parse_networks(""))
    assert info.ip == "203.0.113.9"


def test_rightmost_untrusted_entry() -> None:
    r = req(PROXY, x_forwarded_for="1.1.1.1, 198.51.100.7, 10.0.0.2")
    assert client_info(r, parse_networks(PROXY)).ip == "198.51.100.7"


def test_bad_forwarded_entry_skipped() -> None:
    nets = parse_networks("10.0.0.0/24")
    assert client_info(req(PROXY, x_forwarded_for="1.1.1.1, junk"), nets).ip == "1.1.1.1"
    for header in ("", "junk", "10.0.0.5, 10.0.0.2"):
        assert client_info(req(PROXY, x_forwarded_for=header), nets).ip == PROXY


def test_scheme_and_host_only_from_trusted_peer() -> None:
    headers = {"x_forwarded_proto": "https", "x_forwarded_host": "a.example"}
    trusted = client_info(req(PROXY, **headers), parse_networks(PROXY))
    assert (trusted.scheme, trusted.host) == ("https", "a.example")
    other = client_info(req("203.0.113.9", **headers), parse_networks(PROXY))
    assert (other.scheme, other.host) == ("http", "internal")
    bad = client_info(req(PROXY, x_forwarded_proto="ftp"), parse_networks(PROXY))
    assert bad.scheme == "http"


def _app(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, **env: str) -> Any:
    configure(monkeypatch, tmp_path)
    monkeypatch.setenv("OTA_WEB_ALLOWED_CLIENTS", "192.168.1.5")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return make_app()[0]


def test_allowlist_uses_forwarded_ip(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    app = _app(monkeypatch, tmp_path, OTA_WEB_TRUSTED_PROXIES=PROXY)
    client = make_client(app, PROXY)
    assert client.get("/login", headers={"X-Forwarded-For": "192.168.1.5"}).status_code == 200
    assert client.get("/login", headers={"X-Forwarded-For": "192.168.1.6"}).status_code == 404
    assert client.get("/static/x", headers={"X-Forwarded-For": "192.168.1.6"}).status_code == 404
    forged = make_client(app, "203.0.113.9")
    assert forged.get("/login", headers={"X-Forwarded-For": "192.168.1.5"}).status_code == 404


def test_cookie_secure_from_forwarded_https(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    app = _app(monkeypatch, tmp_path, OTA_WEB_TRUSTED_PROXIES=PROXY)
    headers = {"X-Forwarded-For": "192.168.1.5", "X-Forwarded-Proto": "https"}
    client = make_client(app, PROXY)
    assert "secure" in client.get("/login", headers=headers).headers["set-cookie"].lower()
    plain = client.get("/login", headers={"X-Forwarded-For": "192.168.1.5"})
    assert "secure" not in plain.headers["set-cookie"].lower()


def test_throttle_keys_on_forwarded_ip(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    app = _app(monkeypatch, tmp_path, OTA_WEB_TRUSTED_PROXIES=PROXY)
    app.state.web_allowed_clients = parse_clients("192.168.1.5")
    client = make_client(app, PROXY)
    fwd = {"X-Forwarded-For": "192.168.1.5"}
    for _ in range(5):
        token = token_of(client.get("/login", headers=fwd).text)
        client.post(
            "/login", data={"password": "wrong-pass-1", "csrf": token}, headers={**ORIGIN, **fwd}
        )
    assert "192.168.1.5" in app.state.auth.throttle._ips
    assert PROXY not in app.state.auth.throttle._ips
