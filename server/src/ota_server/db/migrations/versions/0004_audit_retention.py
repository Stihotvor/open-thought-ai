"""Add settings.audit_retention_days and the purge_admin_audit function.

The app role may only INSERT and SELECT on admin_audit. The function is owned by the role that
runs the migration (the owner role) and runs as SECURITY DEFINER, so it may DELETE. The app role
gets EXECUTE only. The function never deletes a row younger than 30 days. The migration holds no
schema name: it runs with the schema on the search path.

Revision ID: 0004
Revises: 0003
"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

CREATE_FUNCTION = """
DO $$
BEGIN
    EXECUTE format($fn$
        CREATE FUNCTION %1$I.purge_admin_audit(p_batch integer, p_dry_run boolean DEFAULT false)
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
            RETURN v_rows;
        END
        $body$
    $fn$, current_schema());
END
$$
"""

GRANT_APP = """
DO $$
DECLARE app_role text := current_schema() || '_app';
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = app_role) THEN
        EXECUTE format(
            'GRANT EXECUTE ON FUNCTION purge_admin_audit(integer, boolean) TO %I', app_role
        );
    END IF;
END
$$
"""

UPGRADE_STATEMENTS = (
    "ALTER TABLE settings ADD COLUMN audit_retention_days integer NOT NULL DEFAULT 365",
    "ALTER TABLE settings ADD CONSTRAINT ck_settings_audit_retention_days "
    "CHECK (audit_retention_days BETWEEN 30 AND 3650)",
    CREATE_FUNCTION,
    "REVOKE ALL ON FUNCTION purge_admin_audit(integer, boolean) FROM PUBLIC",
    GRANT_APP,
)

DOWNGRADE_STATEMENTS = (
    "DROP FUNCTION IF EXISTS purge_admin_audit(integer, boolean)",
    "ALTER TABLE settings DROP COLUMN IF EXISTS audit_retention_days",
)


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
