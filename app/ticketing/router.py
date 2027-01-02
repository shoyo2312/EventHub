"""Tickets: US-24 issue and email tickets, US-25 my orders and tickets, US-26 check-in."""

import asyncio
import io
import logging
import secrets
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from functools import partial

import segno
from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import ColumnElement, and_, exists, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.router import (
    email_change_link,
    email_changed,
    email_password_reset,
    email_verification,
    password_changed,
)
from app.auth.security import get_current_user, require_role
from app.db import SessionLocal, get_session, rate_limit
from app.errors import forbidden, invalid_state, not_found
from app.mailer import render, send_email
from app.models import (
    AdminAction,
    Event,
    EventStaff,
    HoldSeat,
    Order,
    Outbox,
    Seat,
    Show,
    ShowSeat,
    Ticket,
    TicketCategory,
    User,
    Venue,
)
from app.schemas import LocalDatetime, Page, paginate

# Then the event stays in the outbox with failed_at set (dead letter). With the backoff below,
# 15 attempts span about 4 hours: long enough to ride out a mail provider's outage.
MAX_ATTEMPTS = 15
RESEND_WINDOW = 60 * 60
RESENDS_PER_ORDER = 3
# A scan uses the ticket up, so it counts only from this long before the show to this long after its
# start: trying the scanner out on a real ticket the day before must not keep its customer out.
GATE_OPENS, GATE_CLOSES = timedelta(hours=6), timedelta(hours=12)

log = logging.getLogger(__name__)
router = APIRouter(tags=["ticketing"])


class SeatLabel(BaseModel):
    section: str
    row_label: str
    number: int


class TicketOut(BaseModel):
    id: uuid.UUID
    code: str
    seat: SeatLabel
    category: str
    price: int
    checked_in_at: LocalDatetime | None


class MyTicketOut(TicketOut):
    order_id: uuid.UUID
    show_id: uuid.UUID
    starts_at: LocalDatetime
    cancelled_at: LocalDatetime | None  # the show's: its money goes back (3.12)
    event_title: str
    venue_name: str


class ShowRef(BaseModel):
    """What an order is for, so the page that shows it needs no other request."""

    show_id: uuid.UUID
    event_id: uuid.UUID  # the page to link to: GET /events/{event_id}
    event_title: str
    venue_name: str
    starts_at: LocalDatetime
    cancelled_at: LocalDatetime | None  # the show's: its money goes back (3.12)


class MyOrderOut(ShowRef):
    id: uuid.UUID
    status: str
    total: int
    created_at: LocalDatetime
    paid_at: LocalDatetime | None


class TicketCodeIn(BaseModel):
    code: str = Field(min_length=1, max_length=100)


class CheckInIn(TicketCodeIn):
    show_id: uuid.UUID  # the show this gate admits; a ticket for another show is refused


class CheckInOut(BaseModel):
    valid: bool
    checked_in_at: LocalDatetime | None = None
    reason: str | None = None
    seat: SeatLabel | None = None
    category: str | None = None


class GateShowOut(BaseModel):
    show_id: uuid.UUID
    starts_at: LocalDatetime
    event_title: str
    venue_name: str


class CategoryCheckIns(BaseModel):
    category_id: uuid.UUID
    name: str
    tickets: int
    checked_in: int


class CheckInSummaryOut(BaseModel):
    show_id: uuid.UUID
    tickets: int
    checked_in: int
    categories: list[CategoryCheckIns]


def _tickets():
    return (
        select(Ticket, Seat, TicketCategory.name)
        .join(Seat, Seat.id == Ticket.seat_id)
        .join(TicketCategory, TicketCategory.id == Ticket.category_id)
    )


def _ticket_fields(ticket: Ticket, seat: Seat, category: str) -> dict:
    return {
        "id": ticket.id,
        "code": ticket.code,
        "seat": SeatLabel(section=seat.section, row_label=seat.row_label, number=seat.number),
        "category": category,
        "price": ticket.price,
        "checked_in_at": ticket.checked_in_at,
    }


async def order_tickets(session: AsyncSession, order_id: uuid.UUID) -> list[TicketOut]:
    rows = await session.execute(_tickets().where(Ticket.order_id == order_id).order_by(Seat.id))
    return [TicketOut(**_ticket_fields(*row)) for row in rows]


# ---------- outbox worker ----------


