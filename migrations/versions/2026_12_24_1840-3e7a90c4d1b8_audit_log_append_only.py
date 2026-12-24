"""the app cannot rewrite the audit log

The app only adds to admin_actions and reads it. With UPDATE and DELETE, whoever got hold of its
database password could hide what they did. The role is made by ops/postgres/app-role.sql, which
development and tests never run.

Revision ID: 3e7a90c4d1b8
Revises: f8754100da74
Create Date: 2026-12-24 18:40:00.000000

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = '3e7a90c4d1b8'
down_revision: Union[str, Sequence[str], None] = 'f8754100da74'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _if_the_role_exists(statement: str) -> None:
    op.execute(f"""
        DO $$ BEGIN
          IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'eventhub_app') THEN
            {statement};
          END IF;
        END $$
    """)


def upgrade() -> None:
    """Upgrade schema."""
    _if_the_role_exists("REVOKE UPDATE, DELETE ON admin_actions FROM eventhub_app")


def downgrade() -> None:
    """Downgrade schema."""
    _if_the_role_exists("GRANT UPDATE, DELETE ON admin_actions TO eventhub_app")
