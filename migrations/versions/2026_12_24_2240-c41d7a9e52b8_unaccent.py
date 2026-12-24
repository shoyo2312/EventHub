"""unaccent, so a search without accents finds the title

Revision ID: c41d7a9e52b8
Revises: 89cb5abf0c5f
Create Date: 2026-12-24 22:40:00.000000

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'c41d7a9e52b8'
down_revision: Union[str, Sequence[str], None] = '89cb5abf0c5f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.execute("CREATE EXTENSION IF NOT EXISTS unaccent")


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("DROP EXTENSION unaccent")
