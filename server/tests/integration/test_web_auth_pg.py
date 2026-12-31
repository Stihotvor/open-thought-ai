"""Admin login audit against a real Postgres. Skipped without OTA_TEST_DATABASE_URL."""

from sqlalchemy import text

from ota_server.db.engine import connect
from ota_server.web.audit_limit import ROWS_PER_WINDOW, FailureAuditLimiter
from ota_server.web.auth_audit import AuditWriter

from .pg_support import AppInstance

EVENTS = ["login_ok", "login_failed", "lockout", "logout", "reauth_ok", "reauth_failed"]


def test_qa_139_six_audit_rows(app_instance: AppInstance) -> None:
    """QA-139: six events from 127.0.0.1 give six clean rows."""
    writer = AuditWriter(connect, app_instance.app)
    for event in EVENTS:
        writer.record(event, "127.0.0.1", {"reason": "test", "password": "Tr0ub4dor-test-9"})
    conn = connect(app_instance.app)
    try:
        rows = conn.execute(
            text(
                "SELECT event, host(client_ip), ts IS NOT NULL, detail::text "
                f"FROM {app_instance.schema}.admin_audit ORDER BY id"
            )
        ).all()
    finally:
        conn.close()
    assert [r[0] for r in rows] == EVENTS
    for row in rows:
        assert row[1] == "127.0.0.1"
        assert row[2] is True
        assert "Tr0ub4dor" not in row[3] and "password" not in row[3]


def test_failure_flood_is_capped_and_countable(app_instance: AppInstance) -> None:
    """The summary row passes the table's CHECK and the documented SQL finds every attempt."""
    limiter = FailureAuditLimiter(lambda: 0.0)
    writer = AuditWriter(connect, app_instance.app)
    for _ in range(ROWS_PER_WINDOW + 30):
        if limiter.admit("login_failed", "127.0.0.1"):
            writer.record("login_failed", "127.0.0.1", {"reason": "bad_password"})
    for summary in limiter.take(everything=True):
        writer.record(summary.event, summary.ip, summary.detail)
    conn = connect(app_instance.app)
    try:
        rows, attempts = conn.execute(
            text(
                "SELECT count(*), sum(coalesce((detail->>'count')::int, 1)) "
                f"FROM {app_instance.schema}.admin_audit WHERE event = 'login_failed'"
            )
        ).one()
    finally:
        conn.close()
    assert (rows, attempts) == (ROWS_PER_WINDOW + 1, ROWS_PER_WINDOW + 30)
