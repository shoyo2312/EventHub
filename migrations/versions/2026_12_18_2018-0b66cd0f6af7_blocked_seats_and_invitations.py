"""blocked seats and invitations

Revision ID: 0b66cd0f6af7
Revises: f0ef93b7de3c
Create Date: 2026-12-18 20:18:24.587323

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0b66cd0f6af7'
down_revision: Union[str, Sequence[str], None] = 'f0ef93b7de3c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

STATUS = "status IN ('AVAILABLE', 'HELD', 'SOLD'{})"
HOLD = "(status {}) = (hold_id IS NULL)"
PRICE = (
    "CASE WHEN order_id IS NULL THEN price = 0 AND guest_email IS NOT NULL"
    " ELSE price > 0 AND guest_email IS NULL END"
)


def _seat_checks(status: str, hold: str) -> None:
    for name in ("ck_show_seats_status", "ck_show_seats_hold_matches_status"):
        op.drop_constraint(op.f(name), "show_seats", type_="check")
    op.create_check_constraint(op.f("ck_show_seats_status"), "show_seats", status)
    op.create_check_constraint(op.f("ck_show_seats_hold_matches_status"), "show_seats", hold)


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('tickets', sa.Column('guest_email', sa.Text(), nullable=True))
    op.add_column('tickets', sa.Column('guest_name', sa.Text(), nullable=True))
    op.alter_column('tickets', 'order_id',
               existing_type=sa.UUID(),
               nullable=True)
    op.drop_constraint(op.f("ck_tickets_price"), "tickets", type_="check")
    op.create_check_constraint(op.f("ck_tickets_price"), "tickets", PRICE)
    _seat_checks(
        STATUS.format(", 'BLOCKED', 'INVITED'"), HOLD.format("IN ('AVAILABLE', 'BLOCKED', 'INVITED')")
    )


def downgrade() -> None:
    """Downgrade schema. Fails, keeping them, while any seat is blocked or any invitation exists."""
    _seat_checks(STATUS.format(""), HOLD.format("= 'AVAILABLE'"))
    op.drop_constraint(op.f("ck_tickets_price"), "tickets", type_="check")
    op.create_check_constraint(op.f("ck_tickets_price"), "tickets", "price > 0")
    op.alter_column('tickets', 'order_id',
               existing_type=sa.UUID(),
               nullable=False)
    op.drop_column('tickets', 'guest_name')
    op.drop_column('tickets', 'guest_email')