async def _issue_tickets(session: AsyncSession, event: Outbox) -> None:
    order_id = uuid.UUID(event.payload["order_id"])
    # Locked against an admin cancelling the order (admin.cancel_order), which deletes its tickets:
    # issued before that, or not at all.
    order = await session.get(Order, order_id, with_for_update={"read": True})
    # Issued even if its show was cancelled before the worker got here, and the order now waits
    # for a refund: its seats were sold to it, so they have tickets, shown as cancelled. The
    # email goes only to a PAID order (_email_tickets). A cancelled order has no seats left.
    seats = (
        await session.execute(
            select(HoldSeat.show_id, HoldSeat.seat_id, HoldSeat.price, ShowSeat.category_id)
            .join(
                ShowSeat,
                and_(ShowSeat.show_id == HoldSeat.show_id, ShowSeat.seat_id == HoldSeat.seat_id),
            )
            .where(HoldSeat.hold_id == order.hold_id, ShowSeat.hold_id == order.hold_id)
        )
    ).all()
    if not seats:
        return
    # UNIQUE (show_id, seat_id): rerunning after a crash inserts nothing twice.
    await session.execute(
        pg_insert(Ticket)
        .values(
            [
                {
                    "order_id": order.id,
                    "show_id": s.show_id,
                    "seat_id": s.seat_id,
                    "category_id": s.category_id,
                    "price": s.price,
                    "code": secrets.token_urlsafe(16),  # 128 random bits
                }
                for s in seats
            ]
        )
        .on_conflict_do_nothing(index_elements=["show_id", "seat_id"])
    )
    # The email is its own event, so a crash after sending can repeat it but never lose it.
    session.add(_tickets_issued(order.id))


def _tickets_issued(order_id: uuid.UUID) -> Outbox:
    payload = {"order_id": str(order_id)}
    return Outbox(event_type="TicketsIssued", aggregate_id=order_id, payload=payload)


async def email_tickets_again(session: AsyncSession, order: Order) -> None:
    """Queues the ticket email once more (#140). The caller commits."""
    issued = select(exists().where(Ticket.order_id == order.id))
    if order.status != "PAID" or not await session.scalar(issued):
        raise invalid_state("Only an order that is paid and has its tickets can be emailed again.")
    session.add(_tickets_issued(order.id))


def _key(event: Outbox) -> str:
    """The same on every attempt: if the worker dies after sending, Resend drops the resend."""
    return f"outbox-{event.id}"


def _qr_png(code: str) -> bytes:
    buf = io.BytesIO()
    segno.make(code, error="m").save(buf, kind="png", scale=8, border=2)
    return buf.getvalue()


async def _email_tickets(session: AsyncSession, event: Outbox) -> partial | None:
    order_id = uuid.UUID(event.payload["order_id"])
    email, name, show_id, status = (
        await session.execute(
            select(User.email, User.full_name, Order.show_id, Order.status)
            .join(User, User.id == Order.user_id)
            .where(Order.id == order_id)
        )
    ).one()
    if status != "PAID":
        return None
    tickets = await order_tickets(session, order_id)
    return await _tickets_email(session, event, email, name, show_id, tickets)


async def _email_invitation(session: AsyncSession, event: Outbox) -> partial | None:
    ticket_id = uuid.UUID(event.payload["ticket_id"])
    row = (
        await session.execute(
            _tickets()
            .join(Show, Show.id == Ticket.show_id)
            .where(Ticket.id == ticket_id, Show.cancelled_at.is_(None))
        )
    ).first()
    if row is None:  # withdrawn, or the show cancelled, before this email went out
        return None
    ticket, seat, category = row
    tickets = [TicketOut(**_ticket_fields(ticket, seat, category))]
    return await _tickets_email(
        session, event, ticket.guest_email, ticket.guest_name, ticket.show_id, tickets
    )


async def _tickets_email(
    session: AsyncSession,
    event: Outbox,
    email: str,
    name: str,
    show_id: uuid.UUID,
    tickets: list[TicketOut],
) -> partial:
    title, starts_at, venue = await _show_brief(session, show_id)
    tickets = [
        {
            "file": f"ve-{i}.png",  # also the cid; seat labels typed by organizers may not fit one
            "seat": f"{t.seat.section}-{t.seat.row_label}-{t.seat.number}",
            "category": t.category,
            "price": t.price,
            "code": t.code,
        }
        for i, t in enumerate(tickets, start=1)
    ]
    mail = render(
        "tickets_issued", name=name, title=title, starts_at=starts_at, venue=venue, tickets=tickets
    )
    images = [(t["file"], _qr_png(t["code"])) for t in tickets]
    return partial(send_email, email, mail, images, idempotency_key=_key(event))


