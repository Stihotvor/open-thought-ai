"""load_voice_settings and DEFAULT_VOICE_SETTINGS, with a fake engine (no Postgres)."""

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from ota_server.db import voice_settings as vs
from ota_server.db.settings import DbSettings
from ota_server.db.voice_settings import (
    DEFAULT_VOICE_SETTINGS,
    VoiceSettingsError,
    load_voice_settings,
)

NOW = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)
MIGRATION = next(
    (Path(vs.__file__).parent / "migrations" / "versions").glob("0001*.py")
).read_text()


class FakeResult:
    def __init__(self, row: Any) -> None:
        self.row = row

    def first(self) -> Any:
        return self.row


class FakeConnection:
    def __init__(self, outcome: Any, queries: list[str]) -> None:
        self.outcome, self.queries = outcome, queries

    def __enter__(self) -> "FakeConnection":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def execute(self, statement: Any) -> FakeResult:
        self.queries.append(str(statement))
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return FakeResult(self.outcome)


class FakeEngine:
    def __init__(self, outcome: Any, queries: list[str]) -> None:
        self.outcome, self.queries = outcome, queries

    def connect(self) -> FakeConnection:
        return FakeConnection(self.outcome, self.queries)


def fake(monkeypatch: pytest.MonkeyPatch, outcome: Any) -> list[str]:
    queries: list[str] = []
    monkeypatch.setattr(vs, "make_engine", lambda _s: FakeEngine(outcome, queries))
    return queries


def db(url: str | None = "postgresql://u:p@h/d") -> DbSettings:
    return DbSettings(device_id="dev1", database_url=url)  # type: ignore[arg-type]


def column_default(name: str) -> str:
    match = re.search(rf"\b{name} \w+ NOT NULL DEFAULT '?(\w*)'?", MIGRATION)
    assert match
    return match.group(1)


def test_defaults_match_the_migration() -> None:
    d = DEFAULT_VOICE_SETTINGS
    assert d.language == column_default("language")
    assert d.voice == column_default("voice")
    assert d.system_prompt == column_default("system_prompt")
    assert d.volume == int(column_default("volume"))
    assert d.speech_cap_s == int(column_default("speech_cap_s"))
    assert d.source == "default"
    assert d.updated_at is None


def test_row_is_mapped(monkeypatch: pytest.MonkeyPatch) -> None:
    fake(monkeypatch, ("pl", "x", "be kind", 30, NOW, 90))
    result = load_voice_settings(db())
    assert (result.language, result.voice, result.system_prompt, result.volume) == (
        "pl",
        "x",
        "be kind",
        30,
    )
    assert result.speech_cap_s == 90
    assert result.source == "db"
    assert result.updated_at == NOW


def test_no_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    queries = fake(monkeypatch, ("pl", "x", "", 30, NOW, 60))
    assert load_voice_settings(db(None)) is DEFAULT_VOICE_SETTINGS
    assert queries == []


def test_missing_row(monkeypatch: pytest.MonkeyPatch) -> None:
    fake(monkeypatch, None)
    with pytest.raises(VoiceSettingsError):
        load_voice_settings(db())


def test_database_error(monkeypatch: pytest.MonkeyPatch) -> None:
    class DriverError(Exception):
        pass

    fake(monkeypatch, DriverError("password=secret"))
    with pytest.raises(VoiceSettingsError) as info:
        load_voice_settings(db())
    assert "DriverError" in str(info.value)
    assert "secret" not in str(info.value)


def test_invalid_value(monkeypatch: pytest.MonkeyPatch) -> None:
    fake(monkeypatch, ("en", "", "", 101, NOW, 60))
    with pytest.raises(VoiceSettingsError, match="volume"):
        load_voice_settings(db())


@pytest.mark.parametrize("value", [4, 601, True, None])
def test_invalid_speech_cap(monkeypatch: pytest.MonkeyPatch, value: Any) -> None:
    fake(monkeypatch, ("en", "", "", 50, NOW, value))
    with pytest.raises(VoiceSettingsError, match="speech_cap_s"):
        load_voice_settings(db())


def test_prompt_too_long(monkeypatch: pytest.MonkeyPatch) -> None:
    prompt = "secretprompt" + "a" * 1989
    assert len(prompt) == 2001
    fake(monkeypatch, ("en", "", prompt, 50, NOW, 60))
    with pytest.raises(VoiceSettingsError) as info:
        load_voice_settings(db())
    assert "system_prompt" in str(info.value)
    assert "secretprompt" not in str(info.value)
