"""the app sees when the last backup ended

PostgreSQL keeps the history file of its last backup in pg_wal, and pg_ls_waldir() tells its time. The
worker warns when that is more than 26 hours ago (roadmap 5.5). The function lists names, sizes and
times of files there, and nothing of what is in them. The role is made by ops/postgres/app-role.sql,
which development and tests never run.

Revision ID: 9a4f0c6d21be
Revises: c41d7a9e52b8
Create Date: 2026-12-25 03:10:00.000000

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = '9a4f0c6d21be'
down_revision: Union[str, Sequence[str], None] = 'c41d7a9e52b8'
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
    _if_the_role_exists("GRANT EXECUTE ON FUNCTION pg_ls_waldir() TO eventhub_app")


def downgrade() -> None:
    """Downgrade schema."""
    _if_the_role_exists("REVOKE EXECUTE ON FUNCTION pg_ls_waldir() FROM eventhub_app")