async def show_ref(session: AsyncSession, show_id: uuid.UUID) -> dict:
    """The fields of ShowRef."""
    row = await session.execute(
        select(
            Show.id.label("show_id"),
            Show.event_id,
            Event.title.label("event_title"),
            Venue.name.label("venue_name"),
            Show.starts_at,
            Show.cancelled_at,
        )
        .join(Event, Event.id == Show.event_id)
        .join(Venue, Venue.id == Show.venue_id)
        .where(Show.id == show_id)
    )
    return dict(row.mappings().one())


async def _show_brief(session: AsyncSession, show_id: uuid.UUID):
    """The event title, start time and venue name of a show."""
    row = await session.execute(
        select(Event.title, Show.starts_at, Venue.name)
        .join(Event, Event.id == Show.event_id)
        .join(Venue, Venue.id == Show.venue_id)
        .where(Show.id == show_id)
    )
    return row.one()


async def _email_show_changed(session: AsyncSession, event: Outbox) -> partial | None:
    """To a buyer (`order_id`) or an invited guest (`ticket_id`) of a show an admin moved. Not once
    the show or the order is cancelled: another email says so."""
    payload = event.payload
    show_id = uuid.UUID(payload["show_id"])
    # This and the times are as when the show moved: a retry must send the same text (see _key).
    unpaid = payload.get("unpaid", False)
    if "order_id" in payload:
        who = select(User.email, User.full_name).join(Order, Order.user_id == User.id)
        who = who.where(Order.id == uuid.UUID(payload["order_id"]))
        if not unpaid:
            who = who.where(Order.status == "PAID")
    else:
        who = select(Ticket.guest_email, Ticket.guest_name)
        who = who.where(Ticket.id == uuid.UUID(payload["ticket_id"]))
    who = who.where(exists().where(Show.id == show_id, Show.cancelled_at.is_(None)))
    person = (await session.execute(who)).first()
    if person is None:  # cancelled, or an invitation withdrawn, meanwhile
        return None
    email, name = person
    title, starts_at, venue = await _show_brief(session, show_id)
    after = payload.get("after", starts_at.isoformat())  # an older release stored none
    mail = render(
        "show_changed",
        name=name,
        title=title,
        venue=venue,
        before=datetime.fromisoformat(payload["before"]),
        after=datetime.fromisoformat(after),
        unpaid=unpaid,
    )
    return partial(send_email, email, mail, idempotency_key=_key(event))


async def _email_show_cancelled(session: AsyncSession, event: Outbox) -> partial | None:
    """To an invited guest. Buyers hear it with their money, in MoneyToReturn."""
    ticket = await session.get(Ticket, uuid.UUID(event.payload["ticket_id"]))
    if ticket is None:
        return None
    return await _tell_guest(
        session, event, "show_cancelled", ticket.guest_email, ticket.guest_name, ticket.show_id
    )


async def _email_invitation_cancelled(session: AsyncSession, event: Outbox) -> partial:
    payload = event.payload
    show_id = uuid.UUID(payload["show_id"])
    return await _tell_guest(
        session, event, "invitation_cancelled", payload["email"], payload["name"], show_id
    )


async def _tell_guest(
    session: AsyncSession, event: Outbox, template: str, email: str, name: str, show_id: uuid.UUID
) -> partial:
    title, starts_at, venue = await _show_brief(session, show_id)
    mail = render(template, name=name, title=title, venue=venue, starts_at=starts_at)
    return partial(send_email, email, mail, idempotency_key=_key(event))


# Why money of a customer goes back, as the MoneyToReturn email says it after "vì" (3.8).
MONEY_REASONS = {
    "EXPIRED_SHORT": "đơn đã hết hạn trước khi nhận đủ tiền",
    "CANCELLED_SHORT": "bạn đã huỷ đơn trước khi chuyển đủ tiền",
    "AMOUNT_MISMATCH": "tiền đến sau khi đơn hết hạn và không đủ tổng tiền của đơn",
    "NEEDS_REFUND": "tiền đến sau khi đơn hết hạn, lúc ghế đã không còn giữ được cho bạn",
    "DUPLICATE_PAYMENT": "đơn này đã được thanh toán hoặc đã đóng trước đó",
    "OVERPAID": "số tiền nhiều hơn tổng tiền của đơn. Vé của bạn vẫn giữ nguyên",
    "SHOW_CANCELLED": "suất diễn đã bị huỷ",
    "ORDER_CANCELLED": "đơn đã được huỷ. Vé của đơn không còn dùng được",
}


