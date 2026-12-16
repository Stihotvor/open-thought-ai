"""Add four audit events and settings.device_token_sha256 for the web write routes.

The CHECK ck_admin_audit_event gains settings_changed, token_regenerated, tool_deleted and
admin_unlocked (the 0005 list stays, including audit_purge). The new CHECK is added NOT VALID and
validated afterwards, in the one migration transaction. Lock levels: DROP and ADD CONSTRAINT take
ACCESS EXCLUSIVE on admin_audit, but only for a catalog change, and the transaction holds the lock
until commit. VALIDATE CONSTRAINT takes SHARE UPDATE EXCLUSIVE, so it does not block writes.
ADD COLUMN with a NULL default and a CHECK on the new column takes ACCESS EXCLUSIVE on settings
for a catalog change only (one row, no rewrite).

settings gains device_token_sha256 (NULL means: use the env token) and device_token_changed_at.
No GRANT changes: the app role keeps its table-level UPDATE on settings, which covers new columns,
and INSERT and SELECT only on admin_audit.

Downgrade refuses to run while rows with the four new events exist. Dropping the token columns
makes the gateway fall back to the env token, so a regenerated device needs re-provisioning.

Revision ID: 0006
Revises: 0005
"""

from alembic import op

revision = "0006"
down_revision = "0005"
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
)
NEW_EVENTS = ("settings_changed", "token_regenerated", "tool_deleted", "admin_unlocked")


def _swap_check(events: tuple[str, ...]) -> tuple[str, ...]:
    listed = ", ".join(f"'{e}'" for e in events)
    return (
        "ALTER TABLE admin_audit DROP CONSTRAINT ck_admin_audit_event",
        "ALTER TABLE admin_audit ADD CONSTRAINT ck_admin_audit_event "
        f"CHECK (event IN ({listed})) NOT VALID",
        "ALTER TABLE admin_audit VALIDATE CONSTRAINT ck_admin_audit_event",
    )


ADD_COLUMNS = (
    "ALTER TABLE settings ADD COLUMN device_token_sha256 text NULL "
    "CONSTRAINT ck_settings_device_token_sha256 CHECK (device_token_sha256 ~ '^[0-9a-f]{64}$')",
    "ALTER TABLE settings ADD COLUMN device_token_changed_at timestamptz NULL",
)

# The list repeats NEW_EVENTS as a plain literal, so no SQL text is built by formatting.
REFUSE_DOWNGRADE = """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM admin_audit WHERE event IN (
        'settings_changed', 'token_regenerated', 'tool_deleted', 'admin_unlocked')) THEN
        RAISE EXCEPTION 'downgrade refused: admin_audit holds rows with the 0006 events';
    END IF;
END
$$
"""

DROP_COLUMNS = (
    "ALTER TABLE settings DROP COLUMN device_token_changed_at",
    "ALTER TABLE settings DROP COLUMN device_token_sha256",
)


def upgrade() -> None:
    for statement in (*_swap_check((*BASE_EVENTS, *NEW_EVENTS)), *ADD_COLUMNS):
        op.execute(statement)


def downgrade() -> None:
    for statement in (REFUSE_DOWNGRADE, *DROP_COLUMNS, *_swap_check(BASE_EVENTS)):
        op.execute(statement)
