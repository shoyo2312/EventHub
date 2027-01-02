"""Payment: US-20 checkout, US-21 webhook, US-22 wrong or late transfers, US-23 reconciliation.

Every way an order gets paid goes through confirm_payment, the only code path that sells a seat.
"""

import asyncio
import binascii
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import aclosing
from datetime import UTC, datetime, timedelta
from typing import NamedTuple

import httpx
from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import exists, func, select, text, tuple_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import get_current_user, require_role
from app.booking.router import TICKET_LIMIT, expire_holds, lock_customer_show, tickets_taken
from app.config import LOCAL_TZ, settings
from app.db import SessionLocal, get_session
from app.errors import (
    AppError,
    idempotency_key_reused,
    invalid_state,
    not_found,
    show_cancelled,
    validation_error,
)
from app.models import Hold, HoldSeat, Order, Outbox, PaymentEvent, Show, ShowSeat, User
from app.observability import PAYMENTS
from app.schemas import LocalDatetime
from app.ticketing.router import ShowRef, TicketOut, order_tickets, show_ref

PAY_MINUTES = 5
EXTEND_MINUTES = 2
MAX_EXTENSIONS = 3
SIGNATURE_MAX_AGE = 300  # seconds
# No look-alike characters (0/O, 1/I), because customers sometimes type the reference by hand.
_REF_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_REF_RE = re.compile(r"EVH[A-HJ-NP-Z2-9]{7}")

log = logging.getLogger(__name__)
router = APIRouter(tags=["payments"])


class OrderIn(BaseModel):
    hold_id: uuid.UUID


class PaymentOut(BaseModel):
    reference: str
    amount: int
    bank_name: str
    account_number: str
    account_name: str
    transfer_content: str
    qr_content: str | None  # the text of the QR; the frontend draws it
    expires_at: LocalDatetime


class OrderOut(ShowRef):
    id: uuid.UUID
    status: str
    total: int
    amount_received: int  # every transfer recorded for the order
    paid_at: LocalDatetime | None
    payment: PaymentOut | None
    tickets: list[TicketOut]


class SepayTransfer(BaseModel):
    """Fields of SePay's webhook body that EventHub uses (docs.sepay.vn/tich-hop-webhooks)."""

    id: int | str
    transferType: str  # noqa: N815  SePay's field name
    transferAmount: int = Field(ge=0)  # noqa: N815
    content: str = ""
    # The main account, and the virtual account the money landed in, if any. BIDV personal
    # accounts report transfers only through a virtual account.
    accountNumber: str  # noqa: N815
    subAccount: str | None = None  # noqa: N815
    referenceCode: str | None = None  # noqa: N815  the bank's own code for the transfer
    transactionDate: str = ""  # noqa: N815


class Transfer(NamedTuple):
    """One incoming bank transfer, whichever way SePay reported it."""

    transaction_id: str
    amount: int
    content: str
    bank_reference: str
    payload: dict
    ours: bool  # into BANK_ACCOUNT_NUMBER; SePay may report money into other accounts too


def _bank_reference(code: str | None, date: str, content: str) -> str:
    """What identifies a transfer in both the webhook and the API. Some banks send no
    reference code; the time and content are the next best thing both sides share."""
    return (code or "").strip() or f"{date} {content}".strip()


def _tlv(tag: int, value: str) -> str:
    return f"{tag:02d}{len(value):02d}{value}"


def _with_crc(text: str) -> str:
    return f"{text}{binascii.crc_hqx(text.encode(), 0xFFFF):04X}"


def vietqr(bank_bin: str, account: str, amount: int, memo: str) -> str:
    """The text of a VietQR code (EMVCo), which fills in a transfer in any Vietnamese bank app."""
    receiver = _tlv(0, bank_bin) + _tlv(1, account)
    return _with_crc(
        _tlv(0, "01")  # version
        + _tlv(1, "12")  # for one payment, not a shop's permanent code
        + _tlv(38, _tlv(0, "A000000727") + _tlv(1, receiver) + _tlv(2, "QRIBFTTA"))  # NAPAS
        + _tlv(53, "704")  # VND
        + _tlv(54, str(amount))
        + _tlv(58, "VN")
        + _tlv(62, _tlv(8, memo))
        + "6304"  # the checksum follows, and covers its own tag and length
    )


