"""Catalog (public browsing) and organizer endpoints: US-01, US-02, US-03, US-04, US-05, US-08."""

import asyncio
import secrets
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy import (
    Text,
    and_,
    case,
    cast,
    delete,
    exists,
    func,
    insert,
    literal,
    or_,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import UploadFile

from app.auth.security import get_optional_user, oauth2_scheme, require_role
from app.booking.router import expire_holds
from app.config import LOCAL_TZ, settings
from app.db import cached, get_session, rate_limit
from app.errors import (
    AppError,
    forbidden,
    invalid_state,
    not_found,
    show_cancelled,
    validation_error,
)
from app.models import (
    GENRES,
    Event,
    EventStaff,
    Hold,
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
from app.queue.router import queue_joined
from app.schemas import LocalDatetime, Page, PersonName, paginate
from app.storage import delete_public, save_public
from app.ticketing.router import (
    RESEND_WINDOW,
    RESENDS_PER_ORDER,
    TicketOut,
    _ticket_fields,
    _tickets,
)

router = APIRouter(tags=["catalog"])
organizer = require_role("organizer")

EDITABLE = ("DRAFT", "REJECTED")
# A show outside these has a mistyped year. The years 1 and 9999 cannot even be shown in local
# time: every list with such a show would fail.
MAX_AHEAD = timedelta(days=5 * 365)
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
MAX_POSTER_BYTES = 5 * 1024 * 1024
# Per organizer. Tickets are emailed with the same quota, which a stolen account could use up.
INVITATIONS_PER_HOUR = 500
Genre = Literal[GENRES]
POSTER_TYPES = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}


# ---------- schemas ----------


class EventIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=10_000)
    genre: Genre = "OTHER"


class EventPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=10_000)
    genre: Genre | None = None


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organizer_id: uuid.UUID
    title: str
    description: str
    genre: Genre
    status: str
    reject_reason: str | None
    poster_url: str | None
    seat_map_url: str | None
    published_at: LocalDatetime | None
    created_at: LocalDatetime


class CategoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    price: int


class VenueBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    city: str
    address: str


class ShowOut(BaseModel):
    id: uuid.UUID
    starts_at: LocalDatetime
    queue_enabled: bool
    sale_starts_at: LocalDatetime | None
    cancelled_at: LocalDatetime | None
    venue: VenueBrief
    categories: list[CategoryOut]
    available_seats: int


class EventDetail(EventOut):
    shows: list[ShowOut]


class EventBrief(BaseModel):
    id: uuid.UUID
    title: str
    genre: Genre
    poster_url: str | None


class ShowListItem(BaseModel):
    show_id: uuid.UUID
    starts_at: LocalDatetime
    event: EventBrief
    venue: VenueBrief
    min_price: int | None
    available_seats: int


class CategoryIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    price: int = Field(gt=0, le=10**12)
    sections: list[str] = Field(min_length=1)


class ShowIn(BaseModel):
    venue_id: uuid.UUID
    starts_at: AwareDatetime
    # On unless turned off: an organizer who forgets it gets a waiting room, not thousands of
    # customers racing for seats at once. A small show's queue lets everyone straight in.
    queue_enabled: bool = True
    sale_starts_at: AwareDatetime | None = Field(default=None, ge=EPOCH)
    categories: list[CategoryIn] = Field(min_length=1, max_length=20)


class ShowPatch(BaseModel):
    starts_at: AwareDatetime | None = None
    queue_enabled: bool | None = None
    # Sending null clears it: on sale right away.
    sale_starts_at: AwareDatetime | None = Field(default=None, ge=EPOCH)


class CategoryPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    price: int | None = Field(default=None, gt=0, le=10**12)


class SectionCount(BaseModel):
    section: str
    seats: int


class VenueOut(VenueBrief):
    sections: list[SectionCount]
    total_seats: int


class StaffIn(BaseModel):
    email: str = Field(min_length=1, max_length=320)


class StaffOut(BaseModel):
    user_id: uuid.UUID
    email: str


class CategoryRevenue(BaseModel):
    category_id: uuid.UUID
    name: str
    tickets_sold: int
    revenue: int
    invitations: int


class RevenueOut(BaseModel):
    show_id: uuid.UUID
    categories: list[CategoryRevenue]
    total_tickets_sold: int
    total_revenue: int
    total_invitations: int


class FunnelOut(BaseModel):
    show_id: uuid.UUID
    queue_joined: int | None  # 0 when the show has no waiting room, null while Redis is down
    customers: int  # who held seats
    holds: int
    checkouts: int  # holds that became an order
    paid: int
    hold_to_checkout_pct: float | None
    checkout_to_paid_pct: float | None
    median_choosing_seconds: float | None  # from holding seats to checking out
    median_paying_seconds: float | None  # from checking out to the transfer arriving
    waiting_for_admin: int  # NEEDS_REVIEW or NEEDS_REFUND


class SeatIdsIn(BaseModel):
    seat_ids: list[uuid.UUID] = Field(min_length=1, max_length=1000)


class InvitationIn(BaseModel):
    seat_id: uuid.UUID
    email: EmailStr
    full_name: PersonName


class InvitationOut(TicketOut):
    seat_id: uuid.UUID
    guest_email: str
    guest_name: str
    created_at: LocalDatetime


def _invitation_out(ticket: Ticket, seat: Seat, category: str) -> InvitationOut:
    return InvitationOut(
        **_ticket_fields(ticket, seat, category),
        seat_id=ticket.seat_id,
        guest_email=ticket.guest_email,
        guest_name=ticket.guest_name,
        created_at=ticket.created_at,
    )


# ---------- shared helpers ----------


async def _owned_event(
    session: AsyncSession, event_id: uuid.UUID, user: User, lock: bool = False
) -> Event:
    """403 if the caller can see the event but does not own it, 404 if they cannot see it.
    `lock` holds the event row until commit, so adding or deleting a show and submitting
    the event run one after the other, each seeing what the other committed."""
    event = await session.get(Event, event_id, with_for_update=lock or None)
    if event is None:
        raise not_found("Event")
    if event.organizer_id != user.id:
        raise forbidden() if event.status == "PUBLISHED" else not_found("Event")
    return event


