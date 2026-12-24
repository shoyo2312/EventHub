"""Admin: event review (US-04), venues (US-03), roles (US-06), flagged payments (US-22), and
finding out what happened to an order (roadmap 3.9)."""

import logging
import uuid
from typing import Literal

import sentry_sdk
from fastapi import APIRouter, Depends, Query, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import BigInteger, and_, delete, exists, func, insert, select, text, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.router import UserOut
from app.auth.security import require_role
from app.catalog.router import (
    EDITABLE,
    CategoryOut,
    CategoryPatch,
    EventOut,
    EventPatch,
    ShowOut,
    VenueOut,
    _future,
    _sale_before_show,
    _shows_out,
    save_category,
    venues_out,
)
from app.db import get_session
from app.errors import forbidden, invalid_state, not_found, show_cancelled, validation_error
from app.models import (
    ORDER_STATUSES,
    AdminAction,
    Event,
    Hold,
    HoldSeat,
    Order,
    Outbox,
    PaymentEvent,
    Seat,
    Show,
    ShowSeat,
    Ticket,
    TicketCategory,
    User,
    Venue,
)
from app.payments.router import (
    _lock_order,
    accept_short_order,
    confirm_payment,
    money_to_return,
)
from app.schemas import LocalDatetime, Page, decode_cursor, encode_cursor
from app.ticketing.router import (
    SeatLabel,
    TicketOut,
    _ticket_fields,
    _tickets,
    email_tickets_again,
)

# One object, so an endpoint that also asks for the admin reuses the router's check.
admin_only = require_role("admin")
router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(admin_only)])
log = logging.getLogger(__name__)


class Audit:
    """`audit: Audit = Depends()`, then `audit("refund_order", order_id, note=...)` before the
    commit, so an action and its record are saved together or not at all (roadmap 1.8)."""

    def __init__(
        self, admin: User = Depends(admin_only), session: AsyncSession = Depends(get_session)
    ):
        self.admin, self.session = admin, session

    def __call__(self, action: str, target_id: uuid.UUID, **details) -> None:
        self.session.add(
            AdminAction(admin_id=self.admin.id, action=action, target_id=target_id, details=details)
        )


EventStatus = Literal["DRAFT", "PENDING_REVIEW", "PUBLISHED", "REJECTED"]


class RejectIn(BaseModel):
    reason: str = Field(min_length=1, max_length=1000)


class RowIn(BaseModel):
    row_label: str = Field(min_length=1, max_length=20)
    seats: int = Field(ge=1, le=500)


class SectionIn(BaseModel):
    section: str = Field(min_length=1, max_length=20)
    rows: list[RowIn] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def _unique_rows(self):
        labels = [r.row_label for r in self.rows]
        if len(set(labels)) != len(labels):
            raise ValueError(f"row labels in section {self.section} must be unique")
        return self


MAX_VENUE_SEATS = 100_000  # ~1.2 s to create; the largest stadiums in Vietnam hold ~40k


class VenueIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    city: str = Field(min_length=1, max_length=100)
    address: str = Field(min_length=1, max_length=500)
    sections: list[SectionIn] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def _unique_sections(self):
        names = [s.section for s in self.sections]
        if len(set(names)) != len(names):
            raise ValueError("section names must be unique")
        if sum(r.seats for s in self.sections for r in s.rows) > MAX_VENUE_SEATS:
            raise ValueError(f"a venue holds at most {MAX_VENUE_SEATS} seats")
        return self


class CancelIn(BaseModel):
    reason: str = Field(min_length=1, max_length=1000)


class CancelOut(BaseModel):
    show_id: uuid.UUID
    cancelled_at: LocalDatetime
    orders_to_refund: int
    orders_expired: int


class RescheduleIn(BaseModel):
    starts_at: AwareDatetime


class RoleIn(BaseModel):
    role: Literal["customer", "organizer", "admin"]


@router.get("/events", response_model=Page[EventOut])
async def review_queue(
    status: EventStatus = "PENDING_REVIEW",
    limit: int = Query(default=20, ge=1, le=50),
    cursor: str | None = None,
    session: AsyncSession = Depends(get_session),
) -> Page[EventOut]:
    stmt = (
        select(Event)
        .where(Event.status == status)
        .order_by(Event.created_at, Event.id)  # oldest first
        .limit(limit + 1)
    )
    if cursor is not None:
        stmt = stmt.where(tuple_(Event.created_at, Event.id) > tuple_(*decode_cursor(cursor)))
    events = (await session.scalars(stmt)).all()
    last = events[limit - 1] if len(events) > limit else None
    return Page(
        items=[EventOut.model_validate(e) for e in events[:limit]],
        next_cursor=last and encode_cursor(last.created_at, last.id),
    )


