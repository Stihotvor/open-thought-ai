"""Web pages T5: history, conversation and settings pages (fakes, no database)."""

import uuid
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import SecretStr
from web_auth_support import HASH, bypass_session

from ota_server.config import Settings
from ota_server.db.settings import DbSettings
from ota_server.main import create_app
from ota_server.web import page_data, page_history, page_settings, queries, views

DIGEST = "0" * 64
BASE = datetime(2026, 1, 1, tzinfo=UTC)
DB_URL = "postgresql://user:hunter2@db.example/ota"
PROMPT = "SECRET-PROMPT-TEXT"
CONV_ID = uuid.UUID(int=77)


class Fakes:
    """What the faked database holds, and what the pages asked for."""

    def __init__(self) -> None:
        self.url: str | None = DB_URL
        self.down = False
        self.conversations: list[dict[str, Any]] = []
        self.turns: list[dict[str, Any]] = []
        self.known: set[str] = {str(CONV_ID)}
        self.settings_row: dict[str, Any] | None = None
        self.cursors: list[tuple[str, str] | None] = []


@pytest.fixture
def fakes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Fakes:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OTA_DEVICE_ID", "test")
    monkeypatch.setenv("OTA_DEVICE_TOKEN_SHA256", DIGEST)
    monkeypatch.setenv("OTA_WEB_ENABLED", "true")
    monkeypatch.setenv("OTA_ADMIN_PASSWORD_HASH", HASH)
    monkeypatch.delenv("OTA_DATABASE_URL", raising=False)
    state = Fakes()

    def list_conversations(_conn: object, cursor: tuple[str, str] | None) -> list[Any]:
        state.cursors.append(cursor)
        return state.conversations

    monkeypatch.setattr(queries, "list_conversations", list_conversations)
    monkeypatch.setattr(queries, "conversation_exists", lambda _c, i: i in state.known)
    monkeypatch.setattr(queries, "list_turns", lambda _c, _i, _a: state.turns)
    monkeypatch.setattr(queries, "fetch_settings", lambda _c: state.settings_row)
    return state


@contextmanager
def fake_conn(state: Fakes) -> Iterator[object]:
    if state.down:
        raise HTTPException(status_code=503, detail="Database unavailable")
    yield object()


def make_client(state: Fakes) -> TestClient:
    app: FastAPI = create_app(Settings())  # type: ignore[call-arg]
    bypass_session(app)
    url = None if state.url is None else SecretStr(state.url)

    def opener() -> Callable[[DbSettings], AbstractContextManager[Any]]:
        return lambda _s: fake_conn(state)

    app.dependency_overrides[page_data.db_settings] = lambda: DbSettings(
        device_id="test", database_url=url
    )
    app.dependency_overrides[page_data.conn_factory] = opener
    return TestClient(app, client=("127.0.0.1", 5000), raise_server_exceptions=False)


def conv_rows(n: int) -> list[dict[str, Any]]:
    return [
        {
            "id": uuid.UUID(int=i + 1),
            "started_at": BASE,
            "ended_at": None,
            "last_activity": BASE + timedelta(microseconds=n - i),
        }
        for i in range(n)
    ]


def turn(content: str, ident: int = 1) -> dict[str, Any]:
    return {
        "id": ident,
        "role": "user",
        "content": content,
        "stored_truncated": False,
        "created_at": BASE,
        "error_code": None,
        "latency_ms": None,
        "provider_model": None,
        "tool_calls": None,
    }


def test_no_database_url(fakes: Fakes) -> None:
    fakes.url = None
    client = make_client(fakes)
    for path in ("/history", "/settings"):
        response = client.get(path)
        assert response.status_code == 200
        assert "Database not configured" in response.text


def test_database_error(fakes: Fakes) -> None:
    fakes.down = True
    client = make_client(fakes)
    for path in ("/history", f"/history/{CONV_ID}", "/settings"):
        response = client.get(path)
        assert response.status_code == 503
        assert "Database unavailable" in response.text


def test_empty_history(fakes: Fakes) -> None:
    response = make_client(fakes).get("/history")
    assert response.status_code == 200
    assert "No conversations yet" in response.text


def test_paging(fakes: Fakes) -> None:
    fakes.conversations = conv_rows(51)
    response = make_client(fakes).get("/history")
    assert response.text.count('href="/history/') == 50
    cursor = views.encode_cursor(BASE + timedelta(microseconds=2), uuid.UUID(int=50))
    assert f"cursor={quote(cursor)}" in response.text
    assert str(uuid.UUID(int=51)) not in response.text
    assert "hello turn text" not in response.text


