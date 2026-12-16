"""payment events bank reference

Revision ID: 838e580c5394
Revises: c81d4e6f2a95
Create Date: 2026-12-16 14:37:01.762610

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = '838e580c5394'
down_revision: Union[str, Sequence[str], None] = 'c81d4e6f2a95'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """One transfer reported by both the webhook and the transactions API is stored once,
    even when SePay gives it a different ID in each. Blocks writes to payment_events while
    the index builds: do not run during a sale.

    If the index cannot be built because of duplicates, do not delete rows: each pair is a
    transfer that was counted twice, and its order needs a look.
    """
    op.add_column('payment_events', sa.Column('bank_reference', sa.Text(), nullable=True))
    op.execute(
        "UPDATE payment_events SET bank_reference = NULLIF(trim(payload->>'referenceCode'), '')"
    )
    op.create_index(
        'uq_payment_events_bank_reference',
        'payment_events',
        ['provider', 'bank_reference', 'amount'],
        unique=True,
        postgresql_where=sa.text('bank_reference IS NOT NULL'),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('uq_payment_events_bank_reference', table_name='payment_events')
    op.drop_column('payment_events', 'bank_reference')