async def _review(session: AsyncSession, event_id: uuid.UUID, *where, **values) -> Event:
    event = await session.scalar(
        update(Event)
        .where(Event.id == event_id, Event.status == "PENDING_REVIEW", *where)
        .values(**values)
        .returning(Event)
    )
    if event is None:
        if await session.get(Event, event_id) is None:
            raise not_found("Event")
        raise invalid_state(
            "Only PENDING_REVIEW events can be approved or rejected, and approved only while"
            " a show is still to come."
        )
    return event  # the caller audits and commits


@router.post("/events/{event_id}/approve", response_model=EventOut)
async def approve(
    event_id: uuid.UUID, audit: Audit = Depends(), session: AsyncSession = Depends(get_session)
) -> Event:
    # Its shows may have started while it waited: there would be nothing to sell (#62).
    to_come = exists().where(Show.event_id == Event.id, Show.starts_at > func.now())
    event = await _review(
        session, event_id, to_come, status="PUBLISHED", published_at=func.now(), reject_reason=None
    )
    audit("approve_event", event_id)
    await session.commit()
    return event


@router.post("/events/{event_id}/reject", response_model=EventOut)
async def reject(
    event_id: uuid.UUID,
    body: RejectIn,
    audit: Audit = Depends(),
    session: AsyncSession = Depends(get_session),
) -> Event:
    event = await _review(session, event_id, status="REJECTED", reject_reason=body.reason)
    audit("reject_event", event_id, reason=body.reason)
    await session.commit()
    return event


@router.patch("/events/{event_id}", response_model=EventOut)
async def edit_event(
    event_id: uuid.UUID,
    body: EventPatch,
    audit: Audit = Depends(),
    session: AsyncSession = Depends(get_session),
) -> Event:
    """Fixes a typo without another review (#36). Organizers edit their own drafts."""
    event = await session.get(Event, event_id, with_for_update=True)
    if event is None:
        raise not_found("Event")
    if event.status in EDITABLE:
        raise invalid_state("The organizer can still edit this event.")
    after = body.model_dump(exclude_none=True)
    if not after:
        raise validation_error("Give a title, a description or a genre.")
    audit("edit_event", event_id, before={f: getattr(event, f) for f in after}, after=after)
    for field, value in after.items():
        setattr(event, field, value)
    await session.commit()
    await session.refresh(event)
    return event


@router.patch("/ticket-categories/{category_id}", response_model=CategoryOut)
async def edit_category(
    category_id: uuid.UUID,
    body: CategoryPatch,
    audit: Audit = Depends(),
    session: AsyncSession = Depends(get_session),
) -> TicketCategory:
    """Organizers cannot change a price once the event is submitted (#50)."""
    category = await session.get(TicketCategory, category_id, with_for_update=True)
    if category is None:
        raise not_found("Ticket category")
    after = body.model_dump(exclude_none=True)
    if not after:
        raise validation_error("Give a name or a price.")
    before = {f: getattr(category, f) for f in after}
    audit("edit_category", category_id, before=before, after=after)
    return await save_category(session, category, body)


# Every order with money in it waits for a refund, and its customer hears how much: what they
# sent, without what was already announced when it came: a surplus (OVERPAID), or a transfer
# that was one too many (DUPLICATE_PAYMENT).
# One statement, so 5,000 orders take one round trip (3.12).
_REFUND_ON_CANCEL = text("""
    WITH refunded AS (
        UPDATE orders o SET status = 'NEEDS_REFUND', updated_at = now()
        WHERE o.show_id = :show_id
          AND (o.status = 'PAID' OR (o.status = 'PENDING'
               AND EXISTS (SELECT 1 FROM payment_events p WHERE p.order_id = o.id)))
        RETURNING o.id, o.total
    )
    INSERT INTO outbox (event_type, aggregate_id, payload)
    SELECT 'MoneyToReturn', r.id, jsonb_build_object(
        'order_id', r.id,
        'amount', least(r.total, coalesce(sum(p.amount), 0)),
        'reason', 'SHOW_CANCELLED')
    FROM refunded r LEFT JOIN payment_events p
        ON p.order_id = r.id AND p.outcome <> 'DUPLICATE_PAYMENT'
    GROUP BY r.id, r.total
""")

# Told that a show moved: its buyers, customers who saw the old time and may still pay or be
# accepted, and the guests it invited.
_TELL_SHOW_CHANGED = text("""
    INSERT INTO outbox (event_type, aggregate_id, payload)
    SELECT 'ShowChanged', id, jsonb_build_object(
        'order_id', id, 'show_id', show_id, 'before', CAST(:before AS text),
        'unpaid', status <> 'PAID')
    FROM orders WHERE show_id = :show_id AND status IN ('PAID', 'PENDING', 'NEEDS_REVIEW')
    UNION ALL
    SELECT 'ShowChanged', id, jsonb_build_object(
        'ticket_id', id, 'show_id', show_id, 'before', CAST(:before AS text))
    FROM tickets WHERE show_id = :show_id AND order_id IS NULL
""")


