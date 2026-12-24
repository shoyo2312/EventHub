import asyncio
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import asyncpg
import redis.asyncio as redis
from fastapi import Response
from pydantic_core import to_json
from redis.exceptions import RedisError
from sqlalchemy import MetaData
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.config import settings
from app.errors import AppError


async def _connect(*args: Any, **kwargs: Any) -> asyncpg.Connection:
    """asyncpg.connect, with one of its own errors for a network failure too. SQLAlchemy would pass
    that on as a plain OSError, which app/errors.py cannot tell from a bug."""
    try:
        return await asyncpg.connect(*args, **kwargs)
    except OSError as exc:  # refused, cut off, no such host, or too slow
        raise asyncpg.ClientCannotConnectError(f"cannot connect: {exc!r}") from exc


engine = create_async_engine(
    settings.database_url,
    pool_pre_ping=True,
    pool_size=settings.db_pool_size,
    max_overflow=0,
    pool_timeout=3,  # fail fast with a 503 rather than pile up requests for 30 seconds
    # Error messages, so logs, Sentry and outbox.last_error, never show the values of a
    # query: emails, password hashes, tokens.
    hide_parameters=True,
    # Seconds to connect, and for one query. PostgreSQL ends a slow query itself after 10
    # (ops/postgres/app-role.sql): the second one is for when PostgreSQL hangs, or the network.
    connect_args={"async_creator_fn": _connect, "timeout": 5, "command_timeout": 15},
)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)
# Calls beyond max_connections wait for a free one. The default pool raises instead, and the
# helpers below would take that for an outage and let the call past the rate limit.
# A Redis that hangs costs a call a second, not redis-py's default 5, and frees its connection
# for the next caller. Requests on the busy paths call Redis before they take a PostgreSQL
# connection, or after giving it back: payment webhooks need one too.
redis_client = redis.Redis.from_pool(
    redis.BlockingConnectionPool.from_url(
        settings.redis_url,
        max_connections=100,
        timeout=5,
        socket_timeout=1,
        socket_connect_timeout=1,
    )
)


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )


async def get_session() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session


log = logging.getLogger("eventhub")


# Caching and rate limits fail open: if Redis is down, pages come from PostgreSQL and requests
# are not counted. Seat holds are always decided by PostgreSQL, so nothing can be double-sold.


def _public(raw: bytes, stale_ok: int, max_age: int | None = None) -> Response:
    """JSON that looks the same to everyone, so Cloudflare may answer for us: for
    CACHE_TTL_SECONDS, or `max_age`, then `stale_ok` seconds more while it fetches a new copy, and
    ten times that while the server is down. Not s-maxage: with it, Cloudflare ignores the
    stale-* parts."""
    # Always here, because CORSMiddleware skips requests without an Origin, and Cloudflare would
    # then give that copy to browsers.
    headers = {"Access-Control-Allow-Origin": "*"}
    if settings.cache_ttl_seconds > 0:  # else RequestMiddleware says no-store
        control = f"public, max-age={max_age or settings.cache_ttl_seconds}"
        if stale_ok:
            control += f", stale-while-revalidate={stale_ok}, stale-if-error={stale_ok * 10}"
        headers["Cache-Control"] = control
    return Response(raw, media_type="application/json", headers=headers)


async def cache_get(key: str, stale_ok: int = 0, max_age: int | None = None) -> Response | None:
    if settings.cache_ttl_seconds <= 0:
        return None
    try:
        raw = await redis_client.get(f"cache:{key}")
    except RedisError:
        log.warning("cache read failed", exc_info=True)
        return None
    return None if raw is None else _public(raw, stale_ok, max_age)


async def cache_put(
    key: str, data: Any, stale_ok: int = 0, session: AsyncSession | None = None
) -> Response:
    """Stores data for CACHE_TTL_SECONDS and returns it as the response. Only for data that
    anyone may see: Cloudflare keeps the response too (see _public).

    `session`, the one data was read with, is closed first, so its connection is back in the
    pool before Redis is called: a Redis that hangs would keep it a second (see redis_client)."""
    if session is not None:
        await session.close()
    raw = to_json(data)
    if settings.cache_ttl_seconds > 0:
        try:
            await redis_client.set(f"cache:{key}", raw, ex=settings.cache_ttl_seconds)
        except RedisError:
            log.warning("cache write failed", exc_info=True)
    return _public(raw, stale_ok)


_building: dict[str, asyncio.Task[bytes]] = {}


async def cached(
    key: str,
    build: Callable[[], Awaitable[Any]],
    session: AsyncSession | None = None,
    stale_ok: int = 0,
    max_age: int | None = None,
) -> Response:
    """The cached response, or build()'s result, shared by every request that misses meanwhile.

    Not for endpoints that query PostgreSQL first (get_optional_user does): the waiting requests
    could hold every pooled connection while build() needs one. `session`, the one build()
    reads with, is closed before the cache is written, as in cache_put."""
    if hit := await cache_get(key, stale_ok, max_age):
        return hit
    if (task := _building.get(key)) is None:

        async def run() -> bytes:
            return (await cache_put(key, await build(), session=session)).body

        task = _building[key] = asyncio.create_task(run())
        task.add_done_callback(lambda _: _building.pop(key))
    return _public(await asyncio.shield(task), stale_ok, max_age)


async def rate_limit(key: str, limit: int, window_seconds: int) -> str | None:
    """Allows `limit` calls per window, or raises 429 RATE_LIMITED with Retry-After.

    Returns the counter this call was added to, for rate_limit_undo."""
    # ponytail: fixed window, so up to 2x limit across a window boundary; sliding window
    # (sorted set) if that burst matters.
    now = int(time.time())
    bucket = f"rl:{key}:{now // window_seconds}"
    try:
        async with redis_client.pipeline(transaction=True) as pipe:
            count, _ = await pipe.incr(bucket).expire(bucket, window_seconds).execute()
    except RedisError:
        log.warning("rate limit check failed", exc_info=True)
        return None
    if count > limit:
        retry_after = window_seconds - now % window_seconds
        raise AppError(
            429,
            "RATE_LIMITED",
            f"Too many requests. Try again in {retry_after} seconds.",
            headers={"Retry-After": str(retry_after)},
        )
    return bucket


async def rate_limit_undo(*buckets: str | None) -> None:
    """Takes calls back out of their counters, for limits that only count failures."""
    try:
        for bucket in filter(None, buckets):
            await redis_client.decr(bucket)
    except RedisError:
        log.warning("rate limit undo failed", exc_info=True)
