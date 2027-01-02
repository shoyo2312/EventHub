"""US-10 hold, US-11 ticket limit, US-12 release, US-13 expiry."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import insert, select, update

from app.config import settings
from app.db import SessionLocal
from app.models import Hold, HoldSeat, ShowSeat
from app.worker import release_expired_holds
from tests.test_catalog import make_event, make_venue, publish


async def seat_map(client, show_id) -> list[dict]:
    r = await client.get(f"/shows/{show_id}/seats")
    return [seat for s in r.json()["sections"] for row in s["rows"] for seat in row["seats"]]


async def statuses(client, show_id) -> list[str]:
    return [s["status"] for s in await seat_map(client, show_id)]


async def hold(client, headers, show_id, seat_ids, key=None):
    return await client.post(
        "/holds",
        json={"show_id": show_id, "seat_ids": seat_ids},
        headers=headers | {"Idempotency-Key": key or str(uuid.uuid4())},
    )


async def _set_hold(hold_id, **values) -> None:
    async with SessionLocal() as session:
        await session.execute(update(Hold).where(Hold.id == hold_id).values(**values))
        await session.commit()


def _past() -> datetime:
    return datetime.now(UTC) - timedelta(seconds=1)


async def test_key_reused_for_another_request_is_refused(client, make_user, show):
    _, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    first = await hold(client, h, show, seats[:2], key="tab-1")
    replay = await hold(client, h, show, seats[1::-1], key="tab-1")  # same seats, other order
    assert (replay.status_code, replay.json()["id"]) == (201, first.json()["id"])
    other = await hold(client, h, show, seats[2:4], key="tab-1")
    assert (other.status_code, other.json()["error"]["code"]) == (422, "VALIDATION_ERROR")

    order_h = h | {"Idempotency-Key": "pay-1"}
    r = await client.post("/orders", json={"hold_id": first.json()["id"]}, headers=order_h)
    assert r.status_code == 201
    r = await client.post("/orders", json={"hold_id": str(uuid.uuid4())}, headers=order_h)
    assert (r.status_code, r.json()["error"]["code"]) == (422, "VALIDATION_ERROR")


async def test_hold_replay_release(client, make_user, show):
    _, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]

    r = await hold(client, h, show, seats[:2], key="tab-1")
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["status"] == "HELD"
    assert [s["seat_id"] for s in body["seats"]] == seats[:2]
    assert body["estimated_total"] == 2 * 2_500_000
    assert body["expires_at"].endswith("+07:00")
    assert (await statuses(client, show))[:3] == ["HELD", "HELD", "AVAILABLE"]

    replay = await hold(client, h, show, seats[:2], key="tab-1")
    assert replay.status_code == 201
    assert replay.json()["id"] == body["id"]

    r = await hold(client, h, show, seats[2:3])
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "ACTIVE_HOLD_EXISTS"
    assert r.json()["error"]["details"]["hold_id"] == body["id"]

    # Another customer's hold is not revealed.
    _, other_h = await make_user()
    assert (await client.get(f"/holds/{body['id']}", headers=other_h)).status_code == 404
    assert (await client.delete(f"/holds/{body['id']}", headers=other_h)).status_code == 404
    assert (await client.get(f"/holds/{body['id']}", headers=h)).json()["status"] == "HELD"

    assert (await client.delete(f"/holds/{body['id']}", headers=h)).status_code == 204
    assert set(await statuses(client, show)) == {"AVAILABLE"}
    r = await client.delete(f"/holds/{body['id']}", headers=h)
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "HOLD_NOT_ACTIVE"
    assert (await hold(client, h, show, seats[2:3])).status_code == 201


async def test_paying_hold_cannot_be_released(client, make_user, show):
    _, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    hold_id = (await hold(client, h, show, seats[:1])).json()["id"]
    await _set_hold(hold_id, status="PAYING")
    r = await client.delete(f"/holds/{hold_id}", headers=h)
    assert r.json()["error"]["code"] == "HOLD_NOT_ACTIVE"
    assert (await statuses(client, show))[0] == "HELD"


async def test_hold_is_all_or_nothing(client, make_user, show):
    _, a_h = await make_user()
    _, b_h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    assert (await hold(client, a_h, show, seats[:1])).status_code == 201

    r = await hold(client, b_h, show, [seats[1], seats[0]])
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "SEAT_UNAVAILABLE"
    assert r.json()["error"]["details"]["seat_ids"] == [seats[0]]
    assert (await statuses(client, show))[:2] == ["HELD", "AVAILABLE"]


async def test_hold_validation(client, make_user, show):
    _, h = await make_user()
    _, org_h = await make_user("organizer")
    seat = (await seat_map(client, show))[0]["seat_id"]

    for seat_ids in ([], [seat, seat], [str(uuid.uuid4()) for _ in range(9)], [str(uuid.uuid4())]):
        r = await hold(client, h, show, seat_ids)
        assert r.status_code == 422, seat_ids
        assert r.json()["error"]["code"] == "VALIDATION_ERROR"

    r = await client.post("/holds", json={"show_id": show, "seat_ids": [seat]}, headers=h)
    assert r.status_code == 422  # no Idempotency-Key
    assert (await hold(client, org_h, show, [seat])).status_code == 403
    assert (await hold(client, h, str(uuid.uuid4()), [seat])).status_code == 404
    assert set(await statuses(client, show)) == {"AVAILABLE"}


async def test_ticket_limit_counts_bought_seats(client, make_user, show):
    user, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    async with SessionLocal() as session:  # 6 tickets already bought
        hold_id = await session.scalar(
            insert(Hold)
            .values(
                user_id=user.id,
                show_id=show,
                status="CONFIRMED",
                qty=6,
                expires_at=_past(),
                idempotency_key="bought",
            )
            .returning(Hold.id)
        )
        await session.execute(
            insert(HoldSeat),
            [{"hold_id": hold_id, "show_id": show, "seat_id": s} for s in seats[:6]],
        )
        await session.execute(
            update(ShowSeat)
            .where(ShowSeat.show_id == show, ShowSeat.seat_id.in_(seats[:6]))
            .values(status="SOLD", hold_id=hold_id)
        )
        await session.commit()

    r = await hold(client, h, show, seats[6:9])
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "PURCHASE_LIMIT_EXCEEDED"
    assert r.json()["error"]["details"]["remaining"] == 2
    assert (await statuses(client, show))[6:] == ["AVAILABLE"] * 3
    assert (await hold(client, h, show, seats[6:8])).status_code == 201


async def test_two_tabs_cannot_exceed_limit(client, make_user, show):
    _, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    results = await asyncio.gather(
        hold(client, h, show, seats[:5]), hold(client, h, show, seats[5:])
    )
    assert sorted(r.status_code for r in results) == [201, 409]
    assert (await statuses(client, show)).count("HELD") in (4, 5)


async def test_expired_holds_are_released(client, make_user, show):
    _, a_h = await make_user()
    _, b_h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]

    # The customer's own overdue hold does not block one for other seats, even before the job runs.
    first = (await hold(client, a_h, show, seats[:1])).json()["id"]
    await _set_hold(first, expires_at=_past())
    second = (await hold(client, a_h, show, seats[1:2])).json()["id"]
    assert (await client.get(f"/holds/{first}", headers=a_h)).json()["status"] == "EXPIRED"

    paying = (await hold(client, b_h, show, seats[2:3])).json()["id"]
    await _set_hold(second, expires_at=_past())
    assert (await client.get(f"/holds/{second}", headers=a_h)).json()["status"] == "EXPIRED"
    await _set_hold(paying, status="PAYING", expires_at=_past())

    assert await release_expired_holds() == 1
    assert (await client.get(f"/holds/{second}", headers=a_h)).json()["status"] == "EXPIRED"
    # PAYING is left for reconciliation (US-23): the customer may already have paid.
    assert (await statuses(client, show))[:3] == ["AVAILABLE", "AVAILABLE", "HELD"]
    async with SessionLocal() as session:
        assert await session.scalar(select(Hold.status).where(Hold.id == paying)) == "PAYING"
    assert await release_expired_holds() == 0


async def _hold_status(hold_id) -> str:
    async with SessionLocal() as session:
        return await session.scalar(select(Hold.status).where(Hold.id == hold_id))


async def test_overdue_seats_sell_while_the_worker_is_down(client, make_user, show):
    """US-13: only the worker used to release other customers' overdue holds, so while it was down
    their seats showed as taken, and were."""
    (_, a_h), (_, b_h) = await make_user(), await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    old = (await hold(client, a_h, show, seats[:2])).json()["id"]
    assert (await hold(client, b_h, show, seats[1:3])).status_code == 409  # not overdue yet
    await _set_hold(old, expires_at=_past())

    assert (await statuses(client, show))[:3] == ["AVAILABLE"] * 3
    r = await client.get(f"/shows/{show}/seats/status")
    assert r.json()["status"] == "A" * 9
    r = await hold(client, b_h, show, seats[1:3])
    assert r.status_code == 201, r.text
    assert (await statuses(client, show))[:3] == ["AVAILABLE", "HELD", "HELD"]
    assert await _hold_status(old) == "EXPIRED"  # with its other seat, which nobody asked for
    async with SessionLocal() as session:
        first = select(ShowSeat.status).where(ShowSeat.seat_id == uuid.UUID(seats[0]))
        assert await session.scalar(first) == "AVAILABLE"


async def test_an_organizer_blocks_overdue_seats_while_the_worker_is_down(
    client, make_user, published
):
    """The seat map shows them as free, so blocking them must not say they are taken."""
    show = published["show_id"]
    _, h = await make_user()
    seats = [s["seat_id"] for s in (await seat_map(client, show))[:2]]
    old = (await hold(client, h, show, seats)).json()["id"]
    url, block = f"/shows/{show}/seats/block", {"seat_ids": seats[:1]}
    r = await client.post(url, json=block, headers=published["organizer"])
    assert r.status_code == 409  # not overdue yet
    await _set_hold(old, expires_at=_past())

    r = await client.post(url, json=block, headers=published["organizer"])
    assert r.status_code == 204, r.text
    assert (await statuses(client, show))[:2] == ["BLOCKED", "AVAILABLE"]


async def test_a_request_takes_over_only_overdue_seats_it_can_have(client, make_user, show):
    (_, a_h), (_, b_h), (_, c_h) = [await make_user() for _ in range(3)]
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    paying = (await hold(client, a_h, show, seats[:1])).json()["id"]
    await _set_hold(paying, status="PAYING", expires_at=_past())  # may have paid: US-23 decides
    overdue = (await hold(client, b_h, show, seats[1:2])).json()["id"]
    await _set_hold(overdue, expires_at=_past())
    assert (await statuses(client, show))[:2] == ["HELD", "AVAILABLE"]

    r = await hold(client, c_h, show, seats[:2])
    assert r.status_code == 409
    assert r.json()["error"]["details"]["seat_ids"] == seats[:1]
    # All or nothing, and a request for other seats has nothing to do with it.
    assert (await hold(client, c_h, show, seats[2:3])).status_code == 201
    assert (await _hold_status(paying), await _hold_status(overdue)) == ("PAYING", "HELD")


async def test_only_one_customer_gets_an_overdue_seat(client, make_user, show, monkeypatch):
    monkeypatch.setattr("app.booking.router.HOLDS_PER_MINUTE", 1000)
    owner, *users = [(await make_user())[1] for _ in range(31)]
    seat = (await seat_map(client, show))[0]["seat_id"]
    for n in range(20):
        r = await hold(client, owner, show, [seat])
        assert r.status_code == 201, r.text
        await _set_hold(r.json()["id"], expires_at=_past())
        # Every other time the worker comes back at that moment, and may be first to release it.
        others = [] if n % 2 else [release_expired_holds()]
        results = await asyncio.gather(*(hold(client, h, show, [seat]) for h in users), *others)
        won = [r.json()["id"] for r in results[: len(users)] if r.status_code == 201]
        assert len(won) == 1 or (others and not won), [r.status_code for r in results[:30]]
        lost = {r.json()["error"]["code"] for r in results[: len(users)] if r.status_code != 201}
        assert lost == {"SEAT_UNAVAILABLE"}
        async with SessionLocal() as session:
            of = select(ShowSeat.hold_id).where(ShowSeat.seat_id == uuid.UUID(seat))
            assert [str(h) for h in await session.scalars(of) if h] == won
            await session.execute(update(ShowSeat).values(status="AVAILABLE", hold_id=None))
            await session.execute(update(Hold).values(status="RELEASED"))
            await session.commit()


async def _minutes_pass(user, minutes: float) -> None:
    """Moves everything the customer has held so far back in time."""
    back = timedelta(minutes=minutes)
    times = (Hold.created_at, Hold.updated_at, Hold.expires_at)
    async with SessionLocal() as session:
        await session.execute(
            update(Hold).where(Hold.user_id == user.id).values({t: t - back for t in times})
        )
        await session.commit()


async def test_seats_kept_three_times_without_paying_make_the_customer_wait(
    client, make_user, published
):
    """#83: one account could keep eight seats off sale for as long as it liked, for free."""
    show = published["show_id"]
    user, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)][:8]

    for key in ("order-1", "order-2"):  # checked out and never paid: 15 minutes, counted once
        r = await hold(client, h, show, seats)
        assert r.status_code == 201, r.text
        await _minutes_pass(user, 9.9)
        body = {"hold_id": r.json()["id"]}
        r = await client.post("/orders", json=body, headers=h | {"Idempotency-Key": key})
        await _minutes_pass(user, 4.9)
        r = await client.post(f"/orders/{r.json()['id']}/cancel", headers=h)
        assert r.json()["status"] == "EXPIRED"
    r = await hold(client, h, show, seats)
    assert r.status_code == 201, r.text
    await _minutes_pass(user, 9.9)  # given up seconds before it runs out
    assert (await client.delete(f"/holds/{r.json()['id']}", headers=h)).status_code == 204

    r = await hold(client, h, show, seats[:1])
    assert r.status_code == 429, r.text
    assert r.json()["error"]["code"] == "RATE_LIMITED"
    assert 14 * 60 < int(r.headers["Retry-After"]) <= 15 * 60
    _, other = await make_user()  # their turn
    r = await hold(client, other, show, seats)
    assert r.status_code == 201, r.text
    await client.delete(f"/holds/{r.json()['id']}", headers=other)

    # Only this show, and only for a quarter of an hour. Then once more, and they wait again.
    org_h, admin_h = published["organizer"], published["admin"]
    venue = await make_venue(client, admin_h, name="Second Hall")
    event_id, [another] = await make_event(client, org_h, venue["id"])
    await publish(client, event_id, org_h, admin_h)
    elsewhere = (await seat_map(client, another["id"]))[0]["seat_id"]
    assert (await hold(client, h, another["id"], [elsewhere])).status_code == 201
    await _minutes_pass(user, 14.9)
    assert (await hold(client, h, show, seats)).status_code == 429
    await _minutes_pass(user, 0.2)
    assert (await hold(client, h, show, seats)).status_code == 201
    await _minutes_pass(user, 10.1)  # it runs out, and only the next request notices
    assert (await hold(client, h, show, seats)).status_code == 429