# Guests paid nothing, so no refund email tells them.
_TELL_GUESTS_CANCELLED = text("""
    INSERT INTO outbox (event_type, aggregate_id, payload)
    SELECT 'ShowCancelled', id, jsonb_build_object('ticket_id', id)
    FROM tickets WHERE show_id = :show_id AND order_id IS NULL
""")


@router.post("/shows/{show_id}/cancel")
async def cancel_show(
    show_id: uuid.UUID,
    body: CancelIn,
    audit: Audit = Depends(),
    session: AsyncSession = Depends(get_session),
) -> CancelOut:
    """The singer is ill (#53). One transaction: nothing is sold for the show after it, and
    every order is left where it belongs. The show row it updates first is what a transfer
    waits on (payments._lock_order)."""
    cancelled_at = await session.scalar(
        update(Show)
        .where(Show.id == show_id, Show.cancelled_at.is_(None))
        .values(cancelled_at=func.now(), cancel_reason=body.reason)
        .returning(Show.cancelled_at)
        .execution_options(synchronize_session=False)
    )
    if cancelled_at is None:
        if await session.get(Show, show_id) is None:
            raise not_found("Show")
        raise invalid_state("This show is already cancelled.")
    refunds = (await session.execute(_REFUND_ON_CANCEL, {"show_id": show_id})).rowcount
    await session.execute(_TELL_GUESTS_CANCELLED, {"show_id": show_id})
    expired = await session.execute(
        update(Order)
        .where(Order.show_id == show_id, Order.status == "PENDING")  # nothing received
        .values(status="EXPIRED")
        .execution_options(synchronize_session=False)
    )
    await session.execute(
        update(Hold)
        .where(Hold.show_id == show_id, Hold.status.in_(("HELD", "PAYING")))
        .values(status="EXPIRED")
        .execution_options(synchronize_session=False)
    )
    await session.execute(
        update(ShowSeat)
        .where(ShowSeat.show_id == show_id, ShowSeat.status == "HELD")
        .values(status="AVAILABLE", hold_id=None)
        .execution_options(synchronize_session=False)
    )
    out = CancelOut(
        show_id=show_id,
        cancelled_at=cancelled_at,
        orders_to_refund=refunds,
        orders_expired=expired.rowcount,
    )
    audit(
        "cancel_show",
        show_id,
        reason=body.reason,
        orders_to_refund=out.orders_to_refund,
        orders_expired=out.orders_expired,
    )
    await session.commit()
    return out


@router.patch("/shows/{show_id}", response_model=ShowOut)
async def reschedule_show(
    show_id: uuid.UUID,
    body: RescheduleIn,
    audit: Audit = Depends(),
    session: AsyncSession = Depends(get_session),
) -> ShowOut:
    """Moves a show that has sold tickets, which its organizer cannot (#49). Everyone with a
    ticket gets an email."""
    show = await session.get(Show, show_id, with_for_update=True)
    if show is None:
        raise not_found("Show")
    if show.cancelled_at is not None:
        raise show_cancelled()
    _future(body.starts_at)
    before = show.starts_at.isoformat()
    show.starts_at = body.starts_at
    _sale_before_show(show)
    audit("reschedule_show", show_id, before=before, after=body.starts_at.isoformat())
    await session.execute(_TELL_SHOW_CHANGED, {"show_id": show_id, "before": before})
    await session.commit()
    [out] = await _shows_out(session, Show.id == show_id)
    return out


@router.post("/venues", status_code=201, response_model=VenueOut)
async def create_venue(
    body: VenueIn, audit: Audit = Depends(), session: AsyncSession = Depends(get_session)
) -> VenueOut:
    venue = Venue(name=body.name, city=body.city, address=body.address)
    session.add(venue)
    await session.flush()
    # Inserted in declaration order. uuidv7() is monotonic within a session, so ordering
    # seats by id later reproduces this order (the seat map relies on it).
    await session.execute(
        insert(Seat),
        [
            {"venue_id": venue.id, "section": s.section, "row_label": r.row_label, "number": n}
            for s in body.sections
            for r in s.rows
            for n in range(1, r.seats + 1)
        ],
    )
    audit("create_venue", venue.id, name=body.name)
    await session.commit()
    return (await venues_out(session, [venue.id]))[0]


