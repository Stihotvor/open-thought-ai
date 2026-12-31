"""POST /history/forget: the guards, the order of the steps and the audit row (fakes)."""

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from web_auth_support import HASH

from ota_server import gateway
from ota_server.config import Settings
from ota_server.db.settings import DbSettings
from ota_server.main import create_app
from ota_server.memory.store import StoreError
from ota_server.web import writes
from ota_server.web.auth_audit import AuditWriter
from ota_server.web.auth_deps import require_session
from ota_server.web.auth_sessions import Session


class Result:
    rowcount = 3


class FakeDb:
    """Records the statements and the memory clear in one list of steps."""

    def __init__(self) -> None:
        self.steps: list[str] = []
        self.audit: list[tuple[str, str]] = []
        self.fail_audit = False

    def execute(self, statement: Any, params: Any = None) -> Result:
        sql = str(statement)
        if sql.startswith("DELETE"):
            self.steps.append(sql)
        if "INSERT INTO admin_audit" in sql:
            if self.fail_audit:
                raise RuntimeError("audit down")
            self.audit.append((params["event"], params["detail"]))
        return Result()

    def commit(self) -> None:
        self.steps.append("commit")

    def rollback(self) -> None:
        self.steps.append("rollback")

    def close(self) -> None:
        pass


class FakeSession:
    def __init__(self, db: FakeDb) -> None:
        self.db = db

    async def forget(self) -> None:
        self.db.steps.append("memory")


class FakeFacts:
    """The long-term memory."""

    def __init__(self, db: FakeDb, fail: bool = False) -> None:
        self.db, self.fail = db, fail

    async def clear(self) -> None:
        self.db.steps.append("facts")
        if self.fail:
            raise StoreError("down")


class Env:
    def __init__(self, app: FastAPI, client: TestClient, db: FakeDb) -> None:
        self.app, self.client, self.db = app, client, db

    def session(self, age_s: float) -> None:
        auth_at = self.app.state.auth.clock() - age_s
        self.app.dependency_overrides[require_session] = lambda: Session(
            "sid", "test-csrf", 0.0, 0.0, auth_at
        )

    def post(self, **form: str) -> Any:
        return self.client.post(
            "/history/forget", data=form, headers={"Origin": "http://testserver"}
        )


GOOD = {"csrf": "test-csrf", "confirm": "yes"}


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Env:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OTA_DEVICE_ID", "test")
    monkeypatch.setenv("OTA_DEVICE_TOKEN_SHA256", "a" * 64)
    monkeypatch.setenv("OTA_WEB_ENABLED", "true")
    monkeypatch.setenv("OTA_ADMIN_PASSWORD_HASH", HASH)
    db = FakeDb()
    settings = DbSettings(device_id="test", database_url=SecretStr("postgresql://u:pw@h/d"))
    monkeypatch.setattr(writes, "db_settings", lambda: settings)
    monkeypatch.setattr(writes, "open_write", lambda _s: db)
    monkeypatch.setattr(gateway, "slot", gateway.SessionSlot())
    gateway.slot.sessions.add(FakeSession(db))  # type: ignore[arg-type]
    app = create_app(Settings())  # type: ignore[call-arg]
    app.state.auth.audit = AuditWriter(lambda _s: db, settings)  # type: ignore[arg-type,return-value]
    state = Env(app, TestClient(app, client=("127.0.0.1", 5000), follow_redirects=False), db)
    state.session(0)
    return state


def test_memory_goes_before_the_delete_and_one_commit_ends_it(env: Env) -> None:
    response = env.post(**GOOD)
    assert (response.status_code, response.headers["location"]) == (303, "/history")
    assert env.db.steps == ["memory", "DELETE FROM conversation", "commit"]
    assert env.db.audit == [("history_deleted", '{"deleted": 3}')]


def test_a_refused_request_changes_nothing(env: Env) -> None:
    assert env.post(confirm="yes").status_code == 403  # no CSRF token
    assert env.post(csrf="test-csrf").status_code == 422  # box not ticked
    env.session(1000)
    response = env.post(**GOOD)
    assert (response.status_code, response.headers["location"]) == (
        303,
        "/reauth?next=%2Fhistory",
    )
    assert env.db.steps == ["commit"]  # the audit row of the CSRF refusal only
    assert [event for event, _ in env.db.audit] == ["csrf_rejected"]


def test_an_audit_failure_rolls_the_delete_back(env: Env) -> None:
    env.db.fail_audit = True
    assert env.post(**GOOD).status_code == 503
    assert env.db.steps[-1] == "rollback" and "commit" not in env.db.steps


def test_long_term_memory_is_cleared_too(env: Env) -> None:
    env.app.state.memory = FakeFacts(env.db)
    assert env.post(**GOOD).status_code == 303
    assert env.db.steps == ["memory", "facts", "DELETE FROM conversation", "commit"]


def test_facts_that_stay_are_not_reported_as_forgotten(env: Env) -> None:
    env.app.state.memory = FakeFacts(env.db, fail=True)
    response = env.post(**GOOD)
    assert response.status_code == 503
    assert "long-term memory was not" in response.text
    assert env.db.steps[-2:] == ["DELETE FROM conversation", "commit"]
