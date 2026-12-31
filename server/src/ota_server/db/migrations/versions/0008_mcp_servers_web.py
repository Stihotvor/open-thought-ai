"""Let the web page manage MCP servers: mcp_server.timeout_s and four audit events.

A row with a non-empty url is managed on the web page. The registry sync writes url '' for the
servers of the servers file, so no extra column tells them apart.

timeout_s has a constant default: a catalog change only, no table rewrite. The CHECK
ck_admin_audit_event is swapped as in 0006 (NOT VALID, then VALIDATE).

Downgrade refuses to run while rows with the four new events exist.

Revision ID: 0008
Revises: 0007
"""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

BASE_EVENTS = (
    "login_ok",
    "login_failed",
    "lockout",
    "logout",
    "reauth_ok",
    "reauth_failed",
    "csrf_rejected",
    "audit_purge",
    "settings_changed",
    "token_regenerated",
    "tool_deleted",
    "admin_unlocked",
    "history_deleted",
)
NEW_EVENTS = (
    "mcp_server_added",
    "mcp_server_changed",
    "mcp_server_deleted",
    "mcp_tools_changed",
)


def _swap_check(events: tuple[str, ...]) -> tuple[str, ...]:
    listed = ", ".join(f"'{e}'" for e in events)
    return (
        "ALTER TABLE admin_audit DROP CONSTRAINT ck_admin_audit_event",
        "ALTER TABLE admin_audit ADD CONSTRAINT ck_admin_audit_event "
        f"CHECK (event IN ({listed})) NOT VALID",
        "ALTER TABLE admin_audit VALIDATE CONSTRAINT ck_admin_audit_event",
    )


ADD_COLUMN = (
    "ALTER TABLE mcp_server ADD COLUMN timeout_s int NOT NULL DEFAULT 10 "
    "CONSTRAINT ck_mcp_server_timeout_s CHECK (timeout_s BETWEEN 1 AND 60)"
)
DROP_COLUMN = "ALTER TABLE mcp_server DROP COLUMN timeout_s"

# The list repeats NEW_EVENTS as a plain literal, so no SQL text is built by formatting.
REFUSE_DOWNGRADE = """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM admin_audit WHERE event IN (
        'mcp_server_added', 'mcp_server_changed', 'mcp_server_deleted', 'mcp_tools_changed')) THEN
        RAISE EXCEPTION 'downgrade refused: admin_audit holds rows with the 0008 events';
    END IF;
END
$$
"""


def upgrade() -> None:
    for statement in (*_swap_check((*BASE_EVENTS, *NEW_EVENTS)), ADD_COLUMN):
        op.execute(statement)


def downgrade() -> None:
    for statement in (REFUSE_DOWNGRADE, DROP_COLUMN, *_swap_check(BASE_EVENTS)):
        op.execute(statement)