@router.delete("/venues/{venue_id}", status_code=204)
async def delete_venue(
    venue_id: uuid.UUID, audit: Audit = Depends(), session: AsyncSession = Depends(get_session)
) -> Response:
    """A venue entered wrong is deleted, then created again (#59). Only while no show uses it,
    since a show's seats point at the venue's."""
    # Locked: adding a show takes a key-share lock on this row, so it is either seen below or
    # waits, then fails on the foreign key.
    venue = await session.get(Venue, venue_id, with_for_update=True)
    if venue is None:
        raise not_found("Venue")
    if await session.scalar(select(exists().where(Show.venue_id == venue_id))):
        raise invalid_state("This venue is used by a show. Delete its shows first.")
    await session.execute(delete(Seat).where(Seat.venue_id == venue_id))
    await session.delete(venue)
    audit("delete_venue", venue_id, name=venue.name)
    await session.commit()
    return Response(status_code=204)


@router.patch("/users/{user_id}", response_model=UserOut)
async def set_role(
    user_id: uuid.UUID,
    body: RoleIn,
    admin: User = Depends(admin_only),
    audit: Audit = Depends(),
    session: AsyncSession = Depends(get_session),
) -> User:
    if body.role != "admin":
        # Only another admin can remove an admin role, and that admin is still one once the
        # change commits: there is always an admin left.
        if user_id == admin.id:
            raise invalid_state("You cannot remove your own admin role.")
        # Every admin row, locked in one order. Of two admins demoting each other, the
        # second waits, then no longer finds itself among the admins.
        admins = await session.scalars(
            select(User.id).where(User.role == "admin").order_by(User.id).with_for_update()
        )
        if admin.id not in set(admins):
            raise forbidden()
    # Whoever registered an address first may not be its owner: staff must have verified theirs.
    # Never asked of a demotion, so power can always be taken away.
    owner = [] if body.role == "customer" else [User.email_verified_at.is_not(None)]
    user = await session.scalar(
        update(User).where(User.id == user_id, *owner).values(role=body.role).returning(User)
    )
    if user is None:
        if await session.get(User, user_id) is None:
            raise not_found("User")
        raise invalid_state("This user must verify their email before they get this role.")
    audit("set_role", user_id, role=body.role)
    await session.commit()
    if body.role == "admin":
        with sentry_sdk.new_scope() as scope:
            scope.fingerprint = [uuid.uuid4().hex]  # its own issue: only a new one sends an alert
            log.error("User %s was made an admin by %s. Not you? Take it back", user_id, admin.id)
    return user


@router.get("/users", response_model=list[UserOut])
async def find_users(
    email: str = Query(min_length=1, max_length=320), session: AsyncSession = Depends(get_session)
) -> list[User]:
    """The first 20 whose email starts with this, case ignored: a whole address finds its one
    user, with the id and role that PATCH /admin/users/{id} needs."""
    starts = func.lower(User.email).startswith(email.strip().lower(), autoescape=True)
    # ~<~ is the order of ix_users_email_prefix; a plain ORDER BY makes Postgres walk the
    # other email index and test every user.
    by_email = text("lower(users.email) USING ~<~")
    return list(await session.scalars(select(User).where(starts).order_by(by_email).limit(20)))


@router.get("/users/{user_id}", response_model=UserOut)
async def user_detail(user_id: uuid.UUID, session: AsyncSession = Depends(get_session)) -> User:
    """Who an `organizer_id` or an `admin_id` is."""
    user = await session.get(User, user_id)
    if user is None:
        raise not_found("User")
    return user


# ---------- flagged orders and payments (US-22) ----------

FLAGGED_ORDERS = ("NEEDS_REVIEW", "NEEDS_REFUND")
FLAGGED_PAYMENTS = ("UNMATCHED", "DUPLICATE_PAYMENT", "OVERPAID")


class NoteIn(BaseModel):
    note: str = Field(min_length=1, max_length=1000)


class ApplyIn(NoteIn):
    order_id: uuid.UUID