async def _owned_show(
    session: AsyncSession, show_id: uuid.UUID, user: User, lock: bool = False
) -> Show:
    show = await session.get(Show, show_id)
    if show is None:
        raise not_found("Show")
    await _owned_event(session, show.event_id, user, lock)
    if lock and await session.get(Show, show_id, populate_existing=True) is None:
        raise not_found("Show")  # deleted while this waited for the lock
    return show


async def _no_such_show(
    session: AsyncSession, event_id: uuid.UUID, venue_id: uuid.UUID, starts_at: datetime
) -> None:
    """Two shows of one event at the same venue and time would sell each seat twice. The caller
    holds the event row, or another request could add the same show meanwhile."""
    same = (Show.event_id == event_id, Show.venue_id == venue_id, Show.starts_at == starts_at)
    if await session.scalar(select(exists().where(*same, Show.cancelled_at.is_(None)))):
        raise AppError(409, "SHOW_EXISTS", "This event has a show at this venue and time already.")


async def _has_ticket_holders(session: AsyncSession, show_id: uuid.UUID) -> bool:
    """Buyers, whose tickets may not be issued yet, customers whose money may be on its way or
    came short, or invited guests, who have no order."""
    return await session.scalar(
        select(
            or_(
                exists().where(
                    Order.show_id == show_id,
                    Order.status.in_(("PAID", "PENDING", "NEEDS_REVIEW")),
                ),
                exists().where(Ticket.show_id == show_id),
            )
        )
    )


async def _shows_out(session: AsyncSession, *where) -> list[ShowOut]:
    """Shows matching `where`, earliest first. Three queries, however many shows there are."""
    rows = (
        await session.execute(
            select(Show, Venue)
            .join(Venue, Venue.id == Show.venue_id)
            .where(*where)
            .order_by(Show.starts_at, Show.id)
        )
    ).all()
    categories: dict[uuid.UUID, list[CategoryOut]] = {show.id: [] for show, _ in rows}
    for c in await session.scalars(
        select(TicketCategory)
        .where(TicketCategory.show_id.in_(categories))
        .order_by(TicketCategory.id)
    ):
        categories[c.show_id].append(CategoryOut.model_validate(c))
    available = await _available_seats(session, list(categories))
    return [
        ShowOut(
            id=show.id,
            starts_at=show.starts_at,
            queue_enabled=show.queue_enabled,
            sale_starts_at=show.sale_starts_at,
            cancelled_at=show.cancelled_at,
            venue=VenueBrief.model_validate(venue),
            categories=categories[show.id],
            available_seats=available[show.id],
        )
        for show, venue in rows
    ]


def _future(starts_at: datetime) -> None:
    now = datetime.now(UTC)
    if not now < starts_at < now + MAX_AHEAD:
        raise validation_error(
            "Show must start in the future, within 5 years.",
            [{"loc": ["body", "starts_at"], "message": "past or too far ahead"}],
        )


def _sale_before_show(show: Show | ShowIn) -> None:
    if show.sale_starts_at is not None and show.sale_starts_at >= show.starts_at:
        raise validation_error(
            "Sales must start before the show.",
            [{"loc": ["body", "sale_starts_at"], "message": "not before starts_at"}],
        )


async def venues_out(session: AsyncSession, venue_ids: list[uuid.UUID] | None = None) -> list:
    venue_q = select(Venue).order_by(Venue.name, Venue.id)
    seat_q = (
        select(Seat.venue_id, Seat.section, func.count())
        .group_by(Seat.venue_id, Seat.section)
        # Sections in the order the venue declared them. PostgreSQL has no min(uuid), and
        # UUIDv7 text sorts the same as its bytes.
        .order_by(func.min(cast(Seat.id, Text)))
    )
    if venue_ids is not None:
        venue_q = venue_q.where(Venue.id.in_(venue_ids))
        seat_q = seat_q.where(Seat.venue_id.in_(venue_ids))
    sections: dict[uuid.UUID, list[SectionCount]] = {}
    for venue_id, section, count in await session.execute(seat_q):
        sections.setdefault(venue_id, []).append(SectionCount(section=section, seats=count))
    return [
        VenueOut(
            id=v.id,
            name=v.name,
            city=v.city,
            address=v.address,
            sections=sections.get(v.id, []),
            total_seats=sum(s.seats for s in sections.get(v.id, [])),
        )
        for v in await session.scalars(venue_q)
    ]


# ---------- public ----------


@router.get("/cities")
async def list_cities(session: AsyncSession = Depends(get_session)) -> list[str]:
    """Every city with a venue, for the frontend's city picker."""
    return list(await session.scalars(select(Venue.city).distinct().order_by(Venue.city)))


# Browsing a page this many seconds old is fine; choosing seats on one is not.
STALE_OK = 30
# Browsers and Cloudflare keep the full seat map this long: a page loads it once, then takes what
# changes from seats/status.
SEAT_MAP_MAX_AGE = 60


# Free seats by show, kept apart from the pages for CACHE_TTL_SECONDS. Anyone can ask for a page
# that is not cached (another `from`, another cursor), and counting is nearly all a page costs:
# about 5 ms for a show of 20,000 seats, for up to 50 shows.
_free_seats: dict[uuid.UUID, tuple[float, int]] = {}
_counting = asyncio.Lock()


async def _available_seats(
    session: AsyncSession, show_ids: list[uuid.UUID]
) -> dict[uuid.UUID, int]:
    def missing() -> list[uuid.UUID]:
        now = time.monotonic()
        return [s for s in show_ids if s not in _free_seats or _free_seats[s][0] <= now]

    if missing():
        # Back to the pool: requests that wait here must not hold every connection (see cached).
        await session.close()
        async with _counting:  # one count at a time in each process, whatever is asked for
            if shows := missing():
                available = (
                    select(func.count())
                    .select_from(ShowSeat)
                    .where(ShowSeat.show_id == Show.id, ShowSeat.status == "AVAILABLE")
                    .scalar_subquery()
                )
                rows = await session.execute(select(Show.id, available).where(Show.id.in_(shows)))
                counts = dict.fromkeys(shows, 0) | dict(rows.all())  # 0: deleted just now
                until = time.monotonic() + settings.cache_ttl_seconds
                _free_seats.update({s: (until, n) for s, n in counts.items()})
    return {s: _free_seats[s][1] for s in show_ids}


