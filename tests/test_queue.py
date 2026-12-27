"""US-30 waiting room, US-31 admission, US-32 rate limits, and phase F caching."""

import asyncio
import time
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest
from redis.asyncio import BlockingConnectionPool, Redis
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import event, update
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from app import db
from app.booking import router as booking_router
from app.catalog import router as catalog_router
from app.config import settings
from app.db import SessionLocal, engine, rate_limit, redis_client
from app.errors import AppError
from app.models import Show, ShowSeat, User
from app.queue import router as queue_router
from app.queue.router import _sign, check_admission
from tests.test_booking import hold, seat_map
from tests.test_catalog import CATEGORIES, in_days, make_event, make_venue
from tests.test_payments import checkout, pay


async def _set_show(show_id, **values) -> None:
    async with SessionLocal() as session:
        await session.execute(update(Show).where(Show.id == show_id).values(**values))
        await session.commit()


async def _join(client, headers, show_id) -> dict:
    r = await client.post(f"/shows/{show_id}/queue", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


async def _status(client, headers, token) -> dict:
    r = await client.get(f"/queue/{token}", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


async def _rewind_queue(show_id, seconds: float) -> None:
    """Pretends the admission clock last moved `seconds` ago."""
    secs, micros = await redis_client.time()
    await redis_client.set(f"queue:{show_id}:last", str(secs + micros / 1e6 - seconds))


@pytest.fixture
async def queued(show) -> str:
    await _set_show(show, queue_enabled=True)
    return show


async def test_holds_need_admission_only_when_the_queue_is_on(client, make_user, show):
    _, h = await make_user()
    r = await client.post(f"/shows/{show}/queue", headers=h)
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "QUEUE_DISABLED"

    await _set_show(show, queue_enabled=True)
    seat = (await seat_map(client, show))[0]["seat_id"]
    r = await hold(client, h, show, [seat])
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "NOT_ADMITTED"
    r = await hold(client, h | {"Admission-Token": "garbage"}, show, [seat])
    assert r.json()["error"]["code"] == "NOT_ADMITTED"


async def test_joining_again_keeps_the_number(client, make_user, queued):
    _, a = await make_user()
    _, b = await make_user()
    assert (await _join(client, a, queued))["number"] == 1
    assert (await _join(client, b, queued))["number"] == 2
    assert (await _join(client, a, queued))["number"] == 1


async def test_early_joiners_are_shuffled_at_on_sale_time(client, make_user, queued):
    await _set_show(queued, sale_starts_at=datetime.now(UTC) + timedelta(hours=1))
    users = [(await make_user())[1] for _ in range(30)]
    for h in users:
        joined = await _join(client, h, queued)
        assert joined["number"] is None
    status = await _status(client, users[-1], joined["queue_token"])
    assert status == {"status": "WAITING", "poll_after_ms": 60_000}

    # Holding before on-sale time is refused, queue or not.
    await _set_show(queued, queue_enabled=False)
    seat = (await seat_map(client, queued))[0]["seat_id"]
    r = await hold(client, users[0], queued, [seat])
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "INVALID_STATE"

    await _set_show(queued, queue_enabled=True, sale_starts_at=datetime.now(UTC))
    _, late = await make_user()
    assert (await _join(client, late, queued))["number"] == 31
    numbers = [(await _join(client, h, queued))["number"] for h in users]
    assert sorted(numbers) == list(range(1, 31))
    assert numbers != list(range(1, 31))  # fails by chance once in 30! runs


async def test_nobody_keeps_waiting_once_the_waiting_room_is_turned_off(
    client, make_user, queued, monkeypatch
):
    """Newcomers go straight to the seats then, so those who waited must not be behind them."""
    monkeypatch.setattr(settings, "queue_admit_per_second", 1)
    monkeypatch.setattr(settings, "cache_ttl_seconds", 0)
    on_sale = datetime.now(UTC) + timedelta(hours=1)
    await _set_show(queued, sale_starts_at=on_sale)
    _, early = await make_user()
    early_token = (await _join(client, early, queued))["queue_token"]
    await _set_show(queued, queue_enabled=False)
    assert (await _status(client, early, early_token))["status"] == "WAITING"  # not on sale yet

    await _set_show(queued, queue_enabled=True, sale_starts_at=datetime.now(UTC))
    _, late = await make_user()
    late_token = (await _join(client, late, queued))["queue_token"]
    assert (await _status(client, late, late_token))["status"] == "WAITING"
    await _set_show(queued, queue_enabled=False)
    for headers, token in ((early, early_token), (late, late_token)):
        assert (await _status(client, headers, token))["status"] == "ADMITTED"


async def test_admitted_at_a_fixed_rate_then_can_hold(client, make_user, queued, monkeypatch):
    monkeypatch.setattr(settings, "queue_admit_per_second", 1)
    a_user, a = await make_user()
    _, b = await make_user()
    _, c = await make_user()
    ta = (await _join(client, a, queued))["queue_token"]
    tb = (await _join(client, b, queued))["queue_token"]
    tc = (await _join(client, c, queued))["queue_token"]

    waiting = await _status(client, a, ta)
    assert waiting == {"status": "WAITING", "position": 1, "poll_after_ms": 1_000}

    await _rewind_queue(queued, 1.5)  # 1.5 seconds at 1 per second: one customer let in
    admitted = await _status(client, a, ta)
    assert admitted["status"] == "ADMITTED"
    assert admitted["admission_expires_at"].endswith("+07:00")
    assert (await _status(client, b, tb))["position"] == 1
    assert (await _status(client, c, tc))["position"] == 2

    # Someone else's queue token is not yours.
    assert (await client.get(f"/queue/{ta}", headers=b)).status_code == 404

    token = admitted["admission_token"]
    seats = [s["seat_id"] for s in await seat_map(client, queued)]
    r = await hold(client, b | {"Admission-Token": token}, queued, [seats[1]])
    assert r.json()["error"]["code"] == "NOT_ADMITTED"  # admits a, not b
    r = await hold(client, a | {"Admission-Token": token}, queued, [seats[0]])
    assert r.status_code == 201, r.text

    with pytest.raises(AppError):  # only for this show
        check_admission(token, a_user.id, uuid.uuid4())
    claims = {"typ": "admission", "sub": str(a_user.id), "show": queued}
    expired = _sign(claims | {"exp": datetime.now(UTC) - timedelta(seconds=1)})
    with pytest.raises(AppError):
        check_admission(expired, a_user.id, uuid.UUID(queued))
    # An admission token never works as an access token.
    r = await client.get("/me/tickets", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401


async def test_after_an_outage_at_most_15_seconds_of_customers_come_in_at_once(
    client, make_user, queued, monkeypatch
):
    monkeypatch.setattr(settings, "queue_admit_per_second", 1)
    users = [(await make_user())[1] for _ in range(16)]
    tokens = [(await _join(client, h, queued))["queue_token"] for h in users]
    await _rewind_queue(queued, 120)  # nobody could poll for two minutes
    assert (await _status(client, users[15], tokens[15]))["position"] == 1  # 15 let in, not 16


async def test_early_joiners_poll_one_after_another_once_the_sale_opens(
    client, make_user, queued, monkeypatch
):
    monkeypatch.setattr(queue_router, "EARLY_POLLS_PER_SECOND", 0.1)  # one every 10 seconds
    await _set_show(queued, sale_starts_at=datetime.now(UTC) + timedelta(seconds=50))
    users = [(await make_user())[1] for _ in range(3)]
    for h in users:
        await _join(client, h, queued)
    # Joining again, as a page does when reloaded, keeps the turn.
    tokens = [(await _join(client, h, queued))["queue_token"] for h in users]
    waits = [
        (await _status(client, h, t))["poll_after_ms"] for h, t in zip(users, tokens, strict=True)
    ]
    assert waits == pytest.approx([50_000, 60_000, 70_000], abs=2_000)


@pytest.mark.parametrize(("ahead", "poll_after_ms"), [(199, 5_000), (50_000, 60_000)])
async def test_the_further_back_the_less_often_you_poll(
    client, make_user, queued, monkeypatch, ahead, poll_after_ms
):
    monkeypatch.setattr(settings, "queue_admit_per_second", 20)
    await redis_client.set(f"queue:{queued}:seq", ahead)
    _, h = await make_user()
    token = (await _join(client, h, queued))["queue_token"]
    await redis_client.set(f"queue:{queued}:serving", 0)
    await _rewind_queue(queued, 0)
    status = await _status(client, h, token)
    assert status["position"] == pytest.approx(ahead + 1, abs=5)  # some come in meanwhile
    assert status["poll_after_ms"] == pytest.approx(poll_after_ms, abs=150)


async def test_used_up_admission_sends_you_to_the_back(client, make_user, queued, monkeypatch):
    monkeypatch.setattr(settings, "queue_admit_per_second", 1)
    a_user, a = await make_user()
    _, b = await make_user()
    ta = (await _join(client, a, queued))["queue_token"]
    await _join(client, b, queued)
    await _rewind_queue(queued, 1.5)
    assert (await _status(client, a, ta))["status"] == "ADMITTED"

    key = f"queue:{queued}:admitted"
    at = float(await redis_client.hget(key, str(a_user.id)))
    await redis_client.hset(key, str(a_user.id), str(at - 601))
    assert await _status(client, a, ta) == {"status": "EXPIRED"}
    assert (await _join(client, a, queued))["number"] == 3


async def test_the_waiting_room_says_when_the_show_is_sold_out(
    client, make_user, queued, monkeypatch
):
    """Thousands went on waiting for a show that had nothing left to sell."""

    async def mark(status, seat_ids) -> None:
        async with SessionLocal() as session:
            await session.execute(
                update(ShowSeat).where(ShowSeat.seat_id.in_(seat_ids)).values(status=status)
            )
            await session.commit()

    monkeypatch.setattr(settings, "queue_admit_per_second", 1)
    (_, a), (_, b) = await make_user(), await make_user()
    first, second = [(await _join(client, h, queued))["queue_token"] for h in (a, b)]
    seats = [s["seat_id"] for s in await seat_map(client, queued)]
    await _rewind_queue(queued, 1)
    turn = await _status(client, a, first)
    waiting = await _status(client, b, second)
    assert (waiting["status"], waiting["position"]) == ("WAITING", 1)
    assert "only_held_left" not in waiting

    await mark("BLOCKED", seats[1:])
    buyer = a | {"Admission-Token": turn["admission_token"]}
    order = await checkout(client, buyer, queued, seats[:1])
    await _rewind_queue(queued, 0)
    held = await _status(client, b, second)  # not paid yet, so the seat may come back
    assert (held["status"], held["only_held_left"]) == ("WAITING", True)

    await pay(client, order)
    assert await _status(client, b, second) == {"status": "SOLD_OUT"}
    assert await _status(client, a, first) == {"status": "SOLD_OUT"}

    await mark("AVAILABLE", seats[1:])  # the organizer had kept some back
    await _rewind_queue(queued, 0)
    again = await _status(client, b, second)
    assert (again["status"], again["position"]) == ("WAITING", 1)  # their place is still theirs


async def test_a_show_is_not_sold_out_before_its_sale_opens(client, make_user, queued, published):
    """Organizers block the seats while they prepare, and open them in time for the sale."""
    async with SessionLocal() as session:
        await session.execute(update(ShowSeat).values(status="BLOCKED"))
        await session.commit()
    venue = await make_venue(client, published["admin"], name="Another venue")
    await make_event(client, published["organizer"], venue["id"])  # its free seats do not count
    await _set_show(queued, sale_starts_at=datetime.now(UTC) + timedelta(hours=1))
    _, h = await make_user()
    token = (await _join(client, h, queued))["queue_token"]
    assert (await _status(client, h, token))["status"] == "WAITING"
    await _set_show(queued, sale_starts_at=datetime.now(UTC))
    assert (await _status(client, h, token))["status"] == "SOLD_OUT"


async def test_hold_requests_are_rate_limited_per_user(client, make_user):
    _, a = await make_user()
    _, b = await make_user()
    missing = str(uuid.uuid4())
    for _ in range(10):
        assert (await hold(client, a, missing, [missing])).status_code == 404
    r = await hold(client, a, missing, [missing])
    assert r.status_code == 429
    assert r.json()["error"]["code"] == "RATE_LIMITED"
    assert 1 <= int(r.headers["Retry-After"]) <= 60
    assert (await hold(client, b, missing, [missing])).status_code == 404  # per user


async def test_rate_limit_holds_when_calls_outnumber_redis_connections():
    calls = (rate_limit("burst", 10, 3600) for _ in range(300))
    results = await asyncio.gather(*calls, return_exceptions=True)
    assert sum(not isinstance(r, AppError) for r in results) == 10


async def test_waiting_on_redis_keeps_no_database_connection(
    client, make_user, queued, monkeypatch
):
    """A Redis that hangs must not tie up the pooled connections payment webhooks need."""
    _, h = await make_user()
    in_use = []

    async def note(*args, **kwargs):
        in_use.append(engine.pool.checkedout())
        return 1

    monkeypatch.setattr(booking_router, "rate_limit", note)
    monkeypatch.setattr(queue_router, "_JOIN", note)
    assert (await hold(client, h, queued, [str(uuid.uuid4())])).status_code == 403
    assert (await client.post(f"/shows/{queued}/queue", headers=h)).status_code == 200

    # Public pages read PostgreSQL first, then write the cache: the connection goes back before.
    monkeypatch.setattr(settings, "cache_ttl_seconds", 2)
    monkeypatch.setattr(redis_client, "set", note)
    event_id = (await client.get("/shows")).json()["items"][0]["event"]["id"]
    for path in (f"/events/{event_id}", f"/shows/{queued}/seats", f"/shows/{queued}/seats/status"):
        assert (await client.get(path, headers=h)).status_code == 200, path
    assert in_use == [0] * 6


async def test_a_crowd_joining_at_once_takes_one_database_connection(client, make_user, queued):
    """Each join used to hold its own: in a rush they waited for Python, not PostgreSQL, until
    the pool ran out and joins, holds and payment webhooks got 503."""
    crowd = [(await make_user())[1] for _ in range(60)]
    in_use = []

    def note(*args):
        in_use.append(engine.pool.checkedout())

    event.listen(engine.sync_engine, "checkout", note)
    try:
        joined = await asyncio.gather(*(_join(client, h, queued) for h in crowd))
    finally:
        event.remove(engine.sync_engine, "checkout", note)
    assert sorted(j["number"] for j in joined) == list(range(1, 61))
    assert max(in_use) == 1
    assert len(in_use) < 10  # shared reads, not 60 that take turns


async def test_joins_read_together_each_get_their_own_answer(client, make_user, queued, published):
    async def signed_out():
        _, h = await make_user()
        assert (await client.post("/auth/logout-all", headers=h)).status_code == 204
        return h

    async def unverified():
        user, h = await make_user()
        async with SessionLocal() as session:
            await session.execute(
                update(User).where(User.id == user.id).values(email_verified_at=None)
            )
            await session.commit()
        return h

    (_, good), (_, also_good) = await make_user(), await make_user()
    asked = [
        (good, queued, 200),
        (await signed_out(), queued, 401),
        (await unverified(), queued, 403),
        (published["organizer"], queued, 403),
        (good, uuid.uuid4(), 404),
        ({}, queued, 401),
        (also_good, queued, 200),
    ]
    answers = await asyncio.gather(
        *(client.post(f"/shows/{show}/queue", headers=h) for h, show, _ in asked)
    )
    assert [r.status_code for r in answers] == [status for *_, status in asked]
    assert answers[2].json()["error"]["code"] == "EMAIL_NOT_VERIFIED"
    for h, r in ((good, answers[0]), (also_good, answers[-1])):  # nobody gets another's token
        assert (await _status(client, h, r.json()["queue_token"]))["status"]


async def test_joins_fail_together_when_postgresql_is_busy_then_work_again(
    client, make_user, queued, monkeypatch
):
    crowd = [(await make_user())[1] for _ in range(5)]
    monkeypatch.setattr(queue_router, "_JOINS_PER_READ", 2)
    tries = []

    @asynccontextmanager
    async def busy():
        tries.append(1)
        await asyncio.sleep(0.5)  # the pool takes 3 seconds to give up: all five are waiting
        raise PoolTimeoutError("QueuePool limit reached")
        yield

    async def join_all():
        joins = (client.post(f"/shows/{queued}/queue", headers=h) for h in crowd)
        return [r.status_code for r in await asyncio.wait_for(asyncio.gather(*joins), 5)]

    with monkeypatch.context() as m:
        m.setattr(queue_router, "SessionLocal", busy)
        assert await join_all() == [503] * 5
    assert len(tries) == 1  # not once more for each batch behind
    assert await join_all() == [200] * 5


async def test_a_silent_redis_costs_a_call_one_second(monkeypatch):
    writers = []

    async def silent(reader, writer):  # accepts the connection, never answers
        writers.append(writer)
        await asyncio.sleep(30)

    server = await asyncio.start_server(silent, "127.0.0.1", 0)
    pool, kwargs = redis_client.connection_pool, redis_client.connection_pool.connection_kwargs
    url = f"redis://127.0.0.1:{server.sockets[0].getsockname()[1]}"
    timeouts = {k: kwargs[k] for k in ("socket_timeout", "socket_connect_timeout") if k in kwargs}
    hung = Redis.from_pool(BlockingConnectionPool.from_url(url, timeout=pool.timeout, **timeouts))
    monkeypatch.setattr(db, "redis_client", hung)
    started = time.monotonic()
    assert await rate_limit("hung", 1, 60) is None  # let through, as when Redis is down
    assert time.monotonic() - started < 1.5
    server.close()


async def test_public_pages_are_cached_briefly(client, make_user, published, monkeypatch):
    monkeypatch.setattr(settings, "cache_ttl_seconds", 2)
    show = published["show_id"]
    _, h = await make_user()

    before = (await client.get(f"/shows/{show}/seats")).json()
    shows = (await client.get("/shows")).json()
    event_id = shows["items"][0]["event"]["id"]
    event = (await client.get(f"/events/{event_id}")).json()

    seat = before["sections"][0]["rows"][0]["seats"][0]["seat_id"]
    assert (await hold(client, h, show, [seat])).status_code == 201
    # Served from Redis: identical, including the stale seat and its as_of.
    assert (await client.get(f"/shows/{show}/seats")).json() == before
    assert (await client.get("/shows")).json() == shows
    assert (await client.get(f"/events/{event_id}")).json() == event

    await redis_client.flushdb()
    catalog_router._free_seats.clear()
    after = (await client.get(f"/shows/{show}/seats")).json()
    assert after["sections"][0]["rows"][0]["seats"][0]["status"] == "HELD"
    assert (await client.get("/shows")).json()["items"][0]["available_seats"] == 8

    # Unpublished events are never cached, so their organizer's view cannot leak.
    venue = await make_venue(client, published["admin"], name="Small Hall")
    draft_id, _ = await make_event(client, published["organizer"], venue["id"])
    r = await client.get(f"/events/{draft_id}", headers=published["organizer"])
    assert r.status_code == 200
    assert (await client.get(f"/events/{draft_id}")).status_code == 404


async def test_a_cached_event_page_costs_signed_in_customers_no_query(
    client, make_user, published, monkeypatch
):
    monkeypatch.setattr(settings, "cache_ttl_seconds", 2)
    _, h = await make_user()
    event_id = (await client.get("/shows")).json()["items"][0]["event"]["id"]
    assert (await client.get(f"/events/{event_id}")).status_code == 200  # now cached
    statements = []

    def record(conn, cursor, statement, *args):
        statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        assert (await client.get(f"/events/{event_id}", headers=h)).status_code == 200
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)
    assert statements == []


async def test_only_public_pages_may_be_cached(client, published, monkeypatch):
    monkeypatch.setattr(settings, "cache_ttl_seconds", 2)
    show, org_h = published["show_id"], published["organizer"]
    event_id = (await client.get("/shows")).json()["items"][0]["event"]["id"]
    venue = await make_venue(client, published["admin"], name="Small Hall")
    draft_id, _ = await make_event(client, org_h, venue["id"])
    await redis_client.flushdb()

    browsing = "public, max-age=2, stale-while-revalidate=30, stale-if-error=300"
    public = {
        "/shows": browsing,
        f"/events/{event_id}": browsing,
        f"/shows/{show}/seats": "public, max-age=60",  # loaded once, then the next one is polled
        f"/shows/{show}/seats/status": "public, max-age=2",  # customers pick seats from it
    }
    # Cloudflare gives one copy to everyone, whoever asked first: here nobody in a browser, then
    # (from Redis) a page with a cookie.
    for headers in ({}, {"Origin": "https://other.example", "Cookie": "a=b"}):
        for path, expected in public.items():
            r = await client.get(path, headers=headers)
            assert (r.status_code, r.headers["cache-control"]) == (200, expected), path
            assert r.headers.get_list("access-control-allow-origin") == ["*"], path

    private = [
        (f"/events/{draft_id}", org_h, 200),  # only its organizer may see it
        (f"/events/{draft_id}", {}, 404),  # must not outlive its approval
        (f"/events/{uuid.uuid4()}", {}, 404),
        (f"/shows/{uuid.uuid4()}/seats", {}, 404),
        (f"/shows/{uuid.uuid4()}/seats/status", {}, 404),
        ("/shows?limit=0", {}, 422),
        ("/me", org_h, 200),
    ]
    for path, headers, status in private:
        r = await client.get(path, headers=headers)
        assert (r.status_code, r.headers["cache-control"]) == (status, "no-store"), path

    monkeypatch.setattr(settings, "cache_ttl_seconds", 0)  # caching off means off everywhere
    for path in public:
        assert (await client.get(path)).headers["cache-control"] == "no-store", path


async def test_simultaneous_seat_map_requests_share_one_build(client, show, monkeypatch):
    monkeypatch.setattr(settings, "cache_ttl_seconds", 2)
    responses = await asyncio.gather(*(client.get(f"/shows/{show}/seats") for _ in range(20)))
    assert {r.status_code for r in responses} == {200}
    assert len({r.json()["as_of"] for r in responses}) == 1  # stamped once per build

    missing = f"/shows/{uuid.uuid4()}/seats"
    responses = await asyncio.gather(*(client.get(missing) for _ in range(5)))
    assert {r.status_code for r in responses} == {404}


async def test_sale_must_start_before_the_show(client, published):
    org_h = published["organizer"]
    show = published["show_id"]  # starts in 30 days
    await _set_show(show, sale_starts_at=datetime.now(UTC) + timedelta(days=2))
    r = await client.patch(f"/shows/{show}", json={"sale_starts_at": in_days(40)}, headers=org_h)
    assert r.status_code == 422
    r = await client.patch(f"/shows/{show}", json={"sale_starts_at": in_days(1)}, headers=org_h)
    assert r.status_code == 200
    assert r.json()["sale_starts_at"].endswith("+07:00")
    r = await client.patch(f"/shows/{show}", json={"sale_starts_at": None}, headers=org_h)
    assert r.json()["sale_starts_at"] is None

    # On sale now, and the waiting room may have opened: it would keep letting customers in
    # to holds refused until the new time.
    r = await client.patch(f"/shows/{show}", json={"sale_starts_at": in_days(1)}, headers=org_h)
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "INVALID_STATE"
    # Sending the time it already has changes nothing, and the rest still goes through.
    body = {"sale_starts_at": None, "queue_enabled": True}
    assert (await client.patch(f"/shows/{show}", json=body, headers=org_h)).status_code == 200

    venue = await make_venue(client, published["admin"], name="Small Hall")
    event_id = (await client.post("/events", json={"title": "Another"}, headers=org_h)).json()["id"]
    body = {
        "venue_id": venue["id"],
        "starts_at": in_days(5),
        "sale_starts_at": in_days(6),
        "categories": CATEGORIES,
    }
    r = await client.post(f"/events/{event_id}/shows", json=body, headers=org_h)
    assert r.status_code == 422


async def test_redis_outage_degrades_only_the_waiting_room(client, make_user, show, monkeypatch):
    monkeypatch.setattr(settings, "cache_ttl_seconds", 2)

    def down(*args, **kwargs):
        raise RedisConnectionError("redis is down")

    for name in ("get", "set", "pipeline", "evalsha"):
        monkeypatch.setattr(redis_client, name, down)
    _, h = await make_user()
    seat = (await seat_map(client, show))[0]["seat_id"]  # cache skipped
    assert (await hold(client, h, show, [seat])).status_code == 201  # not rate limited

    await _set_show(show, queue_enabled=True)
    r = await client.post(f"/shows/{show}/queue", headers=h)
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "SERVICE_UNAVAILABLE"


async def test_polls_go_on_with_the_old_copy_of_the_show_while_postgresql_is_busy(
    client, make_user, queued, monkeypatch
):
    monkeypatch.setattr(settings, "cache_ttl_seconds", 2)
    _, h = await make_user()
    token = (await _join(client, h, queued))["queue_token"]
    await _status(client, h, token)  # the show is read and kept
    show_id = uuid.UUID(queued)

    async def busy(*args):
        raise PoolTimeoutError("every connection is in use")

    def expire():
        queue_router._polled[show_id] = (0, queue_router._polled[show_id][1])

    monkeypatch.setattr(queue_router, "_find_published", busy)
    expire()
    await _status(client, h, token)  # 200, not 503
    expire()
    async with queue_router._polled_lock:  # another poll is reading the show: no waiting
        await asyncio.wait_for(_status(client, h, token), timeout=1)


async def test_polling_does_not_read_postgresql(client, make_user, queued, monkeypatch):
    monkeypatch.setattr(settings, "cache_ttl_seconds", 2)
    _, h = await make_user()
    token = (await _join(client, h, queued))["queue_token"]
    statements = []

    def record(conn, cursor, statement, *args):
        statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        # Twenty polls at once and nothing remembered yet: one of them reads the show.
        polls = [client.get(f"/queue/{token}", headers=h) for _ in range(20)]
        assert {r.status_code for r in await asyncio.gather(*polls)} == {200}
        assert len(statements) == 1, statements
        statements.clear()
        for _ in range(5):
            await _status(client, h, token)
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)
    assert statements == []
