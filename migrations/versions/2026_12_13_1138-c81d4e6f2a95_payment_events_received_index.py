"""payment events received index

Revision ID: c81d4e6f2a95
Revises: a3f19c5e7b24
Create Date: 2026-12-13 11:38:29.479896

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'c81d4e6f2a95'
down_revision: Union[str, Sequence[str], None] = 'a3f19c5e7b24'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema. Blocks writes to payment_events while it builds: do not run during a sale."""
    op.create_index('ix_payment_events_received', 'payment_events', ['received_at', 'id'])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_payment_events_received', table_name='payment_events')