def _new_reference() -> str:
    return "EVH" + "".join(secrets.choice(_REF_ALPHABET) for _ in range(7))


def _find_reference(content: str) -> str | None:
    """The payment reference in a transfer's content, even when a bank or the customer split
    it with spaces or dashes (`EVH ABC-1234`). The content as sent is searched first, so
    stripping separators never joins other words onto the real reference."""
    text = content.upper()
    match = _REF_RE.search(text) or _REF_RE.search(re.sub(r"[^A-Z0-9]", "", text))
    return match and match.group()


def _identity(content: str) -> str:
    """What tells two transfers of one amount and bank reference apart: the order each names or,
    if it names none, its text. Letters and digits only, in case the webhook and the API space it
    differently; accented ones too, or "Hà" and "Hồ" would be one customer."""
    return _find_reference(content) or re.sub(r"[\W_]", "", content.upper())


async def _show_started(session: AsyncSession, show_id: uuid.UUID) -> bool:
    starts_at = await session.scalar(select(Show.starts_at).where(Show.id == show_id))
    return starts_at <= datetime.now(UTC)


async def _show_cancelled(session: AsyncSession, show_id: uuid.UUID) -> bool:
    cancelled_at = await session.scalar(select(Show.cancelled_at).where(Show.id == show_id))
    return cancelled_at is not None


async def _received(session: AsyncSession, order_id: uuid.UUID) -> int:
    """Sum of every transfer recorded for an order."""
    total = select(func.coalesce(func.sum(PaymentEvent.amount), 0))
    return int(await session.scalar(total.where(PaymentEvent.order_id == order_id)))


async def _order_out(session: AsyncSession, order: Order) -> OrderOut:
    received = await _received(session, order.id)
    if order.status == "PENDING" and received >= order.total:  # paid since the order was read
        await session.refresh(order)
    payment = None
    if order.status == "PENDING":
        # Without the extensions: they are for money on its way, not a new chance to pay.
        extended = Hold.extensions * timedelta(minutes=EXTEND_MINUTES)
        expires_at = await session.scalar(
            select(Hold.expires_at - extended).where(Hold.id == order.hold_id)
        )
        account = settings.bank_account_number
        due = order.total - received  # after a partial transfer, only the rest is asked for
        payment = PaymentOut(
            reference=order.payment_reference,
            amount=due,
            bank_name=settings.bank_code,
            account_number=account,
            account_name=settings.bank_account_name,
            transfer_content=order.payment_reference,
            qr_content=vietqr(settings.bank_bin, account, due, order.payment_reference)
            if settings.bank_bin
            else None,
            expires_at=expires_at,
        )
    return OrderOut(
        **await show_ref(session, order.show_id),
        id=order.id,
        status=order.status,
        total=order.total,
        amount_received=received,
        paid_at=order.paid_at,
        payment=payment,
        tickets=await order_tickets(session, order.id),
    )


# ---------- checkout ----------


