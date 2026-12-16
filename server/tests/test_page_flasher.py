"""T12: the flasher page, the firmware file route and the vendored esp-web-tools."""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from web_auth_support import bypass_session, configure, make_app, make_client

from ota_server.web import page_flasher
from ota_server.web.headers import FLASHER_CSP

WEB = Path(__file__).resolve().parent.parent / "src/ota_server/web"
VENDOR = WEB / "static/vendor/esp-web-tools"
FLASHER_HTML = WEB / "templates/flasher.html"
MANIFEST = b'{"name": "open-thought-ai"}'
BINARY = b"\x00\x01binary"
# Files of the vendored build that may carry an inline style. All sit outside the install
# path (fallbacks for no constructable stylesheets, error dialog, log console).
STYLE_ALLOWED = {
    "styles-BiOOVrm2.js",
    "install-button.js",
    "install-dialog-ChRWE6GU.js",
    "no-port-picked-DPUnbpty.js",
}
EVAL_LIKE = ("new Function", "eval(", "importScripts", "WebAssembly", "blob:text/javascript")


@pytest.fixture
def firmware(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "firmware"
    directory.mkdir()
    monkeypatch.setattr(page_flasher, "FIRMWARE_DIR", directory)
    return directory


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[FastAPI]:
    configure(monkeypatch, tmp_path)
    built, _auth, _audit = make_app()
    yield built


def session_client(app: FastAPI, peer: str = "127.0.0.1") -> TestClient:
    bypass_session(app)
    return make_client(app, peer)


def fill(directory: Path) -> None:
    (directory / "manifest.json").write_bytes(MANIFEST)
    (directory / "merged.bin").write_bytes(BINARY)


def test_flasher_requires_login(app: FastAPI) -> None:
    response = make_client(app).get("/flasher")
    assert response.status_code == 303
    assert response.headers["location"].startswith("/login")


def test_firmware_requires_login(app: FastAPI, firmware: Path) -> None:
    fill(firmware)
    response = make_client(app).get("/firmware/manifest.json")
    assert response.status_code == 303
    assert response.headers["location"].startswith("/login")


def test_flasher_page_content(app: FastAPI) -> None:
    response = session_client(app).get("/flasher")
    assert response.status_code == 200
    assert "/static/vendor/esp-web-tools/install-button.js" in response.text
    assert "/static/flasher.js" in response.text
    assert "esp-web-install-button" in response.text
    assert 'manifest="/firmware/manifest.json"' in response.text
    assert "Web Serial missing" in response.text
    assert "plain" in response.text


def test_firmware_serves_only_allowed_names(app: FastAPI, firmware: Path) -> None:
    fill(firmware)
    (firmware / "other.bin").write_bytes(b"x")
    client = session_client(app)
    manifest = client.get("/firmware/manifest.json")
    merged = client.get("/firmware/merged.bin")
    assert (manifest.status_code, manifest.content) == (200, MANIFEST)
    assert manifest.headers["content-type"].startswith("application/json")
    assert (merged.status_code, merged.content) == (200, BINARY)
    assert merged.headers["content-type"] == "application/octet-stream"
    assert client.get("/firmware/other.bin").status_code == 404


@pytest.mark.parametrize("path", ["/firmware/..%2Fetc%2Fpasswd", "/firmware/", "/firmware"])
def test_firmware_traversal_404(app: FastAPI, firmware: Path, path: str) -> None:
    fill(firmware)
    assert session_client(app).get(path).status_code == 404


def test_firmware_missing_file_404(app: FastAPI, firmware: Path) -> None:
    response = session_client(app).get("/firmware/manifest.json")
    assert response.status_code == 404
    assert "Firmware not built" in response.text


def test_flasher_html_has_no_inline_script_or_style() -> None:
    text = FLASHER_HTML.read_text()
    for tag in re.findall(r"<script\b[^>]*>", text):
        assert "src=" in tag, tag
    assert not re.search(r"<script\b[^>]*>\s*[^<\s]", text)
    assert "<style" not in text
    assert not re.search(r"\sstyle\s*=", text)
    assert not re.search(r"\son[a-z]+\s*=", text)
    assert not re.search(r"(src|href)=\"https?:", text)


def test_vendored_script_has_no_inline_style_injection() -> None:
    files = sorted(VENDOR.glob("*.js"))
    assert files
    for file in files:
        text = file.read_text(encoding="utf8")
        for bad in EVAL_LIKE:
            assert bad not in text, (file.name, bad)
        assert not re.search(r'import\(\s*["\']https?:', text), file.name
        inline = "<style" in text or 'style="' in text or 'createElement("style")' in text
        assert not inline or file.name in STYLE_ALLOWED, file.name
    button = (VENDOR / "install-button.js").read_text(encoding="utf8")
    assert "adoptedStyleSheets" in button  # the install button styles itself without a tag
    assert (VENDOR / "LICENSE").exists()


def test_flasher_blocked_for_other_peer(app: FastAPI, firmware: Path) -> None:
    fill(firmware)
    client = session_client(app, "8.8.8.8")
    assert client.get("/flasher").status_code == 404
    assert client.get("/firmware/manifest.json").status_code == 404


def test_flasher_csp_header(app: FastAPI) -> None:
    response = session_client(app).get("/flasher")
    assert response.headers["content-security-policy"] == FLASHER_CSP


def test_flasher_script_has_no_dead_erase_attribute() -> None:
    script = (Path(__file__).parents[1] / "src/ota_server/web/static/flasher.js").read_text()
    assert "data-erase-first" not in script
    assert "hint.hidden = !erase.checked" in script