@router.get("/shows", response_model=Page[ShowListItem])
async def list_shows(
    city: str | None = Query(default=None, max_length=100),  # no venue's is longer
    q: str | None = Query(default=None, max_length=100),
    genre: Genre | None = None,
    from_: AwareDatetime | None = Query(default=None, alias="from"),
    to: AwareDatetime | None = None,
    limit: int = Query(default=20, ge=1, le=50),
    cursor: str | None = None,
    session: AsyncSession = Depends(get_session),
) -> Page[ShowListItem]:
    # To the minute, so a website that sends the time now shares the cached page.
    from_, to = (t and t.replace(second=0, microsecond=0) for t in (from_, to))
    city = city and city.lower()  # #28, ix_venues_city
    q = " ".join(q.lower().split()) if q else None
    return await cached(
        # !r: text the caller chose must not be able to spell the key of another page.
        f"shows:{city!r}:{q!r}:{genre}:{from_}:{to}:{limit}:{cursor!r}",
        lambda: _show_page(session, city, q, genre, from_, to, limit, cursor),
        session,
        STALE_OK,
    )


async def _show_page(
    session: AsyncSession,
    city: str | None,
    q: str | None,
    genre: str | None,
    from_: datetime | None,
    to: datetime | None,
    limit: int,
    cursor: str | None,
) -> Page[ShowListItem]:
    min_price = (
        select(func.min(TicketCategory.price))
        .where(TicketCategory.show_id == Show.id)
        .scalar_subquery()
    )
    stmt = (
        select(Show, Event, Venue, min_price)
        .join(Event, Event.id == Show.event_id)
        .join(Venue, Venue.id == Show.venue_id)
        .where(
            Event.status == "PUBLISHED",
            Show.starts_at >= (from_ or datetime.now(UTC)),
            Show.cancelled_at.is_(None),
        )
    )
    if to is not None:
        stmt = stmt.where(Show.starts_at <= to)
    if city is not None:
        stmt = stmt.where(func.lower(Venue.city) == city)
    if q:
        # ponytail: reads every upcoming show's title. A few hundred are fine; add a pg_trgm index
        # beyond that.
        title = func.unaccent(func.lower(Event.title))
        stmt = stmt.where(*(func.strpos(title, func.unaccent(word)) > 0 for word in q.split()))
    if genre is not None:
        stmt = stmt.where(Event.genre == genre)
    rows, next_cursor = await paginate(session, stmt, Show.starts_at, cursor, limit)
    available = await _available_seats(session, [show.id for show, *_ in rows])
    items = [
        ShowListItem(
            show_id=show.id,
            starts_at=show.starts_at,
            event=EventBrief(
                id=event.id, title=event.title, genre=event.genre, poster_url=event.poster_url
            ),
            venue=VenueBrief.model_validate(venue),
            min_price=price,
            available_seats=available[show.id],
        )
        for show, event, venue, price in rows
    ]
    return Page(items=items, next_cursor=next_cursor)


@router.get("/events/{event_id}", response_model=EventDetail)
async def get_event(
    event_id: uuid.UUID,
    token: str | None = Depends(oauth2_scheme),
    session: AsyncSession = Depends(get_session),
) -> EventDetail:
    # Only published events are cached, and those look the same to everyone.
    try:
        return await cached(
            f"event:{event_id}", lambda: _public_event(session, event_id), session, STALE_OK
        )
    except AppError:  # not published: only its organizer and admins see it, never from the cache
        # Asked only now: as a dependency, every customer's token would cost a query (see cached).
        user = await get_optional_user(token, session)
        if user is None:
            raise
        event = await session.get(Event, event_id)
        # Admins see unpublished events too, so they can check shows and prices before approving.
        if event is None or (user.role != "admin" and user.id != event.organizer_id):
            raise
        return await _event_detail(session, event)


async def _public_event(session: AsyncSession, event_id: uuid.UUID) -> EventDetail:
    event = await session.get(Event, event_id)
    if event is None or event.status != "PUBLISHED":
        raise not_found("Event")
    return await _event_detail(session, event)


async def _event_detail(session: AsyncSession, event: Event) -> EventDetail:
    return EventDetail(
        **EventOut.model_validate(event).model_dump(),
        shows=await _shows_out(session, Show.event_id == event.id),
    )


class SeatOut(BaseModel):
    seat_id: uuid.UUID
    number: int
    category_id: uuid.UUID
    status: str


class SeatRowOut(BaseModel):
    row_label: str
    seats: list[SeatOut]


class SeatSectionOut(BaseModel):
    section: str
    rows: list[SeatRowOut]


class SeatMapOut(BaseModel):
    show_id: uuid.UUID
    categories: list[CategoryOut]
    sections: list[SeatSectionOut]
    as_of: datetime


# Seats of an overdue hold go to whoever asks for them (expire_holds), so they show as free before
# the worker has released them. 'HELD' written into the SQL, for ix_holds_held_expiry: see
# show_revenue.
_overdue = select(Hold.id).where(
    Hold.status == literal("HELD", literal_execute=True), Hold.expires_at <= func.now()
)
_seat_state = case((ShowSeat.hold_id.in_(_overdue), "AVAILABLE"), else_=ShowSeat.status)


# Documented only: the handler still returns its cached dict, unvalidated, so it stays fast.
@router.get("/shows/{show_id}/seats", response_model=None, responses={200: {"model": SeatMapOut}})
async def seat_map(
    show_id: uuid.UUID,
    token: str | None = Depends(oauth2_scheme),
    session: AsyncSession = Depends(get_session),
) -> Response | dict:
    # Its seats may be SEAT_MAP_MAX_AGE old; holds always re-check them in PostgreSQL.
    try:
        return await cached(
            f"seats:{show_id}",
            lambda: _public_seat_map(session, show_id),
            session,
            max_age=SEAT_MAP_MAX_AGE,
        )
    except AppError:  # not published: only its organizer and admins see it, never from the cache
        # Asked only now: as a dependency, every customer's token would cost a query (see cached).
        user = await get_optional_user(token, session)
        if user is None:
            raise
        await _reported_show(session, show_id, user)
        return await _seat_map(session, show_id)


