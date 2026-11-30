"""Swap the history index: add the id tiebreak, drop the old index (concurrently).

Revision ID: 0002
Revises: 0001
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

UPGRADE_STATEMENTS = (
    "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_conversation_last_activity_id "
    "ON conversation ((coalesce(ended_at, started_at)), id)",
    "DROP INDEX CONCURRENTLY IF EXISTS ix_conversation_last_activity",
)

DOWNGRADE_STATEMENTS = (
    "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_conversation_last_activity "
    "ON conversation ((coalesce(ended_at, started_at)))",
    "DROP INDEX CONCURRENTLY IF EXISTS ix_conversation_last_activity_id",
)


def _run(statements: tuple[str, ...]) -> None:
    with op.get_context().autocommit_block():
        for statement in statements:
            op.execute(statement)


def upgrade() -> None:
    _run(UPGRADE_STATEMENTS)


def downgrade() -> None:
    _run(DOWNGRADE_STATEMENTS)
