"""write_transaction: strict audit, rollback, 503 mapping, CSRF and Origin on the route."""

import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import Connection, text
from web_auth_support import bypass_session, configure, make_app, make_client

from ota_server.db.settings import DbSettings
from ota_server.web import writes
from ota_server.web.auth_audit import AuditWriter
from ota_server.web.writes import UNAVAILABLE_TEXT, write_deps, write_transaction

FORM = {"csrf": "test-csrf"}
GOOD_ORIGIN = {"Origin": "http://testserver"}


class FakeDb:
    """One row and the audit table, with commit and rollback like a transaction."""

    def __init__(self, fail_audit: bool = False) -> None:
        self.value = "old"
        self.audit: list[dict[str, Any]] = []
        self.fail_audit = fail_audit
        self.pending_value: str | None = None
        self.pending_audit: list[dict[str, Any]] = []
        self.closed = False

    def execute(self, statement: Any, params: Any = None) -> None:
        sql = str(statement)
        if sql.startswith("UPDATE"):
            self.pending_value = params["value"]
        elif "INSERT INTO admin_audit" in sql:
            if self.fail_audit:
                raise RuntimeError("audit down: secret-detail")
            self.pending_audit.append(dict(params))

    def commit(self) -> None:
        if self.pending_value is not None:
            self.value = self.pending_value
        self.audit += self.pending_audit
        self.rollback()

    def rollback(self) -> None:
        self.pending_value = None
        self.pending_audit = []

    def close(self) -> None:
        self.closed = True


def as_conn(db: FakeDb) -> Connection:
    return cast(Connection, db)


def build(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, db: FakeDb, with_url: bool = True
) -> tuple[FastAPI, TestClient]:
    configure(monkeypatch, tmp_path)
    app, auth, _audit = make_app()
    auth.audit = AuditWriter(lambda _s: db, DbSettings(device_id="test"))  # type: ignore[arg-type,return-value]
    url = "postgresql://u:pw@h/d" if with_url else None
    secret = SecretStr(url) if url else None
    settings = DbSettings(device_id="test", database_url=secret)
    monkeypatch.setattr(writes, "db_settings", lambda: settings)
    monkeypatch.setattr(writes, "open_write", lambda _s: db)
    bypass_session(app)

    @app.post("/settings/probe", dependencies=write_deps)
    def probe(request: Request) -> dict[str, str]:
        with write_transaction(request, "settings_changed", {"keys": "language,volume"}) as conn:
            conn.execute(_update(), {"value": "new"})
        return {"ok": "yes"}

    @app.post("/settings/denied", dependencies=write_deps)
    def denied(request: Request) -> None:
        with write_transaction(request, "settings_changed") as conn:
            conn.execute(_update(), {"value": "new"})
            raise HTTPException(status_code=404, detail="Not found")

    @app.post("/settings/boom", dependencies=write_deps)
    def boom(request: Request) -> None:
        with write_transaction(request, "settings_changed"):
            raise RuntimeError("secret-detail")

    return app, make_client(app)


def _update() -> Any:
    return text("UPDATE t SET v = :value")


def post(client: TestClient, path: str) -> Any:
    return client.post(path, data=FORM, headers=GOOD_ORIGIN)


@pytest.fixture
def db() -> Iterator[FakeDb]:
    yield FakeDb()


def test_success_commits_change_and_audit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, db: FakeDb
) -> None:
    _app, client = build(monkeypatch, tmp_path, db)
    response = post(client, "/settings/probe")
    assert response.status_code == 200
    assert db.value == "new"
    assert len(db.audit) == 1 and db.audit[0]["event"] == "settings_changed"
    assert db.closed


def test_audit_failure_rolls_back_503(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    db = FakeDb(fail_audit=True)
    _app, client = build(monkeypatch, tmp_path, db)
    response = post(client, "/settings/probe")
    assert response.status_code == 503
    assert response.json() == {"detail": UNAVAILABLE_TEXT}
    assert db.value == "old" and db.audit == []


def test_http_exception_passes_through_with_rollback(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, db: FakeDb
) -> None:
    _app, client = build(monkeypatch, tmp_path, db)
    response = post(client, "/settings/denied")
    assert response.status_code == 404
    assert db.value == "old" and db.audit == []


def test_other_error_is_503(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, db: FakeDb) -> None:
    _app, client = build(monkeypatch, tmp_path, db)
    response = post(client, "/settings/boom")
    assert response.status_code == 503 and db.audit == []


def test_no_database_503(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, db: FakeDb) -> None:
    _app, client = build(monkeypatch, tmp_path, db, with_url=False)
    response = post(client, "/settings/probe")
    assert response.status_code == 503
    assert db.value == "old" and not db.closed


def test_503_text_has_no_error_detail(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    db = FakeDb(fail_audit=True)
    _app, client = build(monkeypatch, tmp_path, db)
    with caplog.at_level(logging.DEBUG):
        response = post(client, "/settings/probe")
    assert "secret-detail" not in response.text
    assert "secret-detail" not in caplog.text and "RuntimeError" in caplog.text


def test_detail_allowlist_drops_values() -> None:
    db = FakeDb()
    writer = AuditWriter(lambda _s: db, DbSettings(device_id="test"))  # type: ignore[arg-type,return-value]
    writer.record_strict(
        as_conn(db),
        "settings_changed",
        "10.0.0.1",
        {"keys": "language,volume", "value": "x"},
    )
    assert db.pending_audit[0]["detail"] == '{"keys": "language,volume"}'


def test_record_strict_raises_on_unknown_event() -> None:
    db = FakeDb()
    writer = AuditWriter(lambda _s: db, DbSettings(device_id="test"))  # type: ignore[arg-type,return-value]
    with pytest.raises(ValueError):
        writer.record_strict(as_conn(db), "nope", None)


def test_foreign_origin_rejected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, db: FakeDb
) -> None:
    _app, client = build(monkeypatch, tmp_path, db)
    response = client.post("/settings/probe", data=FORM, headers={"Origin": "http://evil.example"})
    assert response.status_code == 403
    assert db.value == "old" and db.audit == []


def test_missing_csrf_rejected(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, db: FakeDb) -> None:
    _app, client = build(monkeypatch, tmp_path, db)
    response = client.post("/settings/probe", data={"csrf": "wrong"}, headers=GOOD_ORIGIN)
    assert response.status_code == 403 and db.value == "old"
