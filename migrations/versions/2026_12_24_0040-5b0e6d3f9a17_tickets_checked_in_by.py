"""tickets checked in by

Revision ID: 5b0e6d3f9a17
Revises: 362f64ba5e4d
Create Date: 2026-12-24 00:40:12.418306

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = '5b0e6d3f9a17'
down_revision: Union[str, Sequence[str], None] = '362f64ba5e4d'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # One statement, so PostgreSQL knows the new column is all NULL and reads no row to check the key.
    # add_column() with a ForeignKey sends two, or with inline_references drops the key's name.
    op.execute(
        "ALTER TABLE tickets ADD COLUMN checked_in_by uuid"
        " CONSTRAINT fk_tickets_checked_in_by_users REFERENCES users (id) ON DELETE RESTRICT"
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('tickets', 'checked_in_by')