def test_next_page_uses_cursor(fakes: Fakes) -> None:
    ts, ident = BASE + timedelta(microseconds=5), uuid.UUID(int=3)
    token = views.encode_cursor(ts, ident)
    make_client(fakes).get("/history", params={"cursor": token})
    assert fakes.cursors == [(ts.isoformat(), str(ident))]


def test_bad_cursor(fakes: Fakes) -> None:
    fakes.conversations = conv_rows(2)
    response = make_client(fakes).get("/history?cursor=garbage")
    assert response.status_code == 200
    assert response.text.count('href="/history/') == 2
    assert fakes.cursors == [None]


def test_bad_or_unknown_conversation_id(fakes: Fakes) -> None:
    client = make_client(fakes)
    assert client.get("/history/not-a-uuid").status_code == 404
    assert client.get(f"/history/{uuid.UUID(int=5)}").status_code == 404


def test_truncated_turn(fakes: Fakes) -> None:
    fakes.turns = [turn("x" * 501)]
    response = make_client(fakes).get(f"/history/{CONV_ID}")
    assert response.status_code == 200
    assert "x" * 500 in response.text
    assert "x" * 501 not in response.text
    assert "truncated" in response.text


def test_untruncated_turn_has_no_marker(fakes: Fakes) -> None:
    fakes.turns = [turn("short")]
    assert "truncated" not in make_client(fakes).get(f"/history/{CONV_ID}").text


def test_a_failed_turn_shows_its_code(fakes: Fakes) -> None:
    fakes.turns = [turn("Hello?"), {**turn(""), "error_code": "llm_failed"}]
    text = make_client(fakes).get(f"/history/{CONV_ID}").text
    assert "<strong>No answer:</strong> llm_failed" in text
    fakes.turns = [{**turn("Half"), "error_code": "tts_failed"}]
    text = make_client(fakes).get(f"/history/{CONV_ID}").text
    assert "<strong>Reply stopped:</strong> tts_failed" in text


def test_hostile_tool_and_model_names(fakes: Fakes) -> None:
    calls = [{"name": "<b>tool</b>", "result": "unknown_tool"}]
    fakes.turns = [{**turn("Hi."), "provider_model": "<i>m</i>", "tool_calls": calls}]
    text = make_client(fakes).get(f"/history/{CONV_ID}").text
    assert "&lt;b&gt;tool" in text and "&lt;i&gt;m" in text
    assert "<b>" not in text and "<i>" not in text


def test_turn_next_link_and_bad_after(fakes: Fakes) -> None:
    fakes.turns = [turn("a", i) for i in range(1, 52)]
    client = make_client(fakes)
    assert "?after=50" in client.get(f"/history/{CONV_ID}").text
    assert client.get(f"/history/{CONV_ID}?after=zzz").status_code == 200


def test_settings_labels(fakes: Fakes) -> None:
    fakes.settings_row = {
        "language": "pl",
        "voice": "v1",
        "system_prompt": PROMPT,
        "volume": 40,
        "retention_days": 30,
        "memory_retention_days": 7,
        "speech_cap_s": 20,
    }
    text = make_client(fakes).get("/settings").text
    assert PROMPT not in text
    assert "hunter2" not in text
    assert "db.example" not in text
    assert f"{len(PROMPT)} characters" in text
    rows = {r.split("</td>")[0].split("<td>")[-1]: r for r in text.split("<tr>")[1:]}
    assert "env" in rows["pipeline"]
    assert "not used yet" not in rows["pipeline"]
    assert "not used yet" not in rows["retention_days"]
    assert "not used yet" not in rows["voice"]
    assert "db" in rows["language"] and "db" in rows["volume"]
    assert "not used yet" not in rows["speech_cap_s"]
    assert "not used yet" not in text
    assert "No restart is needed." in text
    assert text.count(">db<") == 7


def test_hostile_turn_text(fakes: Fakes) -> None:
    fakes.turns = [turn("<script>alert(1)</script>")]
    text = make_client(fakes).get(f"/history/{CONV_ID}").text
    assert "&lt;script&gt;" in text
    assert "<script>" not in text


def test_pages_use_the_modules(fakes: Fakes) -> None:
    assert page_history.router.routes
    assert page_settings.router.routes
