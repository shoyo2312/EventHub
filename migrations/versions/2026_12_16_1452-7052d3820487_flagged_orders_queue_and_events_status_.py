"""flagged orders queue and events status index

Revision ID: 7052d3820487
Revises: 838e580c5394
Create Date: 2026-12-16 14:52:21.921820

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '7052d3820487'
down_revision: Union[str, Sequence[str], None] = '838e580c5394'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


FLAGGED = sa.text("status IN ('NEEDS_REVIEW', 'NEEDS_REFUND')")


def upgrade() -> None:
    """Upgrade schema. Blocks writes to orders and events while it builds (~0.1 s at 2M orders)."""
    # New index first, old one dropped last: DROP INDEX locks out reads until commit.
    op.create_index('ix_orders_flagged_queue', 'orders', ['created_at', 'id'],
                    postgresql_where=FLAGGED)
    op.create_index('ix_events_status_created', 'events', ['status', 'created_at', 'id'])
    op.drop_index('ix_orders_flagged', table_name='orders')
    op.drop_index('ix_events_review_queue', table_name='events')


def downgrade() -> None:
    """Downgrade schema."""
    op.create_index('ix_orders_flagged', 'orders', ['status'], postgresql_where=FLAGGED)
    op.create_index('ix_events_review_queue', 'events', ['created_at'],
                    postgresql_where=sa.text("status = 'PENDING_REVIEW'"))
    op.drop_index('ix_orders_flagged_queue', table_name='orders')
    op.drop_index('ix_events_status_created', table_name='events')
