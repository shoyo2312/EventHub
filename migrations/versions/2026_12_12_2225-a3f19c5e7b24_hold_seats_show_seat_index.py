"""hold seats show seat index

Revision ID: a3f19c5e7b24
Revises: 6b4220795e2f
Create Date: 2026-12-12 22:25:00.000000

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'a3f19c5e7b24'
down_revision: Union[str, Sequence[str], None] = '6b4220795e2f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema. Blocks writes to hold_seats while it builds: do not run during a sale."""
    op.create_index('ix_hold_seats_show_seat', 'hold_seats', ['show_id', 'seat_id'])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_hold_seats_show_seat', table_name='hold_seats')
