"""Waiting room: US-30 join the queue, US-31 get admitted.

Ticket-number model from docs/reference-design-cticket.md: each customer gets a number once,
and `serving` moves forward at QUEUE_ADMIT_PER_SECOND. Position = number - serving, so a poll
reads a few keys instead of ranking a list. Everything lives in Redis: losing it costs queue
positions, never seats, because holds are decided by PostgreSQL.
"""

import asyncio
import logging
import secrets
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

import jwt
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from redis.exceptions import RedisError
from sqlalchemy import ARRAY, Row, Select, Uuid, any_, exists, literal, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import check_verified_customer, token_claims, token_user_id
from app.config import settings
from app.db import SessionLocal, redis_client
from app.errors import AppError, invalid_state, not_found, show_cancelled
from app.models import Event, Show, ShowSeat, User
from app.schemas import LocalDatetime

ADMISSION_MINUTES = 10
MAX_POLL_MS = 60_000
# When a sale opens, those who joined early poll one after another, this many a second. Four API
# processes answered 2,500 on staging, and others join and poll meanwhile.
# ponytail: a constant, make it a setting when the number of API processes changes.
EARLY_POLLS_PER_SECOND = 1500
# Its own key, so a queue or admission token can never pass as an access token.
_KEY = settings.jwt_secret + ":waiting-room"

router = APIRouter(tags=["queue"])
log = logging.getLogger("eventhub")

# KEYS: num (hash user -> number), early (hash user -> how many joined before them, for those who
# joined before on-sale), seq (last number given out; exists once the sale is open), serving
# (float), last (time serving was moved), admitted (hash user -> admission time).
# ARGV: rate, due ('1' once on-sale time has passed), seed, user, admission seconds, expire at.
_PRELUDE = """
local num, early, seq = KEYS[1], KEYS[2], KEYS[3]
local serving, last, admitted = KEYS[4], KEYS[5], KEYS[6]
local rate, due, user, window = tonumber(ARGV[1]), ARGV[2] == '1', ARGV[4], tonumber(ARGV[5])
local t = redis.call('TIME')
local now = tonumber(t[1]) + tonumber(t[2]) / 1000000

-- Queue keys are useless once the show is over.
local function done(result)
  for _, k in ipairs(KEYS) do redis.call('EXPIREAT', k, ARGV[6]) end
  return result
end

-- At on-sale time, everyone who joined early gets numbers 1..n in random order, once.
local function open()
  if redis.call('EXISTS', seq) == 1 then return end
  local users = redis.call('HKEYS', early)
  math.randomseed(tonumber(ARGV[3]))
  for i = #users, 2, -1 do
    local j = math.random(i)
    users[i], users[j] = users[j], users[i]
  end
  for i, u in ipairs(users) do redis.call('HSET', num, u, i) end
  redis.call('SET', seq, #users)
  redis.call('SET', last, tostring(now))
  redis.call('DEL', early)
end

-- Moves serving forward at `rate` per second, never past the last number given out, so a
-- burst of joiners after a quiet spell is still let in at the fixed rate. Counts at most 15
-- seconds since the last move: after an outage nobody could poll through, that many are let in
-- at once, not everyone due meanwhile. Customers near the front poll more often than that; only
-- a queue that nearly everyone has left, with nobody near the front, moves slower than `rate`.
local function advance()
  local s = tonumber(redis.call('GET', serving) or '0')
  local l = tonumber(redis.call('GET', last) or tostring(now))
  s = math.min(s + math.min(now - l, 15) * rate, tonumber(redis.call('GET', seq) or '0'))
  redis.call('SET', serving, tostring(s))
  redis.call('SET', last, tostring(now))
  return s
end

if due then open() end
"""

# Returns the customer's number, or nil while they wait for on-sale time.
_JOIN = redis_client.register_script(
    _PRELUDE
    + """
local n = redis.call('HGET', num, user)
if n then
  local at = redis.call('HGET', admitted, user)
  if not at or now - tonumber(at) < window then return done(tonumber(n)) end
  -- Their admission ran out: joining again puts them at the back.
  redis.call('HDEL', admitted, user)
end
if redis.call('EXISTS', seq) == 0 then
  redis.call('HSETNX', early, user, redis.call('HLEN', early))
  return done(nil)
end
advance()
n = redis.call('INCR', seq)
redis.call('HSET', num, user, n)
return done(n)
"""
)

# Returns {} if not in the queue, {how many joined before them} while waiting for on-sale time,
# {number, serving} while waiting, or {number, serving, admitted_at} once admitted.
_STATUS = redis_client.register_script(
    _PRELUDE
    + """
local n = redis.call('HGET', num, user)
if not n then
  local before = redis.call('HGET', early, user)
  return before and {tonumber(before)} or {}
end
n = tonumber(n)
local s = math.floor(advance())
if n > s then return done({n, s}) end
local at = redis.call('HGET', admitted, user)
if not at then
  at = tostring(now)
  redis.call('HSET', admitted, user, at)
end
return done({n, s, at})
"""
)