async def _public_seat_map(session: AsyncSession, show_id: uuid.UUID) -> dict:
    published = await session.scalar(
        select(Show.id)
        .join(Event, Event.id == Show.event_id)
        .where(Show.id == show_id, Event.status == "PUBLISHED")
    )
    if published is None:
        raise not_found("Show")
    return await _seat_map(session, show_id)


async def _seat_map(session: AsyncSession, show_id: uuid.UUID) -> dict:
    categories = await session.scalars(
        select(TicketCategory).where(TicketCategory.show_id == show_id).order_by(TicketCategory.id)
    )
    rows = await session.execute(
        select(
            Seat.id,
            Seat.section,
            Seat.row_label,
            Seat.number,
            ShowSeat.category_id,
            _seat_state,
        )
        .join(ShowSeat, ShowSeat.seat_id == Seat.id)
        .where(ShowSeat.show_id == show_id)
        .order_by(Seat.id)  # UUIDv7: the order the venue declared its seats in
    )
    sections: dict[str, dict[str, list]] = {}
    for seat_id, section, row_label, number, category_id, status in rows:
        sections.setdefault(section, {}).setdefault(row_label, []).append(
            {"seat_id": seat_id, "number": number, "category_id": category_id, "status": status}
        )
    return {
        "show_id": show_id,
        "categories": [CategoryOut.model_validate(c).model_dump() for c in categories],
        "sections": [
            {
                "section": s,
                "rows": [{"row_label": r, "seats": seats} for r, seats in by_row.items()],
            }
            for s, by_row in sections.items()
        ],
        "as_of": datetime.now(LOCAL_TZ).isoformat(),
    }


class SeatStatusOut(BaseModel):
    # One letter per seat, the first of its status in /seats (A, H, S, B or I), in /seats order.
    status: str
    as_of: datetime


@router.get(
    "/shows/{show_id}/seats/status",
    response_model=None,
    responses={200: {"model": SeatStatusOut}},
)
async def seat_status(show_id: uuid.UUID, session: AsyncSession = Depends(get_session)) -> Response:
    """Only what changes while customers pick seats: 20 KB for 20,000 seats, against 2.7 MB for
    the full map, which a page loads once."""
    return await cached(f"seat-status:{show_id}", lambda: _seat_status(session, show_id), session)


async def _seat_status(session: AsyncSession, show_id: uuid.UUID) -> dict:
    # Seat ids follow the order the venue declared its seats in, which /seats keeps.
    letters = func.left(_seat_state, 1)
    status = await session.scalar(
        select(func.string_agg(letters, aggregate_order_by(literal(""), ShowSeat.seat_id)))
        .join(Show, Show.id == ShowSeat.show_id)
        .join(Event, Event.id == Show.event_id)
        .where(ShowSeat.show_id == show_id, Event.status == "PUBLISHED")
    )
    if status is None:
        raise not_found("Show")
    return {"status": status, "as_of": datetime.now(LOCAL_TZ).isoformat()}


# ---------- organizer ----------


@router.get("/venues", response_model=list[VenueOut])
async def list_venues(
    _: User = Depends(require_role("organizer", "admin")),
    session: AsyncSession = Depends(get_session),
) -> list[VenueOut]:
    return await venues_out(session)


@router.post("/events", status_code=201, response_model=EventOut)
async def create_event(
    body: EventIn, user: User = Depends(organizer), session: AsyncSession = Depends(get_session)
) -> Event:
    event = Event(organizer_id=user.id, **body.model_dump())
    session.add(event)
    await session.commit()
    return event


@router.get("/me/events", response_model=Page[EventOut])
async def my_events(
    limit: int = Query(default=20, ge=1, le=50),
    cursor: str | None = None,
    user: User = Depends(organizer),
    session: AsyncSession = Depends(get_session),
) -> Page[EventOut]:
    stmt = select(Event).where(Event.organizer_id == user.id)
    rows, next_cursor = await paginate(
        session, stmt, Event.created_at, cursor, limit, newest_first=True
    )
    return Page(items=[EventOut.model_validate(e) for (e,) in rows], next_cursor=next_cursor)


@router.patch("/events/{event_id}", response_model=EventOut)
async def update_event(
    event_id: uuid.UUID,
    body: EventPatch,
    user: User = Depends(organizer),
    session: AsyncSession = Depends(get_session),
) -> Event:
    await _owned_event(session, event_id, user)
    changes = body.model_dump(exclude_none=True)
    # Editing a REJECTED event sends it back to DRAFT (US-04).
    event = await session.scalar(
        update(Event)
        .where(Event.id == event_id, Event.status.in_(EDITABLE))
        .values(**changes, status="DRAFT")
        .returning(Event)
    )
    if event is None:
        raise invalid_state("Only DRAFT or REJECTED events can be edited.")
    await session.commit()
    return event


def _image_ext(data: bytes) -> str | None:
    """Detect by content, not by file name."""
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


async def _sent_image(request: Request) -> tuple[bytes, str]:
    """The image sent as `file`, and its extension. For an endpoint that has checked who is asking:
    declared as a File() parameter, FastAPI would store the whole body before the token is even
    looked at, and /tmp is memory (compose.prod.yml). Document the body with IMAGE_BODY."""
    async with request.form() as form:
        file = form.get("file")
        if not isinstance(file, UploadFile):
            raise validation_error(
                "Send the image as `file`.", [{"loc": ["body", "file"], "message": "not a file"}]
            )
        data = await file.read(MAX_POSTER_BYTES + 1)
    if len(data) > MAX_POSTER_BYTES:
        raise AppError(422, "FILE_TOO_LARGE", "The image must be 5 MB or smaller.")
    ext = _image_ext(data)
    if ext is None:
        raise AppError(422, "UNSUPPORTED_FILE", "The image must be a JPEG, PNG or WebP.")
    return data, ext