@router.post("/orders", status_code=201)
async def create_order(
    body: OrderIn,
    idempotency_key: str = Header(min_length=1, max_length=64),
    user: User = Depends(require_role("customer")),
    session: AsyncSession = Depends(get_session),
) -> OrderOut:
    by_key = select(Order).where(Order.user_id == user.id, Order.idempotency_key == idempotency_key)
    if (existing := await session.scalar(by_key)) is not None:
        if existing.hold_id != body.hold_id:  # #76
            raise idempotency_key_reused()
        return await _order_out(session, existing)
    hold = await session.get(Hold, body.hold_id)
    if hold is None or hold.user_id != user.id:
        raise not_found("Hold")
    # FOR SHARE, as in _lock_order: an admin cancelling the show holds its row. So this waits for
    # the cancel and then sees it, or the cancel waits for this order and then expires it.
    show = (
        await session.execute(
            select(Show.cancelled_at, Show.starts_at)
            .where(Show.id == hold.show_id)
            .with_for_update(read=True)
        )
    ).one()
    if show.cancelled_at is not None:
        raise show_cancelled()
    if show.starts_at <= datetime.now(UTC):  # held before the start, paid after
        raise invalid_state("This show has already started.")

    # HELD → PAYING. Competes with the cleanup job and with a second checkout on the same row.
    started = await session.scalar(
        update(Hold)
        .where(Hold.id == hold.id, Hold.status == "HELD", Hold.expires_at > func.now())
        .values(status="PAYING", expires_at=func.now() + timedelta(minutes=PAY_MINUTES))
        .returning(Hold.id)
        .execution_options(synchronize_session=False)
    )
    if started is None:
        # The UPDATE waited for any concurrent checkout to commit, so its order is visible now.
        if (existing := await session.scalar(by_key)) is not None:
            if existing.hold_id != body.hold_id:  # #76
                raise idempotency_key_reused()
            return await _order_out(session, existing)
        other = await session.scalar(select(Order.id).where(Order.hold_id == hold.id))
        if other is not None:
            raise AppError(
                409,
                "ORDER_ALREADY_EXISTS",
                "This hold already has an order.",
                {"order_id": str(other)},
            )
        await session.refresh(hold)
        if hold.status in ("HELD", "EXPIRED"):
            raise AppError(410, "HOLD_EXPIRED", "This hold has expired. Please pick seats again.")
        raise AppError(409, "HOLD_NOT_ACTIVE", "This hold can no longer be checked out.")

    # Freeze each seat's current price; the order total is their sum (US-20).
    total = await session.scalar(
        text("""
            WITH priced AS (
                UPDATE hold_seats hs SET price = tc.price
                FROM show_seats ss JOIN ticket_categories tc ON tc.id = ss.category_id
                WHERE hs.hold_id = :hold_id
                  AND ss.show_id = hs.show_id AND ss.seat_id = hs.seat_id
                RETURNING hs.price
            )
            SELECT sum(price)::bigint FROM priced  -- sum() of bigint is numeric
        """),
        {"hold_id": hold.id},
    )
    for _ in range(5):
        order = Order(
            user_id=user.id,
            show_id=hold.show_id,
            hold_id=hold.id,
            status="PENDING",
            total=total,
            payment_reference=_new_reference(),
            idempotency_key=idempotency_key,
        )
        try:
            async with session.begin_nested():
                session.add(order)
            break
        except IntegrityError as exc:
            if "idempotency_key" in str(exc.orig):  # same key, another hold, same moment
                raise idempotency_key_reused() from exc
            if "payment_reference" not in str(exc.orig):
                raise
    else:
        raise RuntimeError("could not generate a unique payment reference")
    await session.commit()
    return await _order_out(session, order)


@router.get("/orders/{order_id}")
async def get_order(
    order_id: uuid.UUID,
    user: User = Depends(get_current_user),  # a buyer made organizer still sees it (#24)
    session: AsyncSession = Depends(get_session),
) -> OrderOut:
    order = await session.get(Order, order_id)
    if order is None or order.user_id != user.id:
        raise not_found("Order")
    return await _order_out(session, order)