async def _order_contact(session: AsyncSession, order_id: uuid.UUID) -> tuple[str, dict]:
    """The customer's email, and their name, the event title and the payment reference."""
    email, name, title, reference = (
        await session.execute(
            select(User.email, User.full_name, Event.title, Order.payment_reference)
            .select_from(Order)
            .join(User, User.id == Order.user_id)
            .join(Show, Show.id == Order.show_id)
            .join(Event, Event.id == Show.event_id)
            .where(Order.id == order_id)
        )
    ).one()
    return email, {"name": name, "title": title, "reference": reference}


async def _email_money_to_return(session: AsyncSession, event: Outbox) -> partial:
    payload = event.payload
    email, order = await _order_contact(session, uuid.UUID(payload["order_id"]))
    reason = MONEY_REASONS[payload["reason"]]
    mail = render("money_to_return", **order, amount=payload["amount"], reason=reason)
    return partial(send_email, email, mail, idempotency_key=_key(event))


async def _email_refunded(session: AsyncSession, event: Outbox) -> partial:
    payload = event.payload
    email, order = await _order_contact(session, uuid.UUID(payload["order_id"]))
    mail = render("order_refunded", **order, amount=payload["amount"])
    return partial(send_email, email, mail, idempotency_key=_key(event))


# Each does its work in the transaction that marks the event processed, or returns the email that
# process_outbox sends once that transaction is over.
HANDLERS = {
    "OrderPaid": _issue_tickets,
    "TicketsIssued": _email_tickets,
    "InvitationIssued": _email_invitation,
    "InvitationCancelled": _email_invitation_cancelled,
    "ShowChanged": _email_show_changed,
    "ShowCancelled": _email_show_cancelled,
    "MoneyToReturn": _email_money_to_return,
    "OrderRefunded": _email_refunded,
    "PasswordResetRequested": email_password_reset,
    "EmailVerificationRequested": email_verification,
    "EmailChangeRequested": email_change_link,
    "EmailChanged": email_changed,
    "PasswordChanged": password_changed,
}


# How long no other sender takes an email being sent, and so how long one waits whose worker died
# meanwhile. More than a slow mail server needs, at 10 seconds for each of its dozen answers.
SENDING = timedelta(minutes=5)