class JoinOut(BaseModel):
    queue_token: str
    # null until on-sale time for customers who joined early: they are numbered in random order.
    number: int | None


class StatusOut(BaseModel):
    status: str  # WAITING, ADMITTED, EXPIRED or SOLD_OUT
    position: int | None = None
    # Every seat left is held by someone who has not paid: some may come back.
    only_held_left: Literal[True] | None = None
    poll_after_ms: int | None = None
    admission_token: str | None = None
    admission_expires_at: LocalDatetime | None = None


def _keys(show_id: uuid.UUID) -> list[str]:
    names = ("num", "early", "seq", "serving", "last", "admitted")
    return [f"queue:{show_id}:{name}" for name in names]


async def queue_joined(show_id: uuid.UUID) -> int | None:
    """Customers who joined the show's waiting room, until its keys expire a day after the show.
    None while Redis is down: the funnel has every other number without it."""
    num, early = _keys(show_id)[:2]  # numbered, and waiting for on-sale time to be numbered
    try:
        return await redis_client.hlen(num) + await redis_client.hlen(early)
    except RedisError:
        return None


def _args(show: Show, user_id: uuid.UUID) -> list:
    due = show.sale_starts_at is None or show.sale_starts_at <= datetime.now(UTC)
    return [
        settings.queue_admit_per_second,
        "1" if due else "0",
        secrets.randbits(31),
        str(user_id),
        ADMISSION_MINUTES * 60,
        # A day after the show starts, kept for support questions.
        int((show.starts_at + timedelta(days=1)).timestamp()),
    ]


def _sign(claims: dict) -> str:
    return jwt.encode(claims, _KEY, algorithm="HS256")


def _verify(token: str, typ: str) -> dict | None:
    try:
        claims = jwt.decode(token, _KEY, algorithms=["HS256"])
    except jwt.PyJWTError:
        return None
    return claims if claims.get("typ") == typ else None


def check_admission(token: str | None, user_id: uuid.UUID, show_id: uuid.UUID) -> None:
    """Raises 403 NOT_ADMITTED unless the token admits this customer to this show."""
    claims = _verify(token, "admission") if token else None
    if claims is None or claims.get("sub") != str(user_id) or claims.get("show") != str(show_id):
        raise AppError(
            403, "NOT_ADMITTED", "This show uses a waiting room. Join the queue and wait your turn."
        )


async def _by_id(session: AsyncSession, query: Select, column, ids: set[uuid.UUID]) -> dict:
    # One array parameter, so the statement is the same for any number of ids.
    rows = await session.scalars(query.where(column == any_(literal(list(ids), ARRAY(Uuid)))))
    return {row.id: row for row in rows}


_PUBLISHED = select(Show).join(Event).where(Event.status == "PUBLISHED")


async def _find_published(session: AsyncSession, show_id: uuid.UUID) -> Row | None:
    """The show, whether any of its seats is free, and whether any is held."""
    free, held = (
        exists().where(ShowSeat.show_id == Show.id, ShowSeat.status == status)
        for status in ("AVAILABLE", "HELD")
    )
    result = await session.execute(_PUBLISHED.add_columns(free, held).where(Show.id == show_id))
    return result.one_or_none()


# A join must know the customer and the show as they are now. In a rush each join used to take
# its own connection and keep it while Python was busy with the others: PostgreSQL sat idle, yet
# the pool ran out, for holds and payment webhooks too. So one reader answers everyone who
# waits: it takes all of them, reads once, and starts again with those who came meanwhile.
_JOINS_PER_READ = 500  # a short pause for the event loop, and for the memory
_waiting: list[tuple[uuid.UUID, uuid.UUID, asyncio.Future]] = []
_reader: asyncio.Task | None = None


async def _read_waiting() -> None:
    while _waiting:
        batch = _waiting[:_JOINS_PER_READ]
        del _waiting[:_JOINS_PER_READ]
        try:
            async with SessionLocal() as session:
                users = await _by_id(session, select(User), User.id, {u for u, _, _ in batch})
                shows = await _by_id(session, _PUBLISHED, Show.id, {s for _, s, _ in batch})
        except Exception as exc:  # each of them raises it, and app/errors.py answers
            # Those behind as well: a busy pool takes 3 seconds to say so, for every batch.
            batch += _waiting
            _waiting.clear()
            for *_, answer in batch:
                if not answer.done():  # done: that customer has hung up
                    answer.set_exception(exc)
            continue
        for user_id, show_id, answer in batch:
            if not answer.done():
                answer.set_result((users.get(user_id), shows.get(show_id)))


async def _user_and_show(user_id: uuid.UUID, show_id: uuid.UUID) -> tuple[User | None, Show | None]:
    global _reader
    answer = asyncio.get_running_loop().create_future()
    _waiting.append((user_id, show_id, answer))
    if _reader is None or _reader.done():
        _reader = asyncio.create_task(_read_waiting())
    return await answer