class AdminOrderOut(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    show_id: uuid.UUID
    status: str
    total: int
    amount_received: int  # what refunding the order returns
    payment_reference: str
    resolution_note: str | None
    created_at: LocalDatetime
    paid_at: LocalDatetime | None


async def _received(session: AsyncSession, order_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    """The transfers of each order, except DUPLICATE_PAYMENT ones, which are flagged and
    refunded on their own. An OVERPAID surplus is still in it: see _orders_out."""
    rows = await session.execute(
        select(PaymentEvent.order_id, func.sum(PaymentEvent.amount).cast(BigInteger))
        .where(
            PaymentEvent.order_id.in_(order_ids),
            PaymentEvent.outcome != "DUPLICATE_PAYMENT",
        )
        .group_by(PaymentEvent.order_id)
    )
    return dict(rows.all())


async def _orders_out(session: AsyncSession, orders: list[Order]) -> list[AdminOrderOut]:
    ids = [o.id for o in orders]
    received = await _received(session, ids)
    # A surplus is flagged, and refunded, on its own transfer (_payments_out): not here again.
    overpaid = set(
        await session.scalars(
            select(PaymentEvent.order_id).where(
                PaymentEvent.order_id.in_(ids), PaymentEvent.outcome == "OVERPAID"
            )
        )
    )
    received |= {o.id: o.total for o in orders if o.id in overpaid}
    fields = AdminOrderOut.model_fields.keys() - {"amount_received"}
    return [
        AdminOrderOut.model_validate(
            {f: getattr(o, f) for f in fields} | {"amount_received": received.get(o.id, 0)}
        )
        for o in orders
    ]


class AdminPaymentOut(BaseModel):
    id: uuid.UUID
    provider_transaction_id: str
    order_id: uuid.UUID | None
    amount: int
    # What goes back: the whole transfer, or only the surplus if OVERPAID. None if not flagged.
    refund_amount: int | None
    transfer_content: str
    outcome: str | None
    received_at: LocalDatetime
    resolved_at: LocalDatetime | None
    resolution_note: str | None


async def _payments_out(session: AsyncSession, events: list[PaymentEvent]) -> list[AdminPaymentOut]:
    overpaid = [e.order_id for e in events if e.outcome == "OVERPAID"]
    received = await _received(session, overpaid)
    totals = dict(
        (await session.execute(select(Order.id, Order.total).where(Order.id.in_(overpaid)))).all()
    )
    fields = AdminPaymentOut.model_fields.keys() - {"refund_amount"}
    return [
        AdminPaymentOut.model_validate(
            {f: getattr(e, f) for f in fields}
            | {
                "refund_amount": received[e.order_id] - totals[e.order_id]
                if e.outcome == "OVERPAID"
                else e.amount
                if e.outcome in FLAGGED_PAYMENTS
                else None
            }
        )
        for e in events
    ]


@router.get("/orders", response_model=Page[AdminOrderOut])
async def search_orders(
    status: Literal[*ORDER_STATUSES] | None = None,
    reference: str | None = Query(default=None, min_length=1, max_length=20),
    email: str | None = Query(default=None, min_length=1, max_length=320),
    limit: int = Query(default=20, ge=1, le=50),
    cursor: str | None = None,
    session: AsyncSession = Depends(get_session),
) -> Page[AdminOrderOut]:
    """The flagged queue, or with a reference or an email that customer's orders, any status."""
    searched = reference is not None or email is not None
    if not searched and status not in (None, *FLAGGED_ORDERS):
        # It would read every order: only the flagged ones are indexed by status.
        raise validation_error("Give a reference or an email to list orders of this status.")
    stmt = select(Order).order_by(Order.created_at, Order.id).limit(limit + 1)  # oldest first
    if reference is not None:
        stmt = stmt.where(Order.payment_reference == reference.strip().upper())
    if email is not None:
        # uq_users_email_lower finds the user, ix_orders_user_recent their orders in order.
        stmt = stmt.join(User, User.id == Order.user_id).where(
            func.lower(User.email) == email.strip().lower()
        )
    if status is not None:
        stmt = stmt.where(Order.status == status)
    elif not searched:
        stmt = stmt.where(Order.status.in_(FLAGGED_ORDERS))
    if cursor is not None:
        stmt = stmt.where(tuple_(Order.created_at, Order.id) > tuple_(*decode_cursor(cursor)))
    orders = (await session.scalars(stmt)).all()
    last = orders[limit - 1] if len(orders) > limit else None
    return Page(
        items=await _orders_out(session, orders[:limit]),
        next_cursor=last and encode_cursor(last.created_at, last.id),
    )


class OrderSeatOut(SeatLabel):
    category: str
    price: int


class OutboxOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    event_type: str
    aggregate_id: uuid.UUID
    attempts: int
    next_attempt_at: LocalDatetime
    last_error: str | None
    processed_at: LocalDatetime | None
    failed_at: LocalDatetime | None
    created_at: LocalDatetime


class AdminTicketOut(TicketOut):
    checked_in_by: str | None  # the email of whoever scanned it


class AdminOrderDetailOut(AdminOrderOut):
    pay_by: LocalDatetime | None  # only while PENDING
    event_title: str
    starts_at: LocalDatetime
    customer: UserOut
    seats: list[OrderSeatOut]
    tickets: list[AdminTicketOut]
    payments: list[AdminPaymentOut]  # every transfer, oldest first
    # Issuing tickets and sending emails, oldest first; gone 90 days after it was done.
    events: list[OutboxOut]


@router.get("/orders/{order_id}", response_model=AdminOrderDetailOut)
async def order_detail(
    order_id: uuid.UUID, session: AsyncSession = Depends(get_session)
) -> AdminOrderDetailOut:
    """Everything about one order, to answer "I paid, where are my tickets?"."""
    found = (
        await session.execute(
            select(Order, User, Hold.expires_at, Event.title, Show.starts_at)
            .join(User, User.id == Order.user_id)
            .join(Hold, Hold.id == Order.hold_id)
            .join(Show, Show.id == Order.show_id)
            .join(Event, Event.id == Show.event_id)
            .where(Order.id == order_id)
        )
    ).first()
    if found is None:
        raise not_found("Order")
    order, customer, pay_by, title, starts_at = found
    seats = await session.execute(
        select(
            Seat.section,
            Seat.row_label,
            Seat.number,
            TicketCategory.name.label("category"),
            HoldSeat.price,
        )
        .join(Seat, Seat.id == HoldSeat.seat_id)
        .join(
            ShowSeat,
            and_(ShowSeat.show_id == HoldSeat.show_id, ShowSeat.seat_id == HoldSeat.seat_id),
        )
        .join(TicketCategory, TicketCategory.id == ShowSeat.category_id)
        .where(HoldSeat.hold_id == order.hold_id)
        .order_by(Seat.id)
    )
    tickets = await session.execute(
        _tickets()
        .add_columns(User.email)
        .outerjoin(User, User.id == Ticket.checked_in_by)
        .where(Ticket.order_id == order_id)
        .order_by(Seat.id)
    )
    payments = await session.scalars(
        select(PaymentEvent)
        .where(PaymentEvent.order_id == order_id)
        .order_by(PaymentEvent.received_at, PaymentEvent.id)
    )
    events = await session.scalars(
        select(Outbox).where(Outbox.aggregate_id == order_id).order_by(Outbox.created_at, Outbox.id)
    )
    [summary] = await _orders_out(session, [order])
    return AdminOrderDetailOut(
        **summary.model_dump(),
        pay_by=pay_by if order.status == "PENDING" else None,
        event_title=title,
        starts_at=starts_at,
        customer=UserOut.model_validate(customer),
        seats=[OrderSeatOut(**row) for row in seats.mappings()],
        tickets=[
            AdminTicketOut(**_ticket_fields(*row), checked_in_by=scanner)
            for *row, scanner in tickets
        ],
        payments=await _payments_out(session, list(payments)),
        events=[OutboxOut.model_validate(e) for e in events],
    )


@router.post("/orders/{order_id}/resend-tickets", status_code=202)
async def resend_tickets(
    order_id: uuid.UUID, audit: Audit = Depends(), session: AsyncSession = Depends(get_session)
) -> Response:
    order = await session.get(Order, order_id)
    if order is None:
        raise not_found("Order")
    await email_tickets_again(session, order)
    audit("resend_tickets", order_id)
    await session.commit()
    return Response(status_code=202)


async def _close_order(
    session: AsyncSession,
    audit: Audit,
    order_id: uuid.UUID,
    note: str,
    allowed: tuple[str, ...],
    to: str,
) -> AdminOrderOut:
    order = await session.scalar(
        update(Order)
        .where(Order.id == order_id, Order.status.in_(allowed))
        .values(status=to, resolution_note=note)
        .returning(Order)
    )
    if order is None:
        if await session.get(Order, order_id) is None:
            raise not_found("Order")
        raise invalid_state(f"Only {' or '.join(allowed)} orders can be marked {to}.")
    [out] = await _orders_out(session, [order])
    audit("refund_order" if to == "REFUNDED" else "resolve_order", order_id, note=note)
    if to == "REFUNDED":  # the customer hears that the money was sent (roadmap 3.8)
        payload = {"order_id": str(order_id), "amount": out.amount_received}
        session.add(Outbox(event_type="OrderRefunded", aggregate_id=order_id, payload=payload))
    await session.commit()
    return out


@router.post("/orders/{order_id}/cancel", response_model=AdminOrderOut)
async def cancel_order(
    order_id: uuid.UUID,
    body: NoteIn,
    audit: Audit = Depends(),
    session: AsyncSession = Depends(get_session),
) -> AdminOrderOut:
    """Takes one PAID order back, such as one bought for the wrong day: its tickets open no gate,
    its seats go on sale again, and its money waits for POST .../refund."""
    order = await _lock_order(session, order_id)
    if order is None:
        raise not_found("Order")
    if order.status != "PAID":
        raise invalid_state("Only PAID orders can be cancelled.")
    # Deleted, as a withdrawn invitation is: a seat has one ticket, and these are sold again. A gate
    # scanning one at this moment is before or after it.
    scans = await session.scalars(
        delete(Ticket)
        .where(Ticket.order_id == order_id)
        .returning(Ticket.checked_in_at)
        .execution_options(synchronize_session=False)
    )
    if any(scans):
        raise invalid_state("A ticket of this order has been scanned at the gate.")
    await session.execute(
        update(ShowSeat)
        .where(ShowSeat.hold_id == order.hold_id, ShowSeat.status == "SOLD")
        .values(status="AVAILABLE", hold_id=None)
        .execution_options(synchronize_session=False)
    )
    await session.execute(
        update(Hold)
        .where(Hold.id == order.hold_id, Hold.status == "CONFIRMED")
        .values(status="RELEASED")
        .execution_options(synchronize_session=False)
    )
    order.status, order.resolution_note = "NEEDS_REFUND", body.note
    [out] = await _orders_out(session, [order])
    money_to_return(session, order_id, out.amount_received, "ORDER_CANCELLED")
    audit("cancel_order", order_id, note=body.note, amount=out.amount_received)
    await session.commit()
    return out


@router.post("/orders/{order_id}/refund", response_model=AdminOrderOut)
async def refund_order(
    order_id: uuid.UUID,
    body: NoteIn,
    audit: Audit = Depends(),
    session: AsyncSession = Depends(get_session),
) -> AdminOrderOut:
    return await _close_order(session, audit, order_id, body.note, FLAGGED_ORDERS, "REFUNDED")


@router.post("/orders/{order_id}/accept", response_model=AdminOrderOut)
async def accept_order(
    order_id: uuid.UUID,
    body: NoteIn,
    audit: Audit = Depends(),
    session: AsyncSession = Depends(get_session),
) -> AdminOrderOut:
    """For a customer a little short, such as a bank fee: they get their seats and tickets."""
    order = await accept_short_order(session, order_id)
    order.resolution_note = body.note
    [out] = await _orders_out(session, [order])
    audit("accept_order", order_id, note=body.note, short=out.total - out.amount_received)
    await session.commit()
    return out


@router.post("/orders/{order_id}/resolve", response_model=AdminOrderOut)
async def resolve_order(
    order_id: uuid.UUID,
    body: NoteIn,
    audit: Audit = Depends(),
    session: AsyncSession = Depends(get_session),
) -> AdminOrderOut:
    return await _close_order(session, audit, order_id, body.note, ("NEEDS_REVIEW",), "RESOLVED")


@router.get("/payments", response_model=Page[AdminPaymentOut])
async def payments(
    flagged: bool = True,
    limit: int = Query(default=20, ge=1, le=50),
    cursor: str | None = None,
    session: AsyncSession = Depends(get_session),
) -> Page[AdminPaymentOut]:
    stmt = (
        select(PaymentEvent)
        .order_by(PaymentEvent.received_at, PaymentEvent.id)  # oldest first
        .limit(limit + 1)
    )
    if flagged:
        stmt = stmt.where(
            PaymentEvent.outcome.in_(FLAGGED_PAYMENTS), PaymentEvent.resolved_at.is_(None)
        )
    if cursor is not None:
        stmt = stmt.where(
            tuple_(PaymentEvent.received_at, PaymentEvent.id) > tuple_(*decode_cursor(cursor))
        )
    events = (await session.scalars(stmt)).all()
    last = events[limit - 1] if len(events) > limit else None
    return Page(
        items=await _payments_out(session, events[:limit]),
        next_cursor=last and encode_cursor(last.received_at, last.id),
    )


@router.post("/payments/{payment_id}/resolve", response_model=AdminPaymentOut)
async def resolve_payment(
    payment_id: uuid.UUID,
    body: NoteIn,
    audit: Audit = Depends(),
    session: AsyncSession = Depends(get_session),
) -> AdminPaymentOut:
    event = await session.scalar(
        update(PaymentEvent)
        .where(
            PaymentEvent.id == payment_id,
            PaymentEvent.outcome.in_(FLAGGED_PAYMENTS),
            PaymentEvent.resolved_at.is_(None),
        )
        # Appended, so the note an apply left (which order, and why) is kept.
        .values(
            resolved_at=func.now(),
            resolution_note=func.concat_ws("\n", PaymentEvent.resolution_note, body.note),
        )
        .returning(PaymentEvent)
    )
    if event is None:
        if await session.get(PaymentEvent, payment_id) is None:
            raise not_found("Payment")
        raise invalid_state("Only unresolved flagged payments can be resolved.")
    [out] = await _payments_out(session, [event])
    audit("resolve_payment", payment_id, note=body.note)
    await session.commit()
    return out


@router.post("/payments/{payment_id}/apply", response_model=AdminPaymentOut)
async def apply_payment(
    payment_id: uuid.UUID,
    body: ApplyIn,
    audit: Audit = Depends(),
    session: AsyncSession = Depends(get_session),
) -> AdminPaymentOut:
    """An UNMATCHED transfer whose order the admin identified (a mistyped reference) is
    applied to that order exactly as if its reference had matched."""
    # The order before the transfer, as record_payment does: neither can then hold what the other
    # is waiting for.
    if await _lock_order(session, body.order_id) is None:
        raise not_found("Order")
    # Conditional, so two admins applying the same transfer cannot both succeed.
    event = await session.scalar(
        update(PaymentEvent)
        .where(
            PaymentEvent.id == payment_id,
            PaymentEvent.outcome == "UNMATCHED",
            PaymentEvent.resolved_at.is_(None),
        )
        .values(order_id=body.order_id, resolution_note=body.note)
        .returning(PaymentEvent)
    )
    if event is None:
        if await session.get(PaymentEvent, payment_id) is None:
            raise not_found("Payment")
        raise invalid_state("Only unresolved UNMATCHED payments can be applied to an order.")
    # The outcome decides what happens next, as for a webhook: CONFIRMED or LATE_CONFIRMED
    # leaves the queue, OVERPAID or DUPLICATE_PAYMENT stays flagged for a refund.
    event.outcome = await confirm_payment(session, body.order_id)
    if event.outcome == "DUPLICATE_PAYMENT":  # confirm_payment does not know this transfer
        money_to_return(session, body.order_id, event.amount, event.outcome)
    [out] = await _payments_out(session, [event])
    audit("apply_payment", payment_id, order_id=str(body.order_id), note=body.note)
    await session.commit()
    return out


# ---------- dead letters (#140) ----------


@router.get("/outbox", response_model=Page[OutboxOut])
async def failed_events(
    limit: int = Query(default=20, ge=1, le=50),
    cursor: str | None = None,
    session: AsyncSession = Depends(get_session),
) -> Page[OutboxOut]:
    """Emails and ticket issues the worker gave up on, oldest first."""
    stmt = (
        select(Outbox)
        .where(Outbox.failed_at.is_not(None))
        .order_by(Outbox.failed_at, Outbox.id)
        .limit(limit + 1)
    )
    if cursor is not None:
        stmt = stmt.where(tuple_(Outbox.failed_at, Outbox.id) > tuple_(*decode_cursor(cursor)))
    rows = (await session.scalars(stmt)).all()
    last = rows[limit - 1] if len(rows) > limit else None
    return Page(
        items=[OutboxOut.model_validate(e) for e in rows[:limit]],
        next_cursor=last and encode_cursor(last.failed_at, last.id),
    )


@router.post("/outbox/{event_id}/retry", response_model=OutboxOut)
async def retry_event(
    event_id: uuid.UUID, audit: Audit = Depends(), session: AsyncSession = Depends(get_session)
) -> Outbox:
    event = await session.scalar(
        update(Outbox)
        .where(Outbox.id == event_id, Outbox.failed_at.is_not(None))
        .values(attempts=0, failed_at=None, next_attempt_at=func.now())
        .returning(Outbox)
    )
    if event is None:
        if await session.get(Outbox, event_id) is None:
            raise not_found("Outbox event")
        raise invalid_state("Only an event the worker gave up on can be retried.")
    audit("retry_event", event_id)
    await session.commit()
    return event


# ---------- audit log (roadmap 1.8) ----------


class AdminActionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    admin_id: uuid.UUID
    action: str
    target_id: uuid.UUID
    details: dict
    created_at: LocalDatetime


@router.get("/actions", response_model=Page[AdminActionOut])
async def admin_actions(
    target_id: uuid.UUID,
    limit: int = Query(default=20, ge=1, le=50),
    cursor: str | None = None,
    session: AsyncSession = Depends(get_session),
) -> Page[AdminActionOut]:
    """What admins did to one order, payment, user, event or venue, newest first."""
    stmt = (
        select(AdminAction)
        .where(AdminAction.target_id == target_id)
        .order_by(AdminAction.created_at.desc(), AdminAction.id.desc())
        .limit(limit + 1)
    )
    if cursor is not None:
        stmt = stmt.where(
            tuple_(AdminAction.created_at, AdminAction.id) < tuple_(*decode_cursor(cursor))
        )
    rows = (await session.scalars(stmt)).all()
    last = rows[limit - 1] if len(rows) > limit else None
    return Page(
        items=[AdminActionOut.model_validate(a) for a in rows[:limit]],
        next_cursor=last and encode_cursor(last.created_at, last.id),
    )
