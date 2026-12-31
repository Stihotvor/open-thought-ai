"""Web pages T3: page models (cursor, paging, truncation, settings without secrets)."""

import dataclasses
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from ota_server.config import Settings
from ota_server.web import views

BASE = datetime(2026, 1, 1, tzinfo=UTC)


def conv_rows(n: int) -> list[dict[str, Any]]:
    return [
        {
            "id": uuid.UUID(int=i),
            "started_at": BASE,
            "ended_at": None,
            "last_activity": BASE + timedelta(microseconds=n - i),
        }
        for i in range(n)
    ]


def test_bad_cursor_gives_page_one() -> None:
    assert views.decode_cursor("not-a-cursor") is None
    assert views.decode_cursor(None) is None
    assert views.decode_cursor("") is None


def test_cursor_round_trip() -> None:
    ts = BASE + timedelta(microseconds=5)
    ident = uuid.UUID(int=9)
    token = views.encode_cursor(ts, ident)
    assert views.decode_cursor(token) == (ts.isoformat(), str(ident))


def test_next_page_flag() -> None:
    rows = conv_rows(51)
    page = views.build_history_page(rows)
    assert len(page.items) == 50
    assert page.next_cursor == views.encode_cursor(rows[49]["last_activity"], rows[49]["id"])


def test_last_page_has_no_cursor() -> None:
    page = views.build_history_page(conv_rows(50))
    assert len(page.items) == 50
    assert page.next_cursor is None


def turn_row(content: str | None, ident: int = 1) -> dict[str, Any]:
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


def test_long_content_cut() -> None:
    turn = views.build_turn(turn_row("x" * 501))
    assert len(turn.text) == 500
    assert turn.truncated is True
    short = views.build_turn(turn_row("x" * 500))
    assert len(short.text) == 500
    assert short.truncated is False
    assert views.build_turn(turn_row(None)).text == ""


def test_turn_details() -> None:
    calls = [{"name": "a__b", "result": "ok"}, {"name": "c__d", "result": "tool_error"}]
    values = {"latency_ms": 1240, "provider_model": "m1", "tool_calls": calls}
    turn = views.build_turn({**turn_row("Hi."), **values, "error_code": "tts_failed"})
    assert turn.error == "tts_failed"
    assert turn.details == (
        "First sound after 1.2 s",
        "Model: m1",
        "Tools: a__b (ok), c__d (tool_error)",
    )
    assert views.build_turn(turn_row("Hi.")).details == ()


def test_turn_page_flag() -> None:
    page = views.build_turn_page([turn_row("a", i) for i in range(1, 52)])
    assert len(page.items) == 50
    assert page.next_after == 50


def flatten(value: Any) -> list[Any]:
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return [x for f in dataclasses.fields(value) for x in flatten(getattr(value, f.name))]
    if isinstance(value, (list, tuple)):
        return [x for v in value for x in flatten(v)]
    return [value]


def test_settings_view_holds_no_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTA_DATABASE_URL", "postgresql://u:pw@db/x")
    env = Settings(device_id="test", device_token_sha256="0" * 64)
    row = {
        "language": "en",
        "voice": "v",
        "system_prompt": "TOP SECRET PROMPT",
        "volume": 50,
        "retention_days": 90,
        "memory_retention_days": 365,
        "speech_cap_s": 60,
    }
    view = views.build_settings_view(env, row)
    texts = [str(x) for x in flatten(view)]
    assert not any("postgresql" in t or "pw@" in t or "TOP SECRET" in t for t in texts)
    prompt = next(i for i in view.items if i.name == "system_prompt")
    assert prompt.value == "17 characters"
    assert prompt.source == "db"
    db_used = [i.name for i in view.items if i.source == "db" and i.status == "used"]
    assert db_used == [
        "language",
        "voice",
        "system_prompt",
        "volume",
        "retention_days",
        "memory_retention_days",
        "speech_cap_s",
    ]
    unused = [i.name for i in view.items if i.status == "not used yet"]
    assert unused == []
    assert all(i.status == "used" for i in view.items if i.source == "env")
    assert "pipeline" in [i.name for i in view.items]
    assert {i.source for i in view.items} == {"env", "db"}


def test_settings_view_without_row() -> None:
    env = Settings(device_id="test", device_token_sha256="0" * 64)
    view = views.build_settings_view(env, None)
    assert {i.source for i in view.items} == {"env"}


def test_env_fields_hold_only_pipeline() -> None:
    assert views.ENV_FIELDS == ("pipeline",)
    env = Settings(device_id="test", device_token_sha256="0" * 64)
    row: dict[str, Any] = {k: 1 for k in views.DB_FIELDS}
    row["system_prompt"] = "secret text"
    view = views.build_settings_view(env, row)
    for name in ("language", "voice", "system_prompt", "volume"):
        assert [i.source for i in view.items if i.name == name] == ["db"]
    prompt = next(i for i in view.items if i.name == "system_prompt")
    assert prompt.value == "11 characters"