@router.post("/orders/{order_id}/cancel")
async def cancel_order(
    order_id: uuid.UUID,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> OrderOut:
    """The buyer gives up an unpaid order, and its seats go back on sale at once (#80). Money
    that arrives later goes through the usual late-transfer path."""
    order = await _lock_order(session, order_id)
    if order is None or order.user_id != user.id:
        raise not_found("Order")
    if order.status != "PENDING":
        raise invalid_state("Only an order still waiting for payment can be cancelled.")
    received = await _received(session, order.id)
    await _release(session, order, "NEEDS_REVIEW" if received else "EXPIRED")
    if received:
        money_to_return(session, order.id, received, "CANCELLED_SHORT")
    await session.commit()
    return await _order_out(session, order)


# ---------- confirming payments ----------


async def _lock_order(session: AsyncSession, order_id: uuid.UUID) -> Order | None:
    """A transfer, a buyer's cancel and an admin's accept take this lock first, so they never
    interleave."""
    show_id = await session.scalar(select(Order.show_id).where(Order.id == order_id))
    if show_id is None:
        return None
    # FOR SHARE on the show first, always before the order: an admin cancelling it (3.12)
    # holds the show row, so a transfer waits for the cancel and then sees it, or the cancel
    # waits for the transfer and then finds the order PAID. Never an order PAID after a cancel.
    await session.execute(select(Show.id).where(Show.id == show_id).with_for_update(read=True))
    # populate_existing: a caller that already loaded the order would otherwise get its
    # stale copy back, and could sell an order another transfer has just paid.
    return await session.scalar(
        select(Order)
        .where(Order.id == order_id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )


async def _release(session: AsyncSession, order: Order, order_status: str) -> None:
    """Order leaves PENDING without a sale: a PAYING hold expires and its seats go back on sale."""
    order.status = order_status
    expired = await session.scalar(
        update(Hold)
        .where(Hold.id == order.hold_id, Hold.status == "PAYING")
        .values(status="EXPIRED")
        .returning(Hold.id)
        .execution_options(synchronize_session=False)
    )
    if expired is not None:
        await session.execute(
            update(ShowSeat)
            .where(ShowSeat.hold_id == order.hold_id, ShowSeat.status == "HELD")
            .values(status="AVAILABLE", hold_id=None)
        )


def money_to_return(session: AsyncSession, order_id: uuid.UUID, amount: int, reason: str) -> None:
    """Tells the customer that money of theirs goes back by hand (roadmap 3.8). Added in the
    transaction that flags it, so the email goes out exactly when the flag is saved."""
    session.add(
        Outbox(
            event_type="MoneyToReturn",
            aggregate_id=order_id,
            payload={"order_id": str(order_id), "amount": amount, "reason": reason},
        )
    )


def _mark_paid(session: AsyncSession, order: Order, received: int) -> None:
    order.status = "PAID"
    order.paid_at = datetime.now(UTC)
    session.add(
        Outbox(event_type="OrderPaid", aggregate_id=order.id, payload={"order_id": str(order.id)})
    )
    if received > order.total:  # OVERPAID: only the surplus goes back
        money_to_return(session, order.id, received - order.total, "OVERPAID")


def _needs_refund(session: AsyncSession, order: Order, received: int) -> str:
    """Paid in full but too late to sell: everything received goes back."""
    order.status = "NEEDS_REFUND"
    money_to_return(session, order.id, received, "NEEDS_REFUND")
    return "NEEDS_REFUND"


async def confirm_payment(session: AsyncSession, order_id: uuid.UUID) -> str:
    """Applies the transfer just recorded for an order and returns its outcome (US-21, US-22).

    Every transfer for the order counts, so a customer who sent too little can top up with
    the same reference. The caller commits. The order row lock serializes this with
    reconciliation and with another transfer for the same order, so each one sums the
    transfers committed before it.
    """
    order = await _lock_order(session, order_id)
    if order.status not in ("PENDING", "EXPIRED"):
        # Already paid or flagged: this is a second, separate transfer. Refunded by hand.
        return "DUPLICATE_PAYMENT"
    received = await _received(session, order.id)
    if await _show_cancelled(session, order.show_id):  # read under the show lock
        await _release(session, order, "NEEDS_REFUND")  # an order that slipped past the cancel
        money_to_return(session, order.id, received, "SHOW_CANCELLED")
        return "NEEDS_REFUND"
    if received < order.total:
        if order.status == "PENDING":
            # The seats stay held until the usual deadline, never longer: otherwise 1 VND
            # transfers could hold them forever. Reconciliation flags the order if it
            # expires short.
            return "UNDERPAID"
        order.status = "NEEDS_REVIEW"  # late and short: nothing to sell, refunded by hand
        money_to_return(session, order.id, received, "AMOUNT_MISMATCH")
        return "AMOUNT_MISMATCH"
    # Paid in full. A surplus is flagged on this transfer, and only the surplus is refunded.
    surplus = "OVERPAID" if received > order.total else None

    if order.status == "PENDING":  # the hold is PAYING and still owns its seats
        await session.execute(
            update(Hold)
            .where(Hold.id == order.hold_id, Hold.status == "PAYING")
            .values(status="CONFIRMED")
            .execution_options(synchronize_session=False)
        )
        await session.execute(
            update(ShowSeat)
            .where(ShowSeat.hold_id == order.hold_id, ShowSeat.status == "HELD")
            .values(status="SOLD")
        )
        _mark_paid(session, order, received)
        return surplus or "CONFIRMED"

    # Late transfer. (A PENDING order paid before its deadline is sold even if the show has
    # just started: its seats were held for it.)
    if not await _sell_released_seats(session, order):
        return _needs_refund(session, order, received)
    _mark_paid(session, order, received)
    return surplus or "LATE_CONFIRMED"


async def accept_short_order(session: AsyncSession, order_id: uuid.UUID) -> Order:
    """Sells a NEEDS_REVIEW order as if it had been paid in full (#135). The caller commits."""
    order = await _lock_order(session, order_id)
    if order is None:
        raise not_found("Order")
    if order.status != "NEEDS_REVIEW":
        raise invalid_state("Only NEEDS_REVIEW orders can be accepted.")
    if not await _sell_released_seats(session, order):
        raise invalid_state(
            "Its seats can no longer be sold to this customer: they are taken, the show has"
            " started, or the customer has too many tickets. Refund the order."
        )
    # The total, not what arrived: money sent after the order was flagged is flagged on its
    # own transfer, and must not be announced as a surplus here as well.
    _mark_paid(session, order, order.total)
    return order


async def _sell_released_seats(session: AsyncSession, order: Order) -> bool:
    """For an order whose hold expired and released its seats: sells it those same seats if
    the show has not started, they are all still free and the customer stays within the limit.
    Otherwise sells nothing."""
    if await _show_started(session, order.show_id) or await _show_cancelled(session, order.show_id):
        return False
    await lock_customer_show(session, order.user_id, order.show_id)
    hold = await session.get(Hold, order.hold_id)
    in_hold = select(HoldSeat.seat_id).where(HoldSeat.hold_id == hold.id)
    seats = (await session.scalars(in_hold)).all()
    # As in POST /holds: an overdue hold keeps no seats and counts toward no limit, whether the
    # worker has released it yet or not.
    await expire_holds(session, order.user_id, order.show_id, seats)
    if await tickets_taken(session, order.user_id, order.show_id) + hold.qty > TICKET_LIMIT:
        return False
    free = (
        select(ShowSeat.seat_id)
        .where(
            ShowSeat.show_id == hold.show_id,
            ShowSeat.seat_id.in_(seats),
            ShowSeat.status == "AVAILABLE",
        )
        .order_by(ShowSeat.seat_id)  # same lock order as POST /holds
        .with_for_update()
    )
    savepoint = await session.begin_nested()
    sold = (
        await session.scalars(
            update(ShowSeat)
            .where(ShowSeat.show_id == hold.show_id, ShowSeat.seat_id.in_(free))
            .values(status="SOLD", hold_id=hold.id)
            .returning(ShowSeat.seat_id)
            .execution_options(synchronize_session=False)
        )
    ).all()
    if len(sold) < hold.qty:
        await savepoint.rollback()
        return False
    await savepoint.commit()
    await session.execute(
        update(Hold)
        .where(Hold.id == hold.id, Hold.status == "EXPIRED")
        .values(status="CONFIRMED")
        .execution_options(synchronize_session=False)
    )
    return True


async def _store(
    session: AsyncSession, transfer: Transfer, bank_reference: str, order_id: uuid.UUID | None
) -> uuid.UUID | None:
    """The new row's ID, or None if the transfer's SePay ID or bank reference is stored already."""
    return await session.scalar(
        pg_insert(PaymentEvent)
        .values(
            provider_transaction_id=transfer.transaction_id,
            bank_reference=bank_reference,
            order_id=order_id,
            amount=transfer.amount,
            transfer_content=transfer.content,
            payload=transfer.payload,
        )
        .on_conflict_do_nothing()  # any unique index: the ID or the bank reference
        .returning(PaymentEvent.id)
    )


async def record_payment(session: AsyncSession, transfer: Transfer) -> str | None:
    """Stores one SePay transfer and applies it. Returns None if it changes nothing: one already
    stored, or one into another account that is not for an order."""
    reference = _find_reference(transfer.content)
    order_id = reference and await session.scalar(
        select(Order.id).where(Order.payment_reference == reference)
    )
    if order_id is not None:
        await _lock_order(session, order_id)
    elif not transfer.ours:
        log.warning(
            "SePay transaction %s went to another account; ignored", transfer.transaction_id
        )
        return None
    problem = None
    if not transfer.ours:
        problem = "Paid into another account than BANK_ACCOUNT_NUMBER"
        order_id = None
    # Stored before processing, in the same transaction. A repeat of the same transfer, by
    # SePay ID or by bank reference, hits a unique index and changes nothing (US-21).
    event_id = await _store(session, transfer, transfer.bank_reference, order_id)
    if event_id is None:
        earlier = await session.scalar(
            select(PaymentEvent)
            .where(
                PaymentEvent.provider == "sepay",
                PaymentEvent.bank_reference == transfer.bank_reference,
                PaymentEvent.amount == transfer.amount,
            )
            .with_for_update()  # an admin may be resolving it
        )
        if earlier is None:
            return None
        identity = _identity(transfer.content)
        if _identity(earlier.transfer_content) != identity:
            # A bank gave two transfers of one amount the same reference. This one is money too:
            # kept under a reference of its own, which a repeat of it hits.
            problem = (
                "Same amount and bank reference as a transfer for another order or with other text"
            )
            order_id = None
            bank_reference = f"{transfer.bank_reference} ({identity})"
            event_id = await _store(session, transfer, bank_reference, order_id)
            if event_id is None:
                return None
        elif order_id is None or earlier.order_id is not None or earlier.resolved_at is not None:
            # The same transfer names the same order, whether SePay repeats it or reports it once
            # through the webhook and once through the API, whose IDs differ.
            return None
        else:  # kept as paid into another account, until BANK_ACCOUNT_NUMBER was put right
            earlier.order_id, event_id = order_id, earlier.id
    if problem:
        log.error(
            "SePay transaction %s is kept as UNMATCHED, for an admin to apply: %s",
            transfer.transaction_id,
            problem,
        )
    outcome = "UNMATCHED" if order_id is None else await confirm_payment(session, order_id)
    if outcome == "DUPLICATE_PAYMENT":  # confirm_payment does not know this transfer's amount
        money_to_return(session, order_id, transfer.amount, outcome)
    await session.execute(
        update(PaymentEvent)
        .where(PaymentEvent.id == event_id)
        .values(outcome=outcome, resolution_note=problem)
    )
    return outcome


# ---------- webhook ----------


def _verify_signature(request: Request, body: bytes) -> None:
    """HMAC-SHA256 over "{timestamp}.{raw body}", sent as `X-SePay-Signature: sha256=<hex>`."""
    timestamp = request.headers.get("x-sepay-timestamp", "")
    signature = request.headers.get("x-sepay-signature", "")
    secret = settings.sepay_webhook_secret.encode()
    signed = timestamp.encode() + b"." + body
    expected = "sha256=" + hmac.new(secret, signed, hashlib.sha256).hexdigest()
    # Headers are decoded as latin-1: isdigit() passes "²", compare_digest refuses non-ASCII str.
    # Anyone can send one: hundreds of digits overflow the subtraction, thousands break int().
    digits = len(timestamp) <= 12 and timestamp.isdecimal()
    fresh = digits and abs(time.time() - int(timestamp)) <= SIGNATURE_MAX_AGE
    if not (secret and fresh and hmac.compare_digest(expected.encode(), signature.encode())):
        raise AppError(401, "INVALID_SIGNATURE", "Webhook signature is invalid or expired.")


@router.post("/payments/sepay/webhook")
async def sepay_webhook(request: Request, session: AsyncSession = Depends(get_session)) -> dict:
    body = await request.body()  # raw bytes: re-serialized JSON would not match the signature
    _verify_signature(request, body)
    try:
        transfer = SepayTransfer.model_validate_json(body)
    except ValidationError as exc:
        raise validation_error("Webhook body is invalid.") from exc
    if transfer.transferType == "in":
        code, date = transfer.referenceCode, transfer.transactionDate
        outcome = await record_payment(
            session,
            Transfer(
                str(transfer.id),
                transfer.transferAmount,
                transfer.content,
                _bank_reference(code, date, transfer.content),
                json.loads(body),
                ours=settings.bank_account_number in (transfer.accountNumber, transfer.subAccount),
            ),
        )
        await session.commit()
        if outcome:  # counted once committed: a rolled-back transfer was never recorded
            PAYMENTS.labels(outcome).inc()
        if outcome not in (None, "CONFIRMED", "LATE_CONFIRMED", "UNDERPAID"):
            log.warning("SePay transaction %s flagged: %s", transfer.id, outcome)
    # SePay counts a delivery as done only on 2xx with this body.
    return {"success": True}


# ---------- reconciliation (US-23) ----------


class SepayApiTransfer(BaseModel):
    """Fields of one row of SePay's v2 transactions API that EventHub uses
    (developer.sepay.vn/vi/sepay-api/v2/giao-dich/danh-sach)."""

    id: str
    transaction_date: str = ""
    account_number: str
    va: str | None = None  # the virtual account the money landed in, if any
    amount_in: int
    transaction_content: str = ""
    reference_number: str | None = None


SEPAY_PAGE_PAUSE = 0.4  # seconds after a request: v2 allows 3 requests a second per IP
SEPAY_PATIENCE = 120  # seconds for all the pages; then reconciliation goes on without the rest
_sepay_turn = asyncio.Lock()  # reconciliation and the sweep share that limit


async def find_transfers(since: datetime) -> AsyncIterator[list[Transfer]]:
    """Incoming transfers since a time, from SePay's v2 transactions API: into our account, or
    naming an order. A page at a time, so an error does not lose the pages before it."""
    if not settings.sepay_api_token:
        log.warning("SEPAY_API_TOKEN is not set; reconciliation cannot check for transfers")
        return
    params = {
        "transfer_type": "in",
        "transaction_date_from": since.astimezone(LOCAL_TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "transaction_date_sort": "asc",
        "per_page": 100,  # the most SePay allows
    }
    headers = {"Authorization": f"Bearer {settings.sepay_api_token}"}
    page = 0
    # Retries only what never reached SePay. A name server slower than Docker's 4 seconds leaves an
    # IPv6 address alone, which containers cannot reach; asked again, it has the answer.
    connection = httpx.AsyncHTTPTransport(retries=2)
    async with httpx.AsyncClient(timeout=10, transport=connection) as client:
        while True:
            page += 1
            async with _sepay_turn:
                r = await client.get(
                    f"{settings.sepay_api_url}/transactions",
                    params=params | {"page": page},
                    headers=headers,
                )
                await asyncio.sleep(SEPAY_PAGE_PAUSE)
            r.raise_for_status()
            body = r.json()
            transfers = []
            for row in body.get("data") or []:
                try:  # one transaction SePay sent oddly must not hide the others
                    t = SepayApiTransfer.model_validate(row)
                except ValidationError:
                    which = row.get("id") if isinstance(row, dict) else type(row).__name__
                    log.warning("SePay transaction %s could not be read; skipped", which)
                    continue
                # Same rule as the webhook: the main account or its virtual account (#108).
                ours = settings.bank_account_number in (t.account_number, t.va)
                content = t.transaction_content
                if t.amount_in > 0 and (ours or _find_reference(content)):
                    bank_reference = _bank_reference(
                        t.reference_number, t.transaction_date, content
                    )
                    transfers.append(
                        Transfer(t.id, t.amount_in, content, bank_reference, row, ours)
                    )
            yield transfers
            # `or {}`: a key sent as null is there, so a default for a missing one does not help.
            pagination = (body.get("meta") or {}).get("pagination") or {}
            if not pagination.get("has_more"):
                return


async def _record_missing(since: datetime) -> tuple[int, bool]:
    """Records the incoming transfers since a time that no webhook delivered. Returns how many,
    and whether that is all there is to do: not if one could not be saved but may be next time.

    Raises if SePay's API fails, with the pages it gave before that recorded."""
    recorded, done = 0, True
    async with aclosing(find_transfers(since)) as pages:
        async for transfers in pages:
            if transfers:
                new, saved = await _record_new(transfers)
                recorded, done = recorded + new, done and saved
    return recorded, done


async def _record_new(transfers: list[Transfer]) -> tuple[int, bool]:
    """Each transfer is saved in its own transaction, so one that cannot be saved does not stop
    the rest."""
    async with SessionLocal() as session:
        stored = await session.execute(
            select(
                PaymentEvent.bank_reference, PaymentEvent.amount, PaymentEvent.transfer_content
            ).where(
                PaymentEvent.provider == "sepay",
                PaymentEvent.order_id.is_not(None),  # the others may have found theirs by now
                tuple_(PaymentEvent.bank_reference, PaymentEvent.amount).in_(
                    [(t.bank_reference, t.amount) for t in transfers]
                ),
            )
        )
        known = {(ref, amount, _identity(content)) for ref, amount, content in stored}
    recorded, done = 0, True
    for t in transfers:
        if (t.bank_reference, t.amount, _identity(t.content)) in known:
            continue
        try:
            async with SessionLocal() as session:
                outcome = await record_payment(session, t)
                await session.commit()
        except Exception as exc:
            log.exception("SePay transaction %s could not be recorded", t.transaction_id)
            done = done and isinstance(exc, DataError)  # what PostgreSQL never stores, like a NUL
            continue
        if outcome is not None:
            recorded += 1
            PAYMENTS.labels(outcome).inc()
            log.warning("SePay transaction %s had no webhook: %s", t.transaction_id, outcome)
    return recorded, done


async def _extend_or_release(session: AsyncSession, order_id: uuid.UUID, hold_id: uuid.UUID):
    """An overdue order still unpaid once its transfers are recorded gets two more minutes, up
    to MAX_EXTENSIONS times; then its seats go back on sale. A paid order is left alone: its
    hold is no longer PAYING and the order no longer PENDING. So is one that another worker has
    given more time meanwhile."""
    overdue = (Hold.id == hold_id, Hold.expires_at <= func.now())
    extended = await session.scalar(
        update(Hold)
        .where(*overdue, Hold.status == "PAYING", Hold.extensions < MAX_EXTENSIONS)
        .values(
            expires_at=Hold.expires_at + timedelta(minutes=EXTEND_MINUTES),
            extensions=Hold.extensions + 1,
        )
        .returning(Hold.id)
    )
    if extended is not None:
        return
    order = await session.scalar(
        select(Order)
        .where(Order.id == order_id, Order.status == "PENDING", exists().where(*overdue))
        .with_for_update(key_share=True)
    )
    if order is not None:
        # Expired short of the total: the money received is refunded by hand.
        received = await _received(session, order.id)
        await _release(session, order, "NEEDS_REVIEW" if received else "EXPIRED")
        if received:
            money_to_return(session, order.id, received, "EXPIRED_SHORT")


async def reconcile_payments() -> int:
    """Checks every overdue PAYING hold with SePay. Returns how many holds it looked at.

    No transaction or lock is held during the SePay call. Each write below is conditional,
    so a webhook that confirms the order meanwhile simply wins.
    """
    async with SessionLocal() as session:
        due = (
            await session.execute(
                select(Order.id, Order.created_at, Hold.id)
                .join(Hold, Hold.id == Order.hold_id)
                .where(Hold.status == "PAYING", Hold.expires_at <= func.now())
            )
        ).all()
    if not due:
        return 0
    # One API call per run for all overdue orders, recorded like webhooks: enough money pays,
    # extras are flagged. A SePay outage counts as "no transfer yet": holds still use up their
    # extensions and expire instead of blocking seats until SePay recovers. A transfer that
    # arrives later is still recorded by the webhook or by sweep_transfers (US-22).
    try:
        async with asyncio.timeout(SEPAY_PATIENCE):
            await _record_missing(min(d.created_at for d in due))
    except Exception:
        # Whatever SePay sent, or never finished sending: the seats below do not wait for it.
        log.exception("could not check SePay for transfers; overdue orders are handled without")
    for order_id, _, hold_id in due:
        try:  # one broken order must not keep the others' seats off sale
            async with SessionLocal() as session:
                await _extend_or_release(session, order_id, hold_id)
                await session.commit()
        except Exception:
            log.exception("order %s could not be reconciled", order_id)
    return len(due)


SWEEP_HOURS = 2  # looked at again by each sweep: a bank may report a transfer late
FIRST_SWEEP_HOURS = 48  # after a start: nobody knows how long the worker was down
_last_sweep: datetime | None = None  # when the last one that finished began


async def sweep_transfers(hours: int | None = None) -> int:
    """
    Records the incoming transfers that no webhook delivered, whatever state their order is in,
    since a little before the last sweep that finished. So an outage of SePay, however long, is
    made up for by the first sweep after it. Returns how many it recorded. `hours` is for looking
    further back by hand.

    reconcile_payments only looks at orders still waiting for payment. A transfer that arrives
    after its order expired, and whose webhook was lost, is caught only here (US-22).
    """
    global _last_sweep
    began = datetime.now(UTC)
    if hours is None and _last_sweep is not None:
        since = _last_sweep - timedelta(hours=SWEEP_HOURS)
    else:
        since = began - timedelta(hours=hours or FIRST_SWEEP_HOURS)
    recorded, done = await _record_missing(since)
    if done and hours is None:
        _last_sweep = began
    return recorded
