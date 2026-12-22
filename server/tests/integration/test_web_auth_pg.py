"""Admin login audit against a real Postgres. Skipped without OTA_TEST_DATABASE_URL."""

from sqlalchemy import text

from ota_server.db.engine import connect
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