_FILE = {"type": "string", "format": "binary"}
_FORM = {"type": "object", "required": ["file"], "properties": {"file": _FILE}}
IMAGE_BODY = {
    "requestBody": {"required": True, "content": {"multipart/form-data": {"schema": _FORM}}}
}


@router.post("/events/{event_id}/poster", openapi_extra=IMAGE_BODY)
async def upload_poster(
    event_id: uuid.UUID,
    request: Request,
    user: User = Depends(organizer),
    session: AsyncSession = Depends(get_session),
) -> dict:
    return {"poster_url": await _replace_picture(session, event_id, user, request, "poster")}


@router.post("/events/{event_id}/seat-map", openapi_extra=IMAGE_BODY)
async def upload_seat_map(
    event_id: uuid.UUID,
    request: Request,
    user: User = Depends(organizer),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """A picture of the stage and its sections. Customers pick seats from GET /shows/{id}/seats."""
    return {"seat_map_url": await _replace_picture(session, event_id, user, request, "seat_map")}


async def _replace_picture(
    session: AsyncSession,
    event_id: uuid.UUID,
    user: User,
    request: Request,
    kind: Literal["poster", "seat_map"],
) -> str:
    name = {"poster": "poster", "seat_map": "seat map"}[kind]
    column = f"{kind}_url"
    refused = f"The {name} can only be changed while the event is DRAFT or REJECTED."
    event = await _owned_event(session, event_id, user)
    # A new picture must go through review again, like any other edit (US-04).
    if event.status not in EDITABLE:
        raise invalid_state(refused)
    old_url = getattr(event, column)
    await session.commit()  # no connection is held while the file goes over the network
    data, ext = await _sent_image(request)
    key = f"{kind.replace('_', '-')}s/{event_id}-{uuid.uuid4().hex}.{ext}"
    url = await save_public(key, data, POSTER_TYPES[ext])
    # Checked again as it is written: the event may have been submitted while the file was
    # stored. Not a lock, so none is held while storing it.
    if not await session.scalar(
        update(Event)
        .where(Event.id == event_id, Event.status.in_(EDITABLE))
        .values({column: url, "status": "DRAFT"})
        .returning(Event.id)
    ):
        await session.rollback()
        await delete_public(url)
        raise invalid_state(refused)
    await session.commit()
    # ponytail: two uploads at once for one event leave one file behind; lock the row if it matters.
    await delete_public(old_url)
    return url


@router.post("/events/{event_id}/submit", response_model=EventOut)
async def submit_event(
    event_id: uuid.UUID,
    user: User = Depends(organizer),
    session: AsyncSession = Depends(get_session),
) -> Event:
    # Locked first, so the UPDATE below starts after a show being added or deleted is
    # committed. Its EXISTS then sees that show; checked from the snapshot of an UPDATE that
    # merely waited for the row, a deleted last show would still count.
    await _owned_event(session, event_id, user, lock=True)
    has_show = exists().where(Show.event_id == Event.id)
    event = await session.scalar(
        update(Event)
        .where(Event.id == event_id, Event.status == "DRAFT", has_show)
        .values(status="PENDING_REVIEW")
        .returning(Event)
    )
    if event is None:
        raise invalid_state("Only a DRAFT event with at least one show can be submitted.")
    await session.commit()
    return event


@router.post("/events/{event_id}/shows", status_code=201, response_model=ShowOut)
async def create_show(
    event_id: uuid.UUID,
    body: ShowIn,
    user: User = Depends(organizer),
    session: AsyncSession = Depends(get_session),
) -> ShowOut:
    event = await _owned_event(session, event_id, user, lock=True)
    if event.status not in EDITABLE:
        raise invalid_state("Shows can only be added while the event is DRAFT or REJECTED.")
    _future(body.starts_at)
    _sale_before_show(body)
    # Locked as its foreign key will be, so an admin deleting the venue now is waited for.
    lock = {"read": True, "key_share": True}
    if await session.get(Venue, body.venue_id, with_for_update=lock) is None:
        raise validation_error(
            "Venue not found.", [{"loc": ["body", "venue_id"], "message": "not found"}]
        )
    # Most likely this request once more, because its answer was lost.
    await _no_such_show(session, event.id, body.venue_id, body.starts_at)
    names = [c.name for c in body.categories]
    if len(set(names)) != len(names):
        raise validation_error("Category names must be unique.")
    assigned = [s for c in body.categories for s in c.sections]
    venue_sections = set(
        await session.scalars(select(Seat.section).where(Seat.venue_id == body.venue_id).distinct())
    )
    if len(set(assigned)) != len(assigned) or set(assigned) != venue_sections:
        raise validation_error(
            "Every section of the venue must be assigned to exactly one category.",
            [
                {
                    "loc": ["body", "categories"],
                    "message": f"venue sections: {sorted(venue_sections)}",
                }
            ],
        )

    show = Show(
        event_id=event.id,
        venue_id=body.venue_id,
        starts_at=body.starts_at,
        queue_enabled=body.queue_enabled,
        sale_starts_at=body.sale_starts_at,
    )
    session.add(show)
    await session.flush()
    for c in body.categories:
        category = TicketCategory(show_id=show.id, name=c.name, price=c.price)
        session.add(category)
        await session.flush()
        await session.execute(
            insert(ShowSeat).from_select(
                ["show_id", "seat_id", "category_id"],
                select(literal(show.id), Seat.id, literal(category.id)).where(
                    Seat.venue_id == body.venue_id, Seat.section.in_(c.sections)
                ),
            )
        )
    event.status = "DRAFT"  # adding a show to a REJECTED event is an edit (US-04)
    await session.commit()
    [out] = await _shows_out(session, Show.id == show.id)
    return out


@router.patch("/shows/{show_id}", response_model=ShowOut)
async def update_show(
    show_id: uuid.UUID,
    body: ShowPatch,
    user: User = Depends(organizer),
    session: AsyncSession = Depends(get_session),
) -> ShowOut:
    show = await _owned_show(session, show_id, user, lock=True)
    event = await session.get(Event, show.event_id)
    # Waits for a payment or a cancellation being recorded, and then sees it.
    await session.refresh(show, with_for_update=True)
    if show.cancelled_at is not None:
        raise show_cancelled()
    if body.starts_at not in (None, show.starts_at):
        if await _has_ticket_holders(session, show_id):  # #49: they must hear, see 3.12
            raise invalid_state(
                "People have tickets for this show or are paying for them: ask an admin to move it."
            )
        _future(body.starts_at)
        await _no_such_show(session, show.event_id, show.venue_id, body.starts_at)
        show.starts_at = body.starts_at
    if body.queue_enabled is not None:
        show.queue_enabled = body.queue_enabled
    if "sale_starts_at" in body.model_fields_set and body.sale_starts_at != show.sale_starts_at:
        # Once on sale, the waiting room has opened: moving the time on would keep letting
        # customers in, to holds refused until then.
        opened = show.sale_starts_at is None or show.sale_starts_at <= datetime.now(UTC)
        if opened and event.status == "PUBLISHED":
            raise invalid_state("This show is already on sale: its sale start can no longer move.")
        show.sale_starts_at = body.sale_starts_at
    _sale_before_show(show)
    if event.status == "REJECTED":
        event.status = "DRAFT"  # changing a show of a REJECTED event is an edit (US-04)
    await session.commit()
    await session.refresh(show)
    [out] = await _shows_out(session, Show.id == show.id)
    return out


@router.delete("/shows/{show_id}", status_code=204)
async def delete_show(
    show_id: uuid.UUID,
    user: User = Depends(organizer),
    session: AsyncSession = Depends(get_session),
) -> Response:
    # Locks the event, not just the show: the status read below is the one submit waits on.
    show = await _owned_show(session, show_id, user, lock=True)
    if await _has_ticket_holders(session, show_id):
        raise AppError(409, "SHOW_HAS_SALES", "People have tickets for this show.")
    # Same rule as adding a show. Holds need a PUBLISHED event and PUBLISHED is final,
    # so a show that passes this check has no booking history.
    event = await session.get(Event, show.event_id)
    if event.status not in EDITABLE:
        raise invalid_state("Shows can only be deleted while the event is DRAFT or REJECTED.")
    await session.execute(delete(ShowSeat).where(ShowSeat.show_id == show_id))
    await session.execute(delete(TicketCategory).where(TicketCategory.show_id == show_id))
    await session.execute(delete(Show).where(Show.id == show_id))
    event.status = "DRAFT"  # deleting a show of a REJECTED event is an edit (US-04)
    await session.commit()
    return Response(status_code=204)


@router.patch("/ticket-categories/{category_id}", response_model=CategoryOut)
async def update_category(
    category_id: uuid.UUID,
    body: CategoryPatch,
    user: User = Depends(organizer),
    session: AsyncSession = Depends(get_session),
) -> TicketCategory:
    category = await session.get(TicketCategory, category_id)
    if category is None:
        raise not_found("Ticket category")
    # Locked, so a price never changes between the admin's last look and the approval.
    show = await _owned_show(session, category.show_id, user, lock=True)
    event = await session.get(Event, show.event_id)
    if body.price not in (None, category.price) and event.status not in EDITABLE:  # #50
        raise invalid_state("Only an admin can change a price once the event is submitted.")
    if event.status == "REJECTED":
        event.status = "DRAFT"  # an edit, as in update_show
    return await save_category(session, category, body)


async def save_category(
    session: AsyncSession, category: TicketCategory, body: CategoryPatch
) -> TicketCategory:
    """Commits."""
    # Tickets already sold keep their own price column, so this never rewrites history.
    for field, value in body.model_dump(exclude_none=True).items():
        setattr(category, field, value)
    try:
        await session.commit()
    except IntegrityError as exc:
        raise validation_error("A category with this name already exists for the show.") from exc
    await session.refresh(category)
    return category


@router.post("/events/{event_id}/staff", status_code=201)
async def add_staff(
    event_id: uuid.UUID,
    body: StaffIn,
    user: User = Depends(organizer),
    session: AsyncSession = Depends(get_session),
) -> StaffOut:
    """Lets someone scan tickets at this event's gates with their own account (#154)."""
    await _owned_event(session, event_id, user)
    # Verified: otherwise whoever registered that address first would get the gate.
    staff = await session.scalar(
        select(User).where(
            func.lower(User.email) == body.email.strip().lower(),
            User.email_verified_at.is_not(None),
        )
    )
    if staff is None:
        raise validation_error(
            "No account with a verified email has this address.",
            [{"loc": ["body", "email"], "message": "no verified account"}],
        )
    await session.execute(
        pg_insert(EventStaff).values(event_id=event_id, user_id=staff.id).on_conflict_do_nothing()
    )
    await session.commit()
    return StaffOut(user_id=staff.id, email=staff.email)


@router.get("/events/{event_id}/staff")
async def list_staff(
    event_id: uuid.UUID,
    user: User = Depends(organizer),
    session: AsyncSession = Depends(get_session),
) -> list[StaffOut]:
    await _owned_event(session, event_id, user)
    rows = await session.execute(
        select(User.id.label("user_id"), User.email)
        .join(EventStaff, EventStaff.user_id == User.id)
        .where(EventStaff.event_id == event_id)
        .order_by(EventStaff.created_at, User.id)
    )
    return [StaffOut(**row) for row in rows.mappings()]


@router.delete("/events/{event_id}/staff/{user_id}", status_code=204)
async def remove_staff(
    event_id: uuid.UUID,
    user_id: uuid.UUID,
    user: User = Depends(organizer),
    session: AsyncSession = Depends(get_session),
) -> Response:
    await _owned_event(session, event_id, user)
    removed = await session.scalar(
        delete(EventStaff)
        .where(EventStaff.event_id == event_id, EventStaff.user_id == user_id)
        .returning(EventStaff.user_id)
    )
    if removed is None:
        raise not_found("Staff member")
    await session.commit()
    return Response(status_code=204)


async def _move_seats(
    session: AsyncSession, show_id: uuid.UUID, seat_ids: list[uuid.UUID], old: str, new: str
) -> Response:
    """All of `seat_ids` from `old` to `new`, or none of them."""
    wanted = set(seat_ids)
    # Locked in seat_id order, as holds lock them, so the two cannot deadlock.
    free = (
        select(ShowSeat.seat_id)
        .where(ShowSeat.show_id == show_id, ShowSeat.seat_id.in_(wanted), ShowSeat.status == old)
        .order_by(ShowSeat.seat_id)
        .with_for_update()
    )
    moved = set(
        await session.scalars(
            update(ShowSeat)
            .where(ShowSeat.show_id == show_id, ShowSeat.seat_id.in_(free))
            .values(status=new)
            .returning(ShowSeat.seat_id)
            .execution_options(synchronize_session=False)
        )
    )
    if moved != wanted:
        in_show = await session.scalars(
            select(ShowSeat.seat_id).where(
                ShowSeat.show_id == show_id, ShowSeat.seat_id.in_(wanted)
            )
        )
        if set(in_show) != wanted:
            raise validation_error(
                "Some seats do not belong to this show.",
                [{"loc": ["body", "seat_ids"], "message": "not in this show"}],
            )
        raise AppError(  # raising rolls back the seats already moved
            409,
            "SEAT_UNAVAILABLE",
            f"Some seats are not {old}.",
            {"seat_ids": [str(s) for s in seat_ids if s not in moved]},
        )
    await session.commit()
    return Response(status_code=204)


@router.post("/shows/{show_id}/seats/block", status_code=204)
async def block_seats(
    show_id: uuid.UUID,
    body: SeatIdsIn,
    user: User = Depends(organizer),
    session: AsyncSession = Depends(get_session),
) -> Response:
    """Takes seats off sale: behind a pillar, for a camera, for a sponsor (3.15). Only seats
    nobody holds: a customer's hold is never broken."""
    await _owned_show(session, show_id, user)
    # Seats of an overdue hold show as free. The worker may not have released them yet, or be down.
    await expire_holds(session, user.id, show_id, body.seat_ids)
    return await _move_seats(session, show_id, body.seat_ids, "AVAILABLE", "BLOCKED")


@router.post("/shows/{show_id}/seats/unblock", status_code=204)
async def unblock_seats(
    show_id: uuid.UUID,
    body: SeatIdsIn,
    user: User = Depends(organizer),
    session: AsyncSession = Depends(get_session),
) -> Response:
    await _owned_show(session, show_id, user)
    # An INVITED seat is not BLOCKED, so its invitation can never be sold a second time.
    return await _move_seats(session, show_id, body.seat_ids, "BLOCKED", "AVAILABLE")


@router.post("/shows/{show_id}/invitations", status_code=201)
async def invite(
    show_id: uuid.UUID,
    body: InvitationIn,
    user: User = Depends(organizer),
    session: AsyncSession = Depends(get_session),
) -> InvitationOut:
    """A free ticket for a blocked seat, emailed to the guest, who needs no account. Only for a
    show that will take place: the email cannot be taken back."""
    show = await _owned_show(session, show_id, user)
    event = await session.get(Event, show.event_id)
    if event.status != "PUBLISHED":
        raise invalid_state("Guests can be invited once the event is published.")
    await rate_limit(f"invitations:{user.id}", INVITATIONS_PER_HOUR, 3600)
    # Waits for a cancellation or a new time being recorded, and then sees it.
    await session.refresh(show, with_for_update={"read": True})
    if show.cancelled_at is not None:
        raise show_cancelled()
    if show.starts_at <= datetime.now(UTC):
        raise invalid_state("This show has already started.")
    category_id = await session.scalar(
        update(ShowSeat)
        .where(
            ShowSeat.show_id == show_id,
            ShowSeat.seat_id == body.seat_id,
            ShowSeat.status == "BLOCKED",
        )
        .values(status="INVITED")
        .returning(ShowSeat.category_id)
        .execution_options(synchronize_session=False)
    )
    if category_id is None:
        raise AppError(
            409, "SEAT_NOT_BLOCKED", "Only a seat blocked in this show can be an invitation."
        )
    ticket = Ticket(
        show_id=show_id,
        seat_id=body.seat_id,
        category_id=category_id,
        price=0,
        code=secrets.token_urlsafe(16),  # 128 random bits, like a sold ticket
        guest_email=body.email,
        guest_name=body.full_name,
    )
    session.add(ticket)
    await session.flush()
    payload = {"ticket_id": str(ticket.id)}
    session.add(Outbox(event_type="InvitationIssued", aggregate_id=ticket.id, payload=payload))
    out = _invitation_out(*(await session.execute(_tickets().where(Ticket.id == ticket.id))).one())
    await session.commit()
    return out


@router.get("/shows/{show_id}/invitations", response_model=Page[InvitationOut])
async def list_invitations(
    show_id: uuid.UUID,
    limit: int = Query(default=20, ge=1, le=50),
    cursor: str | None = None,
    user: User = Depends(require_role("organizer", "admin")),
    session: AsyncSession = Depends(get_session),
) -> Page[InvitationOut]:
    await _reported_show(session, show_id, user)
    stmt = _tickets().where(Ticket.show_id == show_id, Ticket.order_id.is_(None))
    rows, next_cursor = await paginate(
        session, stmt, Ticket.created_at, cursor, limit, newest_first=True
    )
    return Page(items=[_invitation_out(*row) for row in rows], next_cursor=next_cursor)


async def _owned_invitation(
    session: AsyncSession, show_id: uuid.UUID, invitation_id: uuid.UUID, user: User
) -> Ticket:
    show = await _owned_show(session, show_id, user)
    if show.cancelled_at is not None:
        raise show_cancelled()  # the guests have been told
    ticket = await session.get(Ticket, invitation_id)
    # A ticket with an order was paid for: never an organizer's to take back.
    if ticket is None or ticket.show_id != show_id or ticket.order_id is not None:
        raise not_found("Invitation")
    return ticket


@router.post("/shows/{show_id}/invitations/{invitation_id}/resend", status_code=202)
async def resend_invitation(
    show_id: uuid.UUID,
    invitation_id: uuid.UUID,
    user: User = Depends(organizer),
    session: AsyncSession = Depends(get_session),
) -> Response:
    await _owned_invitation(session, show_id, invitation_id, user)
    await rate_limit(f"invitation-resend:{invitation_id}", RESENDS_PER_ORDER, RESEND_WINDOW)
    await rate_limit(f"invitations:{user.id}", INVITATIONS_PER_HOUR, 3600)
    payload = {"ticket_id": str(invitation_id)}
    session.add(Outbox(event_type="InvitationIssued", aggregate_id=invitation_id, payload=payload))
    await session.commit()
    return Response(status_code=202)


@router.delete("/shows/{show_id}/invitations/{invitation_id}", status_code=204)
async def withdraw_invitation(
    show_id: uuid.UUID,
    invitation_id: uuid.UUID,
    user: User = Depends(organizer),
    session: AsyncSession = Depends(get_session),
) -> Response:
    """Deletes the ticket, so its code opens no gate, and tells the guest. The seat goes back to
    BLOCKED, not on sale: for someone else, or for the organizer to unblock."""
    ticket = await _owned_invitation(session, show_id, invitation_id, user)
    # In the event, because the ticket is gone when the email is sent.
    payload = {"show_id": str(show_id), "email": ticket.guest_email, "name": ticket.guest_name}
    # One statement decides, so a gate scanning the code at this moment is before or after it.
    seat_id = await session.scalar(
        delete(Ticket)
        .where(Ticket.id == invitation_id, Ticket.checked_in_at.is_(None))
        .returning(Ticket.seat_id)
        .execution_options(synchronize_session=False)
    )
    if seat_id is None:
        raise invalid_state("This guest has already come in.")
    await session.execute(
        update(ShowSeat)
        .where(ShowSeat.show_id == show_id, ShowSeat.seat_id == seat_id)
        .values(status="BLOCKED")
        .execution_options(synchronize_session=False)
    )
    session.add(
        Outbox(event_type="InvitationCancelled", aggregate_id=invitation_id, payload=payload)
    )
    await session.commit()
    return Response(status_code=204)


async def _reported_show(session: AsyncSession, show_id: uuid.UUID, user: User) -> None:
    """404 unless the show exists and the caller is an admin or the event's organizer."""
    owner = await session.scalar(
        select(Event.organizer_id).join(Show, Show.event_id == Event.id).where(Show.id == show_id)
    )
    if owner is None or (user.role != "admin" and owner != user.id):
        raise not_found("Show")


@router.get("/shows/{show_id}/revenue", response_model=RevenueOut)
async def show_revenue(
    show_id: uuid.UUID,
    user: User = Depends(require_role("organizer", "admin")),
    session: AsyncSession = Depends(get_session),
) -> RevenueOut:
    await _reported_show(session, show_id, user)
    # 'PAID' written into the SQL: as a parameter, a plan PostgreSQL reuses for every show could
    # not use ix_orders_paid_by_show, and would read every order.
    paid = literal("PAID", literal_execute=True)
    paid_order_ids = select(Order.id).where(Order.show_id == show_id, Order.status == paid)
    rows = await session.execute(
        select(
            TicketCategory.id,
            TicketCategory.name,
            func.count(Ticket.id).filter(Ticket.order_id.is_not(None)),
            func.coalesce(func.sum(Ticket.price), 0),  # invitations are free
            func.count(Ticket.id).filter(Ticket.order_id.is_(None)),
        )
        .outerjoin(
            Ticket,
            and_(
                Ticket.category_id == TicketCategory.id,
                Ticket.show_id == show_id,  # for the index, as in check_in_summary
                Ticket.order_id.in_(paid_order_ids) | Ticket.order_id.is_(None),
            ),
        )
        .where(TicketCategory.show_id == show_id)
        .group_by(TicketCategory.id, TicketCategory.name)
        .order_by(TicketCategory.id)
    )
    categories = [
        CategoryRevenue(
            category_id=cid, name=name, tickets_sold=sold, revenue=revenue, invitations=invited
        )
        for cid, name, sold, revenue, invited in rows
    ]
    return RevenueOut(
        show_id=show_id,
        categories=categories,
        total_tickets_sold=sum(c.tickets_sold for c in categories),
        total_revenue=sum(c.revenue for c in categories),
        total_invitations=sum(c.invitations for c in categories),
    )


# How one show sells, from what the sale itself recorded: no tracking of customers' clicks.
_FUNNEL = text("""
WITH h AS (
  SELECT h.user_id, h.created_at, o.id AS order_id, o.status AS order_status,
         o.created_at AS ordered_at, o.paid_at
  FROM holds h LEFT JOIN orders o ON o.hold_id = h.id WHERE h.show_id = :show
)
SELECT count(DISTINCT user_id) AS customers,
       count(*) AS holds,
       count(order_id) AS checkouts,
       count(*) FILTER (WHERE order_status = 'PAID') AS paid,
       round(100.0 * count(order_id) / nullif(count(*), 0), 1) AS hold_to_checkout_pct,
       round(100.0 * count(*) FILTER (WHERE order_status = 'PAID')
             / nullif(count(order_id), 0), 1) AS checkout_to_paid_pct,
       extract(epoch FROM percentile_cont(0.5) WITHIN GROUP (ORDER BY ordered_at - created_at))
         AS median_choosing_seconds,
       extract(epoch FROM percentile_cont(0.5) WITHIN GROUP (ORDER BY paid_at - ordered_at))
         AS median_paying_seconds,
       count(*) FILTER (WHERE order_status IN ('NEEDS_REVIEW', 'NEEDS_REFUND')) AS waiting_for_admin
FROM h
""")


@router.get("/shows/{show_id}/funnel", response_model=FunnelOut)
async def show_funnel(
    show_id: uuid.UUID,
    user: User = Depends(require_role("organizer", "admin")),
    session: AsyncSession = Depends(get_session),
) -> FunnelOut:
    await _reported_show(session, show_id, user)
    row = (await session.execute(_FUNNEL, {"show": show_id})).mappings().one()
    return FunnelOut(show_id=show_id, queue_joined=await queue_joined(show_id), **row)