async def test_changing_seats_makes_nobody_wait(client, make_user, show):
    """Releasing a hold is how a customer picks other seats (US-12)."""
    user, h = await make_user()
    for seat in (await seat_map(client, show))[:8]:
        r = await hold(client, h, show, [seat["seat_id"]])
        assert r.status_code == 201, r.text
        await _minutes_pass(user, 2)
        await client.delete(f"/holds/{r.json()['id']}", headers=h)


async def test_seats_paid_for_or_kept_over_an_hour_ago_make_nobody_wait(client, make_user, show):
    user, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    for seat in seats[:4]:
        r = await hold(client, h, show, [seat])
        assert r.status_code == 201, r.text
        await _minutes_pass(user, 9.9)
        await _set_hold(r.json()["id"], status="CONFIRMED")
    for later in (0, 60, 0, 0):
        r = await hold(client, h, show, seats[4:5])
        assert r.status_code == 201, r.text
        await _minutes_pass(user, 10.1 + later)


async def test_only_one_of_100_concurrent_holds_wins(client, make_user, show, monkeypatch):
    """flows.md section 6: 100 customers, one seat, 50 rounds, exactly one winner each time."""
    monkeypatch.setattr("app.booking.router.HOLDS_PER_MINUTE", 1000)  # 50 holds each
    users = [(await make_user())[1] for _ in range(100)]
    seat = (await seat_map(client, show))[0]["seat_id"]
    for _ in range(50):
        results = await asyncio.gather(*(hold(client, h, show, [seat]) for h in users))
        codes = [r.status_code for r in results]
        assert codes.count(201) == 1, codes
        assert {r.json()["error"]["code"] for r in results if r.status_code != 201} == {
            "SEAT_UNAVAILABLE"
        }
        winner = codes.index(201)
        r = await client.delete(f"/holds/{results[winner].json()['id']}", headers=users[winner])
        assert r.status_code == 204


async def test_seat_status_is_one_letter_per_seat_in_seat_map_order(
    client, make_user, published, monkeypatch
):
    from tests.test_catalog import make_event, make_venue

    show = published["show_id"]
    _, h = await make_user()
    seats = await seat_map(client, show)
    assert (await hold(client, h, show, [seats[3]["seat_id"]])).status_code == 201

    r = await client.get(f"/shows/{show}/seats/status")
    assert r.status_code == 200
    assert set(r.json()) == {"as_of", "status"}
    assert r.json()["status"] == "AAAHAAAAA"
    assert r.json()["status"] == "".join(s[0] for s in await statuses(client, show))
    venue = await make_venue(client, published["admin"], name="Small Hall")
    _, [draft] = await make_event(client, published["organizer"], venue["id"])
    assert (await client.get(f"/shows/{draft['id']}/seats/status")).status_code == 404

    monkeypatch.setattr(settings, "cache_ttl_seconds", 2)
    r = await client.get(f"/shows/{show}/seats/status")
    assert r.headers["cache-control"] == "public, max-age=2"  # browsers ask again after that
