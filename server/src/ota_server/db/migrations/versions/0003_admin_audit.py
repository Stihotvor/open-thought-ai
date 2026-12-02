"""Add admin_audit: login and session events of the web UI (insert and select only).

The migration holds no schema name: it runs with the schema on the search path. The default
privileges set by ota-db-setup give the app role full DML on new tables, so this migration
revokes UPDATE, DELETE and TRUNCATE from the app role (named ota_<device_id>_app after the
current schema). If that role does not exist (dev, CI), nothing is revoked.

Revision ID: 0003
Revises: 0002
"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

EVENTS = (
    "login_ok",
    "login_failed",
    "lockout",
    "logout",
    "reauth_ok",
    "reauth_failed",
    "csrf_rejected",
)
_EVENT_LIST = ", ".join(f"'{e}'" for e in EVENTS)

REVOKE_APP_WRITES = """
DO $$
DECLARE app_role text := current_schema() || '_app';
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = app_role) THEN
        EXECUTE format('REVOKE UPDATE, DELETE, TRUNCATE ON admin_audit FROM %I', app_role);
    END IF;
END
$$
"""

UPGRADE_STATEMENTS = (
    f"""
    CREATE TABLE admin_audit (
        id bigserial NOT NULL,
        ts timestamptz NOT NULL DEFAULT now(),
        event text NOT NULL,
        client_ip inet,
        detail jsonb NOT NULL DEFAULT '{{}}'::jsonb,
        CONSTRAINT pk_admin_audit PRIMARY KEY (id),
        CONSTRAINT ck_admin_audit_event CHECK (event IN ({_EVENT_LIST}))
    )
    """,
    "CREATE INDEX ix_admin_audit_ts ON admin_audit (ts)",
    REVOKE_APP_WRITES,
)

DOWNGRADE_STATEMENTS = ("DROP TABLE IF EXISTS admin_audit",)


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