# Polls are the one load that grows with the number of people waiting, so they read neither
# the user nor the show from PostgreSQL. Each process keeps the show CACHE_TTL_SECONDS, and
# one request refreshes it while the others answer from the old copy, or wait if there is
# none. A show cancelled or unpublished meanwhile keeps answering polls that long;
# POST /holds reads PostgreSQL and refuses it. If PostgreSQL is too busy to answer, polls
# keep the old copy: the queue lives in Redis, and only holds need the database.
_polled: dict[uuid.UUID, tuple[float, Row | None]] = {}
_polled_lock = asyncio.Lock()


async def _polled_show(show_id: uuid.UUID) -> tuple[Show, bool, bool]:
    """The show, and whether it has free seats and held ones."""
    # Not while another request reads it: the old copy will do.
    if (hit := _polled.get(show_id)) is None or (
        hit[0] <= time.monotonic() and not _polled_lock.locked()
    ):
        async with _polled_lock:
            if (hit := _polled.get(show_id)) is None or hit[0] <= time.monotonic():
                try:
                    async with SessionLocal() as session:
                        show = await _find_published(session, show_id)
                except (SQLAlchemyError, OSError):
                    if hit is None:
                        raise
                    log.warning("Show %s could not be read; polls go on with the old copy", show_id)
                    show = hit[1]
                hit = _polled[show_id] = (time.monotonic() + settings.cache_ttl_seconds, show)
    show, free, held = hit[1] or (None, False, False)
    return _open(show), free, held


def _open(show: Show | None) -> Show:
    if show is None:
        raise not_found("Show")
    if show.cancelled_at is not None:
        raise show_cancelled()
    return show


def _clamp_ms(ms: float) -> int:
    return int(min(MAX_POLL_MS, max(1_000, ms)))


@router.post("/shows/{show_id}/queue")
async def join_queue(
    show_id: uuid.UUID, claims: tuple[uuid.UUID, float] = Depends(token_claims)
) -> JoinOut:
    user_id, issued = claims
    user, show = await _user_and_show(user_id, show_id)
    user = await check_verified_customer(user, issued)  # before the wait, not after it
    show = _open(show)
    if not show.queue_enabled:
        raise AppError(409, "QUEUE_DISABLED", "This show does not use a waiting room.")
    if show.starts_at <= datetime.now(UTC):
        raise invalid_state("This show has already started.")
    number = await _JOIN(keys=_keys(show.id), args=_args(show, user.id))
    token = _sign({"typ": "queue", "sub": str(user.id), "show": str(show.id)})
    return JoinOut(queue_token=token, number=number)


@router.get("/queue/{queue_token}", response_model_exclude_none=True)
async def queue_status(queue_token: str, user_id: uuid.UUID = Depends(token_user_id)) -> StatusOut:
    # Only a verified customer could join, and the queue token names them.
    claims = _verify(queue_token, "queue")
    if claims is None or claims.get("sub") != str(user_id):
        raise not_found("Queue entry")
    show, free, held = await _polled_show(uuid.UUID(claims["show"]))
    on_sale = show.sale_starts_at is None or show.sale_starts_at <= datetime.now(UTC)
    if on_sale and not free and not held:
        # The queue is left as it is: if seats come back, everyone still has their place.
        return StatusOut(status="SOLD_OUT")
    result = await _STATUS(keys=_keys(show.id), args=_args(show, user_id))
    if not result:  # Redis lost the queue, or it expired with the show: join again.
        raise not_found("Queue entry")
    if len(result) == 1:  # joined early, numbers are drawn at on-sale time
        wait_ms = (show.sale_starts_at - datetime.now(UTC)).total_seconds() * 1000
        if wait_ms > MAX_POLL_MS:
            return StatusOut(status="WAITING", poll_after_ms=MAX_POLL_MS)
        # In turn: else everyone who joined early polls at the very same second. Numbers are drawn
        # for all of them at once, so polling later costs no place.
        turn_ms = int(result[0]) * 1000 / EARLY_POLLS_PER_SECOND
        return StatusOut(status="WAITING", poll_after_ms=int(max(1_000, wait_ms) + turn_ms))
    if not show.queue_enabled:
        # Turned off while they waited: newcomers go straight to the seats, and so does everyone.
        admitted = datetime.now(UTC)
    elif len(result) == 2:
        position = int(result[0]) - int(result[1])
        # About half the expected wait: often enough to notice the turn, no more.
        wait_ms = position * 500 / settings.queue_admit_per_second
        return StatusOut(
            status="WAITING",
            position=position,
            only_held_left=None if free else True,
            poll_after_ms=_clamp_ms(wait_ms),
        )
    else:
        admitted = datetime.fromtimestamp(float(result[2]), UTC)
    expires = admitted + timedelta(minutes=ADMISSION_MINUTES)
    if expires <= datetime.now(UTC):
        return StatusOut(status="EXPIRED")
    token = _sign({"typ": "admission", "sub": str(user_id), "show": str(show.id), "exp": expires})
    return StatusOut(status="ADMITTED", admission_token=token, admission_expires_at=expires)
