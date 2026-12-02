"""QA gap cases of the admin login (issue #36). Test values only, no network."""

import logging
import string

import pytest
from web_auth_support import Clock, configure, load_settings

from ota_server.db.settings import DbSettings
from ota_server.web.auth_audit import AuditWriter
from ota_server.web.auth_sessions import SessionStore
from ota_server.web.auth_state import build_auth_state


def test_qa_121_session_ids_are_unique_and_long() -> None:
    """QA-121: 1,000 ids, all unique, at least 43 URL-safe characters."""
    store = SessionStore(Clock(), max_sessions=2000)
    ids = [store.create().id for _ in range(1000)]
    assert len(set(ids)) == 1000
    safe = set(string.ascii_letters + string.digits + "-_")
    assert all(len(i) >= 43 and set(i) <= safe for i in ids)


def test_qa_143_db_error_logs_class_only(caplog: pytest.LogCaptureFixture) -> None:
    """QA-143: the error message never reaches the log, the class name does."""

    def opener(_settings: DbSettings) -> object:
        raise RuntimeError("SECRET-DSN-xyz")

    settings = DbSettings(device_id="t", database_url="postgresql://u:p@localhost/db")  # type: ignore[arg-type]
    writer = AuditWriter(opener, settings)  # type: ignore[arg-type]
    with caplog.at_level(logging.DEBUG):
        writer.record("login_ok", "127.0.0.1")
    assert "RuntimeError" in caplog.text
    assert "SECRET-DSN-xyz" not in caplog.text


def test_qa_153_session_store_capped_and_swept() -> None:
    """QA-153: 100,000 logins stay under the cap; after 9 hours the sweep empties it."""
    clock = Clock(0.0)
    store = SessionStore(clock)
    for _ in range(100_000):
        store.create()
        assert len(store) <= 64
    clock.now += 9 * 3600
    assert store.sweep() == 64
    assert len(store) == 0


def test_qa_152_restart_ends_sessions_and_lockouts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pytest.TempPathFactory
) -> None:
    """QA-152 (automated part): a new process state holds no session and no lock."""
    configure(monkeypatch, tmp_path)  # type: ignore[arg-type]
    settings = load_settings()
    first = build_auth_state(settings)
    sid = first.sessions.create().id
    for _ in range(5):
        first.throttle.record_failure("127.0.0.1")
    assert first.throttle.check("127.0.0.1") > 0
    second = build_auth_state(settings)
    assert second.sessions.get(sid) is None
    assert second.throttle.check("127.0.0.1") == 0
