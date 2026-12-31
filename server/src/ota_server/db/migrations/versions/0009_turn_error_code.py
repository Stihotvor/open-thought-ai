"""Keep why a turn failed: turn.error_code, on the assistant row.

A nullable column without a default: a catalog change only, no table rewrite. There is no list
of codes in a CHECK, so a new code in docs/protocol.md needs no migration.

Downgrade drops the codes. The rows of failed turns stay, with an empty reply.

Revision ID: 0009
Revises: 0008
"""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE turn ADD COLUMN error_code text")


def downgrade() -> None:
    op.execute("ALTER TABLE turn DROP COLUMN error_code")