async def process_outbox(max_events: int = 100, event_types: Iterable[str] = HANDLERS) -> int:
    """Handles due outbox events of the given types, one at a time. Safe to run in several
    workers at once."""
    handled = 0
    while handled < max_events:
        async with SessionLocal() as session:
            event = await session.scalar(
                select(Outbox)
                .where(
                    Outbox.processed_at.is_(None),
                    Outbox.failed_at.is_(None),
                    Outbox.next_attempt_at <= func.now(),
                    Outbox.event_type.in_(list(event_types)),
                )
                .order_by(Outbox.next_attempt_at)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if event is None:
                return handled
            event_id, event_type, attempts = event.id, event.event_type, event.attempts + 1
            try:
                send = await HANDLERS[event_type](session, event)
                if send is not None:
                    # Committed first: no transaction or connection waits for the mail server.
                    event.next_attempt_at = func.now() + SENDING
                    await session.commit()
                    await asyncio.to_thread(send)
                event.processed_at = datetime.now(UTC)
                await session.commit()
            except Exception as exc:
                await session.rollback()
                log.exception("outbox event %s (%s) failed", event_id, event_type)
                retry = {"next_attempt_at": func.now() + timedelta(seconds=min(2**attempts, 3600))}
                await session.execute(
                    update(Outbox)
                    .where(Outbox.id == event_id)
                    .values(
                        attempts=attempts,
                        last_error=repr(exc)[:2000],
                        **({"failed_at": func.now()} if attempts >= MAX_ATTEMPTS else retry),
                    )
                )
                await session.commit()
        handled += 1
    return handled


# ---------- the buyer, whatever their role now (#24) ----------


@router.get("/me/orders", response_model=Page[MyOrderOut])
async def my_orders(
    limit: int = Query(default=20, ge=1, le=50),
    cursor: str | None = None,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> Page[MyOrderOut]:
    stmt = (
        select(Order, Show, Event.title, Venue.name)
        .join(Show, Show.id == Order.show_id)
        .join(Event, Event.id == Show.event_id)
        .join(Venue, Venue.id == Show.venue_id)
        .where(Order.user_id == user.id)
    )
    rows, next_cursor = await paginate(
        session, stmt, Order.created_at, cursor, limit, newest_first=True
    )
    items = [
        MyOrderOut(
            id=order.id,
            status=order.status,
            show_id=show.id,
            event_id=show.event_id,
            event_title=title,
            venue_name=venue,
            starts_at=show.starts_at,
            cancelled_at=show.cancelled_at,
            total=order.total,
            created_at=order.created_at,
            paid_at=order.paid_at,
        )
        for order, show, title, venue in rows
    ]
    return Page(items=items, next_cursor=next_cursor)


@router.get("/me/tickets", response_model=Page[MyTicketOut])
async def my_tickets(
    limit: int = Query(default=20, ge=1, le=50),
    cursor: str | None = None,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> Page[MyTicketOut]:
    stmt = (
        _tickets()
        .add_columns(Show.starts_at, Show.cancelled_at, Event.title, Venue.name)
        .join(Order, Order.id == Ticket.order_id)
        .join(Show, Show.id == Ticket.show_id)
        .join(Event, Event.id == Show.event_id)
        .join(Venue, Venue.id == Show.venue_id)
        # A cancelled show's orders wait for a refund: their tickets stay, marked cancelled.
        .where(
            Order.user_id == user.id,
            or_(Order.status == "PAID", Show.cancelled_at.is_not(None)),
        )
    )
    rows, next_cursor = await paginate(
        session, stmt, Ticket.created_at, cursor, limit, newest_first=True
    )
    items = [
        MyTicketOut(
            **_ticket_fields(ticket, seat, category),
            order_id=ticket.order_id,
            show_id=ticket.show_id,
            starts_at=starts_at,
            cancelled_at=cancelled_at,
            event_title=title,
            venue_name=venue,
        )
        for ticket, seat, category, starts_at, cancelled_at, title, venue in rows
    ]
    return Page(items=items, next_cursor=next_cursor)


@router.post("/orders/{order_id}/resend-tickets", status_code=202)
async def resend_my_tickets(
    order_id: uuid.UUID,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> Response:
    order = await session.get(Order, order_id)
    if order is None or order.user_id != user.id:
        raise not_found("Order")
    await email_tickets_again(session, order)
    await rate_limit(f"tickets-resend:{order_id}", RESENDS_PER_ORDER, RESEND_WINDOW)
    await session.commit()
    return Response(status_code=202)


# ---------- gate ----------


def _works_gate(user: User) -> ColumnElement[bool]:
    """Whether `user` may scan tickets of the Event in the query: its organizer, or someone the
    organizer listed. Read on every scan, so taking someone off the list works at once."""
    listed = exists().where(EventStaff.event_id == Event.id, EventStaff.user_id == user.id)
    if user.role != "organizer":  # a demoted organizer still owns the events
        return listed
    return or_(Event.organizer_id == user.id, listed)


@router.get("/me/gate-shows")
async def gate_shows(
    user: User = Depends(get_current_user), session: AsyncSession = Depends(get_session)
) -> list[GateShowOut]:
    """The shows whose gate the caller works now. Not by calendar day: a show at 00:30 opens
    its gates the evening before, and one at 22:00 still lets people in after midnight."""
    now = datetime.now(UTC)
    rows = await session.execute(
        select(
            Show.id.label("show_id"),
            Show.starts_at,
            Event.title.label("event_title"),
            Venue.name.label("venue_name"),
        )
        .join(Event, Event.id == Show.event_id)
        .join(Venue, Venue.id == Show.venue_id)
        .where(
            Show.starts_at.between(now - GATE_CLOSES, now + timedelta(hours=24)),
            Event.status == "PUBLISHED",
            Show.cancelled_at.is_(None),
            _works_gate(user),
        )
        .order_by(Show.starts_at, Show.id)
    )
    return [GateShowOut(**row) for row in rows.mappings()]


@router.get("/shows/{show_id}/check-ins/summary")
async def check_in_summary(
    show_id: uuid.UUID,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> CheckInSummaryOut:
    allowed = select(_works_gate(user)).select_from(Event).join(Show, Show.event_id == Event.id)
    if not await session.scalar(allowed.where(Show.id == show_id)):
        raise not_found("Show")
    rows = await session.execute(
        select(
            TicketCategory.id.label("category_id"),
            TicketCategory.name,
            func.count(Ticket.id).label("tickets"),
            func.count(Ticket.checked_in_at).label("checked_in"),
        )
        # show_id too, though the category implies it: tickets are indexed by show, not by category.
        .outerjoin(Ticket, and_(Ticket.category_id == TicketCategory.id, Ticket.show_id == show_id))
        .where(TicketCategory.show_id == show_id)
        .group_by(TicketCategory.id, TicketCategory.name)
        .order_by(TicketCategory.id)
    )
    categories = [CategoryCheckIns(**row) for row in rows.mappings()]
    return CheckInSummaryOut(
        show_id=show_id,
        tickets=sum(c.tickets for c in categories),
        checked_in=sum(c.checked_in for c in categories),
        categories=categories,
    )


@router.post("/check-ins", response_model=CheckInOut, response_model_exclude_none=True)
async def check_in(
    body: CheckInIn,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> CheckInOut:
    found = (
        await session.execute(
            select(
                Ticket.id,
                Ticket.show_id,
                Show.cancelled_at,
                Show.starts_at,
                _works_gate(user).label("allowed"),
            )
            .join(Show, Show.id == Ticket.show_id)
            .join(Event, Event.id == Show.event_id)
            .where(Ticket.code == body.code)
            # Waits for the show being moved or cancelled, and then sees it. A ticket scanned
            # meanwhile would be used up, and refused on the new day.
            .with_for_update(read=True, of=Show)
        )
    ).first()
    if found is None:
        raise not_found("Ticket")
    if not found.allowed:
        raise forbidden()
    # Friday's ticket at Saturday's gate of the same event: refused, and left unused.
    if found.show_id != body.show_id:
        return CheckInOut(valid=False, reason="WRONG_SHOW")
    if found.cancelled_at is not None:
        return CheckInOut(valid=False, reason="SHOW_CANCELLED")
    now = datetime.now(UTC)
    if now < found.starts_at - GATE_OPENS:
        return CheckInOut(valid=False, reason="TOO_EARLY")
    if now > found.starts_at + GATE_CLOSES:
        return CheckInOut(valid=False, reason="TOO_LATE")
    # Two gates scanning at once: only one UPDATE finds checked_in_at still NULL.
    checked_in_at = await session.scalar(
        update(Ticket)
        .where(Ticket.id == found.id, Ticket.checked_in_at.is_(None))
        .values(checked_in_at=func.now(), checked_in_by=user.id)
        .returning(Ticket.checked_in_at)
        .execution_options(synchronize_session=False)
    )
    await session.commit()
    if checked_in_at is None:
        first = await session.scalar(select(Ticket.checked_in_at).where(Ticket.id == found.id))
        return CheckInOut(valid=False, reason="ALREADY_CHECKED_IN", checked_in_at=first)
    _, seat, category = (await session.execute(_tickets().where(Ticket.id == found.id))).one()
    seat_label = SeatLabel(section=seat.section, row_label=seat.row_label, number=seat.number)
    return CheckInOut(valid=True, checked_in_at=checked_in_at, seat=seat_label, category=category)


@router.post("/check-ins/undo", status_code=204)
async def undo_check_in(
    body: TicketCodeIn,
    user: User = Depends(require_role("organizer")),
    session: AsyncSession = Depends(get_session),
) -> Response:
    """For a ticket scanned by mistake: it opens the gate again. For the event's organizer alone,
    since whoever can do this can let two people in with one ticket, and always recorded."""
    found = (
        await session.execute(
            select(Ticket, Event.organizer_id)
            .join(Show, Show.id == Ticket.show_id)
            .join(Event, Event.id == Show.event_id)
            .where(Ticket.code == body.code)
            .with_for_update(of=Ticket)
        )
    ).first()
    if found is None:
        raise not_found("Ticket")
    ticket, organizer_id = found
    if organizer_id != user.id:
        raise forbidden()
    if ticket.checked_in_at is None:
        raise invalid_state("This ticket has not been scanned.")
    scan = {
        "checked_in_at": ticket.checked_in_at.isoformat(),
        "checked_in_by": ticket.checked_in_by and str(ticket.checked_in_by),
    }
    session.add(
        AdminAction(admin_id=user.id, action="undo_check_in", target_id=ticket.id, details=scan)
    )
    ticket.checked_in_at = ticket.checked_in_by = None
    await session.commit()
    return Response(status_code=204)
