"""T12: the per-page CSP. Only /flasher gets script-src and connect-src."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from web_auth_support import bypass_session, configure, make_app, make_client

from ota_server.web.headers import FLASHER_CSP, HEADERS, WEB_PREFIXES, is_web_path

EXPECTED = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "img-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
)


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[FastAPI]:
    configure(monkeypatch, tmp_path)
    built, _auth, _audit = make_app()
    bypass_session(built)
    yield built


def csp(app: FastAPI, path: str) -> str:
    return str(make_client(app).get(path).headers["content-security-policy"])


def test_flasher_csp_exact(app: FastAPI) -> None:
    assert FLASHER_CSP == EXPECTED
    assert csp(app, "/flasher") == EXPECTED


def test_other_pages_keep_strict_csp(app: FastAPI) -> None:
    strict = HEADERS["Content-Security-Policy"]
    assert "script-src" not in strict and "connect-src" not in strict
    for path in ("/settings", "/login", "/", "/static/app.css"):
        assert csp(app, path) == strict, path


def test_firmware_path_gets_headers(app: FastAPI) -> None:
    assert "/flasher" in WEB_PREFIXES and "/firmware" in WEB_PREFIXES
    assert is_web_path("/firmware/manifest.json")
    response = make_client(app).get("/firmware/other.bin")
    assert response.status_code == 404
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["content-security-policy"] == HEADERS["Content-Security-Policy"]
