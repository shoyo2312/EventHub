"""orders and holds by show

Revision ID: 9c4f2ab7d1e6
Revises: 5b0e6d3f9a17
Create Date: 2026-12-24 01:24:11.274913

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = '9c4f2ab7d1e6'
down_revision: Union[str, Sequence[str], None] = '5b0e6d3f9a17'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.get_context().autocommit_block():
        # Each build waits for transactions older than itself; that wait blocks no query.
        op.execute("SET lock_timeout = 0")
        op.create_index('ix_orders_show_id', 'orders', ['show_id'], postgresql_concurrently=True)
        op.create_index('ix_holds_show_id', 'holds', ['show_id'], postgresql_concurrently=True)
        op.execute("SET lock_timeout = '3s'")


def downgrade() -> None:
    """Downgrade schema."""
    with op.get_context().autocommit_block():
        op.execute("SET lock_timeout = 0")
        op.drop_index('ix_holds_show_id', table_name='holds', postgresql_concurrently=True)
        op.drop_index('ix_orders_show_id', table_name='orders', postgresql_concurrently=True)
        op.execute("SET lock_timeout = '3s'")
