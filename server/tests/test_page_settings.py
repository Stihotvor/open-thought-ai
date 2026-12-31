"""Settings edit form (T4): validation, 303 redirect, one audit row, banner (fakes, no database)."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import Connection
from web_auth_support import HASH, bypass_session

from ota_server.config import Settings
from ota_server.db.settings import DbSettings
from ota_server.db.settings_write import update_settings
from ota_server.main import create_app
from ota_server.web import page_data, queries, writes
from ota_server.web.auth_audit import AuditWriter
from ota_server.web.forms import SettingsError, parse_settings_form

BASE = datetime(2026, 1, 1, tzinfo=UTC)
DIGEST = "0" * 64
ORIGIN = {"Origin": "http://testserver"}
PROMPT = "SECRET-PROMPT-TEXT"
ROW: dict[str, Any] = {
    "language": "en",
    "voice": "",
    "system_prompt": PROMPT,
    "volume": 50,
    "retention_days": 90,
    "memory_retention_days": 365,
    "speech_cap_s": 60,
    "updated_at": BASE,
}


class Result:
    def __init__(self, row: dict[str, Any]) -> None:
        self.row = row

    def mappings(self) -> "Result":
        return self

    def first(self) -> dict[str, Any]:
        return self.row


class FakeDb:
    """The settings row and the audit table, committed or rolled back together."""

    def __init__(self) -> None:
        self.row = dict(ROW)
        self.audit: list[dict[str, Any]] = []
        self.updates: list[str] = []
        self.pending: dict[str, Any] = {}
        self.pending_audit: list[dict[str, Any]] = []
        self.fail_audit = False

    def execute(self, statement: Any, params: Any = None) -> Result:
        sql = str(statement)
        if sql.startswith("SELECT"):
            return Result(self.row)
        if sql.startswith("UPDATE"):
            self.updates.append(sql)
            self.pending = {k: v for k, v in dict(params).items()}
        elif "INSERT INTO admin_audit" in sql:
            if self.fail_audit:
                raise RuntimeError("audit down")
            self.pending_audit.append(dict(params))
        return Result({})

    def commit(self) -> None:
        self.row.update(self.pending)
        self.audit += self.pending_audit
        self.rollback()

    def rollback(self) -> None:
        self.pending = {}
        self.pending_audit = []

    def close(self) -> None:
        pass


class Env:
    def __init__(self, db: FakeDb) -> None:
        self.db = db
        self.client: TestClient | None = None
        self.app: FastAPI | None = None

    def app_state(self) -> Any:
        assert self.app is not None
        return self.app.state

    def client_get(self) -> Any:
        assert self.client is not None
        return self.client.get("/settings")


@pytest.fixture
def db() -> Iterator[FakeDb]:
    yield FakeDb()


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, db: FakeDb) -> Env:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OTA_DEVICE_ID", "test")
    monkeypatch.setenv("OTA_DEVICE_TOKEN_SHA256", DIGEST)
    monkeypatch.setenv("OTA_WEB_ENABLED", "true")
    monkeypatch.setenv("OTA_ADMIN_PASSWORD_HASH", HASH)
    monkeypatch.delenv("OTA_DATABASE_URL", raising=False)
    state = Env(db)
    settings = DbSettings(device_id="test", database_url=SecretStr("postgresql://u:pw@h/d"))
    monkeypatch.setattr(writes, "db_settings", lambda: settings)
    monkeypatch.setattr(writes, "open_write", lambda _s: db)
    monkeypatch.setattr(queries, "fetch_settings", lambda _c: dict(db.row))
    app: FastAPI = create_app(Settings())  # type: ignore[call-arg]
    app.state.auth.audit = AuditWriter(lambda _s: db, settings)  # type: ignore[arg-type,return-value]
    bypass_session(app)
    app.dependency_overrides[page_data.db_settings] = lambda: settings
    app.dependency_overrides[page_data.conn_factory] = lambda: _opener
    state.client = TestClient(app, client=("127.0.0.1", 5000), follow_redirects=False)
    state.app = app
    return state


def _opener(_settings: object) -> Any:
    from contextlib import nullcontext

    return nullcontext(object())


def post(env: Env, data: dict[str, str] | None, csrf: bool = True) -> Any:
    assert env.client is not None
    form = dict(data or {})
    if csrf:
        form["csrf"] = "test-csrf"
    return env.client.post("/settings", data=form, headers=ORIGIN)


def test_edit_redirects_303_and_updates_row(env: Env) -> None:
    response = post(env, {"language": "pl", "volume": "40"})
    assert response.status_code == 303
    assert response.headers["location"] == "/settings"
    assert env.db.row["language"] == "pl" and env.db.row["volume"] == 40
    assert "system_prompt" not in env.db.updates[0].split("WHERE")[0].split("SET")[1].replace(
        "updated_at", ""
    )


def test_one_audit_row_with_key_names_only(env: Env) -> None:
    post(env, {"language": "pl", "volume": "40", "voice": "secret-voice"})
    assert len(env.db.audit) == 1
    row = env.db.audit[0]
    assert row["event"] == "settings_changed"
    assert row["detail"] == '{"keys": "language,voice,volume"}'
    assert "pl" not in row["detail"].replace("language", "")
    assert "secret-voice" not in str(row)


@pytest.mark.parametrize(
    "bad",
    [
        {"volume": "101"},
        {"volume": "-1"},
        {"volume": "abc"},
        {"system_prompt": "x" * 2001},
        {"language": "de"},
        {"retention_days": "0"},
        {"retention_days": "3651"},
        {"memory_retention_days": "0"},
        {"speech_cap_s": "4"},
        {"speech_cap_s": "601"},
        {"voice": "v" * 101},
    ],
)
def test_validation_limits_422(env: Env, bad: dict[str, str]) -> None:
    response = post(env, {"language": "pl", **bad})
    assert response.status_code == 422
    assert env.db.row == ROW
    assert env.db.audit == [] and env.db.updates == []
    assert "x" * 2001 not in response.text


def test_missing_csrf_403(env: Env) -> None:
    response = post(env, {"language": "pl"}, csrf=False)
    assert response.status_code == 403
    assert env.db.row == ROW
    assert [r["event"] for r in env.db.audit] == ["csrf_rejected"]


def test_banner_names_only_the_values_that_do_not_run(env: Env) -> None:
    env.db.row.update(volume=70, voice="ola", retention_days=30)
    env.app_state().voice_settings = _loaded(BASE)
    assert "<strong>Restart needed</strong>: voice, volume." in env.client_get().text


def test_no_banner_when_the_running_values_are_the_saved_ones(env: Env) -> None:
    env.db.row.update(retention_days=30, updated_at=BASE + timedelta(seconds=5))
    env.app_state().voice_settings = _loaded(BASE)
    assert "Restart needed" not in env.client_get().text


def test_each_save_that_the_form_accepts_is_applied(env: Env) -> None:
    class Live:
        volumes: list[int] = []

        async def reload(self) -> None:
            self.volumes.append(env.db.row["volume"])  # the row is committed by now

    env.app_state().live_settings = Live()
    post(env, {"volume": "40"})
    post(env, {"volume": "40"})  # no change: a second save repairs a failed apply
    post(env, {"volume": "101"})
    env.db.fail_audit = True
    assert post(env, {"volume": "20"}).status_code == 503
    assert Live.volumes == [40, 40]


def test_no_change_writes_no_audit(env: Env) -> None:
    response = post(env, {"language": "en", "volume": "50", "retention_days": "90"})
    assert response.status_code == 303
    assert response.headers["location"] == "/settings"
    assert env.db.audit == [] and env.db.updates == []


def test_db_down_503(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    env.db.fail_audit = True
    response = post(env, {"language": "pl"})
    assert response.status_code == 503
    assert env.db.row == ROW and env.db.audit == []


def test_form_has_csrf_and_no_prompt_echo(env: Env) -> None:
    text = env.client_get().text
    assert '<input type="hidden" name="csrf" value="' in text
    assert "<script" not in text
    assert PROMPT not in text


def test_clear_prompt_checkbox_and_empty_keeps(env: Env) -> None:
    post(env, {"system_prompt": ""})
    assert env.db.updates == []
    post(env, {"system_prompt": "", "clear_system_prompt": "on"})
    assert env.db.row["system_prompt"] == ""


def test_the_longest_prompt_fits_with_line_breaks_and_any_letters(env: Env) -> None:
    """2000 characters as a browser posts them: CRLF line breaks, 6 or 12 bytes per letter."""
    for prompt in (("Кіт спить.\n" * 200)[:2000], "\U0001f600" * 2000):
        assert post(env, {"system_prompt": prompt.replace("\n", "\r\n")}).status_code == 303
        assert env.db.row["system_prompt"] == prompt


def test_parse_keeps_only_sent_fields() -> None:
    parsed = parse_settings_form(cast(Any, {"language": "uk", "volume": "7"}))
    assert parsed.values() == {"language": "uk", "volume": 7}


def test_parse_error_names_fields_not_values() -> None:
    with pytest.raises(SettingsError) as info:
        parse_settings_form(cast(Any, {"language": "de", "volume": "999"}))
    assert info.value.messages == ("language is not allowed", "volume must be 0 to 100")
    assert "de" not in " ".join(info.value.messages).replace("not allowed", "")


def test_update_settings_allowlist_and_changed() -> None:
    fake = FakeDb()
    changed = update_settings(cast(Connection, fake), {"volume": 10, "language": "en"})
    assert changed == ["volume"]
    assert "updated_at = now()" in fake.updates[0]
    with pytest.raises(ValueError):
        update_settings(cast(Connection, fake), {"device_token_sha256": "x"})
    assert len(fake.updates) == 1


def _loaded(updated_at: datetime | None) -> Any:
    from ota_server.db.voice_settings import VoiceSettings

    return VoiceSettings("en", "", PROMPT, 50, "db", updated_at)
