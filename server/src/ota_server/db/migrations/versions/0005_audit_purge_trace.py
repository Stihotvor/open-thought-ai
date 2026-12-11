"""Let purge_admin_audit leave a trace: the event audit_purge.

The CHECK ck_admin_audit_event gains the event audit_purge. The function purge_admin_audit
inserts one audit_purge row in the same transaction as each batch that deleted rows. The row
holds the configured days, the effective days (never below 30) and the deleted count. The row is
younger than 30 days, so the function never deletes its own trace. The function keeps its owner
and its grants: CREATE OR REPLACE changes the body only.

Revision ID: 0005
Revises: 0004
"""

import importlib.util
from pathlib import Path

from alembic import op

revision = "0005"
down_revision = "0004"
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
)


def _check(events: tuple[str, ...]) -> str:
    listed = ", ".join(f"'{e}'" for e in events)
    return (
        f"ALTER TABLE admin_audit ADD CONSTRAINT ck_admin_audit_event CHECK (event IN ({listed}))"
    )


REPLACE_FUNCTION = """
DO $$
BEGIN
    EXECUTE format($fn$
        CREATE OR REPLACE FUNCTION %1$I.purge_admin_audit(
            p_batch integer, p_dry_run boolean DEFAULT false)
        RETURNS bigint LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = %1$I, pg_temp
        AS $body$
        DECLARE
            v_days integer;
            v_cutoff timestamptz;
            v_rows bigint;
        BEGIN
            SELECT audit_retention_days INTO v_days FROM %1$I.settings LIMIT 1;
            IF NOT FOUND THEN
                RETURN NULL;
            END IF;
            v_cutoff := now() - make_interval(days => greatest(v_days, 30));
            IF p_dry_run THEN
                SELECT count(*) INTO v_rows FROM (
                    SELECT 1 FROM %1$I.admin_audit WHERE ts < v_cutoff LIMIT 100000
                ) AS v_old;
                RETURN v_rows;
            END IF;
            DELETE FROM %1$I.admin_audit WHERE id IN (
                SELECT id FROM %1$I.admin_audit WHERE ts < v_cutoff
                ORDER BY ts LIMIT least(greatest(coalesce(p_batch, 1), 1), 500)
                FOR UPDATE SKIP LOCKED);
            GET DIAGNOSTICS v_rows = ROW_COUNT;
            IF v_rows > 0 THEN
                INSERT INTO %1$I.admin_audit (event, detail) VALUES ('audit_purge',
                    jsonb_build_object('days', v_days,
                                       'effective_days', greatest(v_days, 30),
                                       'deleted', v_rows));
            END IF;
            RETURN v_rows;
        END
        $body$
    $fn$, current_schema());
END
$$
"""

UPGRADE_STATEMENTS = (
    "ALTER TABLE admin_audit DROP CONSTRAINT ck_admin_audit_event",
    _check((*BASE_EVENTS, "audit_purge")),
    REPLACE_FUNCTION,
)


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    # The old CHECK refuses audit_purge rows, so the trace rows go first (the owner may DELETE).
    # The 0004 function comes back by DROP and CREATE, so the grants are set again.
    path = Path(__file__).with_name("0004_audit_retention.py")
    spec = importlib.util.spec_from_file_location("migration_0004", path)
    # Type narrowing only: the 0004 file sits next to this one.
    assert spec is not None and spec.loader is not None  # nosec B101
    previous = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(previous)
    for statement in (
        "DROP FUNCTION IF EXISTS purge_admin_audit(integer, boolean)",
        "DELETE FROM admin_audit WHERE event = 'audit_purge'",
        "ALTER TABLE admin_audit DROP CONSTRAINT ck_admin_audit_event",
        _check(BASE_EVENTS),
        previous.CREATE_FUNCTION,
        "REVOKE ALL ON FUNCTION purge_admin_audit(integer, boolean) FROM PUBLIC",
        previous.GRANT_APP,
    ):
        op.execute(statement)
