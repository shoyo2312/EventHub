"""nothing for the failed deploy check

Changes nothing. It came with a release that failed on purpose, to see staging go back to the
release before it with the database already ahead (roadmap 4.6). Keep the file: databases name
this revision, and Alembic stops at one it cannot find.

Revision ID: f8754100da74
Revises: 9c4f2ab7d1e6
Create Date: 2026-12-24 17:20:05.556340

"""
from typing import Sequence, Union


# revision identifiers, used by Alembic.
revision: str = 'f8754100da74'
down_revision: Union[str, Sequence[str], None] = '9c4f2ab7d1e6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
