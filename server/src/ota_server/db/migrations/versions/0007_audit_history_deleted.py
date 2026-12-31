"""Add the audit event history_deleted for "Forget everything".

The CHECK ck_admin_audit_event gains one event. The new CHECK is added NOT VALID and validated
afterwards, as in 0006. Downgrade refuses to run while rows with the new event exist.

Revision ID: 0007
Revises: 0006
"""

from alembic import op

revision = "0007"
down_revision = "0006"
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
)
NEW_EVENTS = ("history_deleted",)


def _swap_check(events: tuple[str, ...]) -> tuple[str, ...]:
    listed = ", ".join(f"'{e}'" for e in events)
    return (
        "ALTER TABLE admin_audit DROP CONSTRAINT ck_admin_audit_event",
        "ALTER TABLE admin_audit ADD CONSTRAINT ck_admin_audit_event "
        f"CHECK (event IN ({listed})) NOT VALID",
        "ALTER TABLE admin_audit VALIDATE CONSTRAINT ck_admin_audit_event",
    )


REFUSE_DOWNGRADE = """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM admin_audit WHERE event = 'history_deleted') THEN
        RAISE EXCEPTION 'downgrade refused: admin_audit holds history_deleted rows';
    END IF;
END
$$
"""


def upgrade() -> None:
    for statement in _swap_check((*BASE_EVENTS, *NEW_EVENTS)):
        op.execute(statement)


def downgrade() -> None:
    for statement in (REFUSE_DOWNGRADE, *_swap_check(BASE_EVENTS)):
        op.execute(statement)
