"""Worker: jobs never wait on each other, and parallel outbox runs never duplicate work."""

import asyncio
import contextlib
import faulthandler
import logging
import shutil
import subprocess
import sys
import threading
import time
import uuid
from collections import Counter
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import func, literal, select, text, update

from app import worker
from app.db import SessionLocal, engine
from app.models import Hold, Order, Outbox, PasswordResetToken, PaymentEvent, Ticket
from app.payments import router as payments
from app.ticketing import router as ticketing
from tests.test_booking import hold, seat_map, statuses
from tests.test_observability import metric
from tests.test_payments import (
    api_row,
    capture_emails,
    checkout,
    db,
    pay,
    sepay_answers,
    webhook,
)


async def test_a_slow_job_does_not_hold_up_the_others():
    runs = []

    async def slow():
        await asyncio.sleep(10)

    async def fast():
        runs.append(1)

    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(
            asyncio.gather(worker.run_every(slow, 0), worker.run_every(fast, 0.01)), 0.2
        )
    assert len(runs) >= 5


async def test_a_failing_job_keeps_running():
    runs = []

    async def broken():
        runs.append(1)
        raise RuntimeError("database blip")

    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(worker.run_every(broken, 0.01), 0.1)
    assert len(runs) >= 3


async def test_a_job_that_hangs_is_given_up_on_and_runs_again():
    """A server that takes a query and never answers it: no error, and before, no later run."""
    runs = []

    async def hangs():
        runs.append(1)
        async with SessionLocal() as session:
            await session.execute(text("SELECT pg_sleep(60)"))

    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(worker.run_every(hangs, 0, 0.05), 1)
    assert len(runs) >= 3
    assert engine.pool.checkedout() == 0  # or a few hung runs would leave none for the others


def test_a_blocked_event_loop_ends_the_worker():
    """No timeout can fire then. Docker restarts a process that ended, never an unhealthy one."""
    code = """
import asyncio, time
from app import worker

async def job():
    await asyncio.sleep(2)  # waiting blocks nothing
    print("waited", flush=True)
    time.sleep(60)

worker.BLOCKED_SECONDS = 1
worker.JOBS = [(job, 1)]
asyncio.run(worker.main())
"""
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
    assert (r.returncode, r.stdout) == (1, "waited\n"), r.stderr
    assert "in job" in r.stderr  # says what blocked it


async def test_parallel_outbox_runs_issue_and_email_each_order_once(
    client, make_user, show, monkeypatch
):
    sent = capture_emails(monkeypatch)
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    for seat in seats[:4]:
        _, h = await make_user()
        await pay(client, await checkout(client, h, show, [seat]))

    senders = 3
    runs = await asyncio.gather(
        worker.issue_tickets(), *(worker.send_emails() for _ in range(senders))
    )
    # the emails of the tickets issued above
    runs += await asyncio.gather(*(worker.send_emails() for _ in range(senders)))
    assert sum(runs) == 8  # 4 OrderPaid, then 4 TicketsIssued
    assert await db(select(func.count()).select_from(Ticket)) == 4
    assert len(sent) == 4
    assert len({to for to, *_ in sent}) == 4  # one email per customer


async def test_an_email_whose_worker_died_while_sending_is_sent_again(
    client, make_user, show, monkeypatch
):
    _, h = await make_user()
    seat = (await seat_map(client, show))[0]["seat_id"]
    await pay(client, await checkout(client, h, show, [seat]))
    await worker.issue_tickets()
    keys, sending, answer = [], threading.Event(), threading.Event()

    def no_answer_yet(*args, idempotency_key):
        keys.append(idempotency_key)
        sending.set()
        answer.wait(10)

    monkeypatch.setattr(ticketing, "send_email", no_answer_yet)
    dies = asyncio.create_task(worker.send_emails())
    try:
        assert await asyncio.to_thread(sending.wait, 5)
        assert await worker.send_emails() == 0  # no other sender takes it meanwhile
        dies.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await dies
    finally:
        answer.set()

    async with SessionLocal() as session:
        email = await session.scalar(select(Outbox).where(Outbox.event_type == "TicketsIssued"))
        assert email.processed_at is None
        assert email.next_attempt_at < datetime.now(UTC) + timedelta(minutes=10)
        email.next_attempt_at = datetime.now(UTC)  # those minutes later
        await session.commit()
    assert await worker.send_emails() == 1
    assert len(keys) == 2 and len(set(keys)) == 1  # Resend drops the copy


async def test_a_burst_of_payments_gets_tickets_in_one_run(client, monkeypatch):
    """After a run the worker pauses, so whatever a run leaves behind waits for the next one."""

    async def issue(session, event):
        pass

    monkeypatch.setitem(ticketing.HANDLERS, "OrderPaid", issue)
    async with SessionLocal() as session:
        session.add_all(
            Outbox(event_type="OrderPaid", aggregate_id=uuid.uuid4(), payload={})
            for _ in range(250)
        )
        await session.commit()
    assert await worker.issue_tickets() == 250


async def test_slow_mail_server_does_not_keep_seats_off_sale(client, make_user, show, monkeypatch):
    """Twelve emails are queued, more than there are senders, and each takes a second to send.
    Seats of an expired hold go back on sale, and a new payment gets its tickets, at once."""
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    _, h = await make_user()
    earlier = await checkout(client, h, show, seats[:1])
    await pay(client, earlier)
    async with SessionLocal() as session:
        await session.execute(update(Outbox).values(processed_at=func.now()))
        session.add_all(
            Outbox(
                event_type="TicketsIssued",
                aggregate_id=uuid.UUID(earlier["id"]),
                payload={"order_id": earlier["id"]},
                next_attempt_at=datetime.now(UTC) - timedelta(minutes=1),
            )
            for _ in range(12)
        )
        await session.commit()
    _, other = await make_user()
    expired = (await hold(client, other, show, seats[1:2])).json()["id"]
    async with SessionLocal() as session:
        past = datetime.now(UTC) - timedelta(seconds=1)
        await session.execute(update(Hold).where(Hold.id == expired).values(expires_at=past))
        await session.commit()
    _, buyer = await make_user()
    paid = await checkout(client, buyer, show, seats[2:3])
    await pay(client, paid)
    monkeypatch.setattr(ticketing, "send_email", lambda *args, **kwargs: time.sleep(1))

    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(worker.main(), 0.8)
    faulthandler.cancel_dump_traceback_later()  # or it ends the tests: see _end_if_blocked
    assert (await statuses(client, show))[1] == "AVAILABLE"
    tickets = select(func.count()).where(Ticket.order_id == uuid.UUID(paid["id"]))
    assert await db(tickets) == 1


async def test_events_are_deleted_90_days_after_they_were_processed():
    """Or the table grows for good. One that still waits, or that the worker gave up on and an admin
    has to look at, stays however old it is."""

    def ago(days: int) -> datetime:
        return datetime.now(UTC) - timedelta(days=days)

    events = {
        "processed 91 days ago": {"processed_at": ago(91)},
        "processed 89 days ago": {"processed_at": ago(89)},
        "given up on": {"failed_at": ago(200)},
        "waiting": {},
    }
    async with SessionLocal() as session:
        session.add_all(
            Outbox(event_type=e, aggregate_id=uuid.uuid4(), payload={}, created_at=ago(200), **at)
            for e, at in events.items()
        )
        await session.commit()

    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(worker.main(), 0.8)
    faulthandler.cancel_dump_traceback_later()  # or it ends the tests: see _end_if_blocked
    async with SessionLocal() as session:
        left = set(await session.scalars(select(Outbox.event_type)))
    assert left == events.keys() - {"processed 91 days ago"}


async def test_password_reset_links_are_deleted_90_days_after_they_expired(make_user):
    user, _ = await make_user()

    def link(name: str, days: int) -> PasswordResetToken:
        expired = datetime.now(UTC) - timedelta(days=days)
        return PasswordResetToken(user_id=user.id, token_hash=name, expires_at=expired)

    async with SessionLocal() as session:
        session.add_all([link("old", 91), link("recent", 89), link("valid", -1)])
        await session.commit()
    assert await worker.delete_old_rows() == 1
    async with SessionLocal() as session:
        left = set(await session.scalars(select(PasswordResetToken.token_hash)))
    assert left == {"recent", "valid"}


async def test_only_a_successful_run_marks_the_worker_alive(tmp_path, monkeypatch):
    """Docker reads the age of this file to tell whether the worker is still running."""
    alive = tmp_path / "worker-alive"
    monkeypatch.setattr(worker, "ALIVE_FILE", alive)

    async def broken():
        raise RuntimeError("database blip")

    async def fine():
        return 0

    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(worker.run_every(broken, 0.01), 0.05)
    assert not alive.exists()
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(worker.run_every(fine, 0.01), 0.05)
    assert alive.exists()
    assert metric("worker_job_last_success_timestamp_seconds", job="fine") > time.time() - 60
    assert metric("worker_job_last_success_timestamp_seconds", job="broken") == 0


async def test_worker_measures_what_needs_attention(client):
    assert (await webhook(client, 50_000, "no order reference")).status_code == 200  # UNMATCHED
    async with SessionLocal() as session:
        session.add(
            Outbox(event_type="X", aggregate_id=uuid.uuid4(), payload={}, failed_at=func.now())
        )
        await session.commit()

    await worker.measure()

    assert metric("outbox_failed") == 1
    assert metric("payments_flagged") == 1
    assert metric("orders_flagged") == 0
    assert metric("sales_invariant_violations", check="outbox events given up on") == 1
    assert metric("sales_invariant_violations", check="seats with two tickets") == 0


async def test_what_runs_out_is_reported_once_it_has_lasted_ten_minutes(monkeypatch, caplog):
    """A full disk stops PostgreSQL, and nobody was told that it was filling up."""
    monkeypatch.setattr(worker, "_lasting", Counter())
    caplog.set_level(logging.ERROR, logger="eventhub.worker")
    disk = shutil.disk_usage("/")
    free = {"of": 5}
    monkeypatch.setattr(
        worker.shutil, "disk_usage", lambda _: disk._replace(free=disk.total // free["of"] - 1)
    )

    async def measure(times):
        for _ in range(times):
            await worker.measure()
        return [r.getMessage() for r in caplog.records if r.name == "eventhub.worker"]

    assert await measure(9) == []
    full = "Less than 20% of the server's disk is free: roadmap 5.5"
    assert await measure(3) == [full]
    free["of"] = 2  # someone made room, and it fills up again
    assert await measure(1) == [full]
    free["of"] = 5
    assert await measure(10) == [full, full]
    monkeypatch.setattr(worker, "A_DAY", 15)
    assert await measure(14) == [full, full]
    assert await measure(1) == [full, full, full]  # still full a day later


async def test_a_backup_that_fails_and_a_redis_that_fills_up_are_seen(client, monkeypatch):
    now = datetime.now(UTC)
    hour_ago = now - timedelta(hours=1)

    async def seen(archived=None, failed=None) -> list[bool]:
        async with SessionLocal() as session:
            # A temporary table is found before the system's own of that name.
            await session.execute(
                text(
                    "CREATE TEMP TABLE pg_stat_archiver ON COMMIT DROP AS SELECT"
                    " CAST(:archived AS timestamptz) AS last_archived_time,"
                    " CAST(:failed AS timestamptz) AS last_failed_time"
                ),
                {"archived": archived, "failed": failed},
            )
            backup, *_, redis = (await worker._running_out(session)).values()
            return [backup, redis]

    assert await seen() == [False, False]  # no backup set up, as in development
    assert await seen(archived=hour_ago) == [False, False]  # a quiet hour
    assert await seen(archived=now, failed=hour_ago) == [False, False]
    assert await seen(archived=hour_ago, failed=now) == [True, False]
    assert await seen(failed=now) == [True, False]  # never worked, such as a wrong key

    async def info(_):
        return {"used_memory": 71, "maxmemory": 100}

    monkeypatch.setattr(worker.redis_client, "info", info)
    assert await seen() == [False, True]


async def test_a_website_that_does_not_open_is_noticed(monkeypatch):
    """After the first release with a website every page was a 503, and nothing said so."""

    def answers(answer):
        def handler(request):
            assert str(request.url) == "http://nginx/"
            if isinstance(answer, Exception):
                raise answer
            return httpx.Response(answer)

        real, mock = httpx.AsyncClient, httpx.MockTransport(handler)
        return lambda **kw: real(**kw | {"transport": mock})

    assert await worker._website_is_down() is False  # not asked in development
    monkeypatch.setattr(worker.settings, "app_env", "production")
    for answer, down in ((200, False), (503, True), (httpx.ConnectError("gone"), True)):
        with monkeypatch.context() as m:
            m.setattr(httpx, "AsyncClient", answers(answer))
            assert await worker._website_is_down() is down


async def test_a_backup_that_was_not_made_last_night_is_noticed():
    ask = str(worker._BACKUP_IS_OLD)
    # This server archives nothing: turned around, it answers as one that does.
    archiving = ask.replace("= 'on'", "= 'off'")
    made = "(SELECT now() - interval '%d hours' AS modification, 'x.backup' AS name) AS files"
    cases = {
        ask: False,  # no backup to wait for, as in development
        archiving: True,  # there has never been one
        archiving.replace("pg_ls_waldir()", made % 25): False,
        archiving.replace("pg_ls_waldir()", made % 27): True,
    }
    async with SessionLocal() as session:
        assert [await session.scalar(text(case)) for case in cases] == list(cases.values())


async def test_messages_of_sepay_that_do_not_arrive_are_noticed(client, monkeypatch):
    """With another secret than SePay's every message was refused, and nothing said so. The money
    was found in SePay's list, so the tickets came minutes late instead of seconds."""
    listed = []
    sepay_answers(monkeypatch, {"data": listed})

    async def found(*transfers) -> None:
        listed.extend(api_row("tien nha", 1_000, f"FT{n}") | {"id": f"T{n}"} for n in transfers)
        assert await payments.sweep_transfers() == len(transfers)

    async def noticed() -> bool:
        async with SessionLocal() as session:
            problems = await worker._running_out(session)
        return problems["The messages of SePay do not arrive: roadmap D.7"]

    assert not await noticed()
    await found(1, 2)
    assert not await noticed()  # one or two may only be late
    await found(3)
    assert await noticed()
    assert (await webhook(client, 1_000, "tien nha")).status_code == 200
    assert not await noticed()  # they arrive again
    await found(4, 5, 6)
    assert await noticed()
    async with SessionLocal() as session:
        earlier = PaymentEvent.received_at - timedelta(hours=25)
        await session.execute(update(PaymentEvent).values(received_at=earlier))
        await session.commit()
    assert not await noticed()  # a day without a sale says nothing


async def test_money_and_emails_that_wait_too_long_are_noticed(client, make_user, show):
    """Only the dashboards counted them, and there are no dashboards yet."""

    async def noticed() -> list[bool]:
        async with SessionLocal() as session:
            problems = await worker._running_out(session)
        return [
            problems["Money has waited for an admin for over a day: roadmap 5.5"],
            problems["A ticket or an email has waited for over an hour: roadmap D.4"],
        ]

    async def change(table, **values) -> None:
        async with SessionLocal() as session:
            await session.execute(update(table).values(**values))
            await session.commit()

    now = datetime.now(UTC)
    _, h = await make_user()
    order = await checkout(client, h, show, [(await seat_map(client, show))[0]["seat_id"]])
    await pay(client, order)
    assert (await webhook(client, 1_000, "tien nha")).status_code == 200  # UNMATCHED
    await change(Order, status="NEEDS_REFUND")
    await change(Outbox, processed_at=None, created_at=now - timedelta(minutes=50))
    assert await noticed() == [False, False]  # all of it is recent

    await change(PaymentEvent, received_at=now - timedelta(hours=25))
    assert await noticed() == [True, False]
    await change(PaymentEvent, resolved_at=now)
    assert await noticed() == [False, False]
    await change(Order, updated_at=now - timedelta(hours=25))
    assert await noticed() == [True, False]
    await change(Order, status="REFUNDED", updated_at=now - timedelta(hours=25))
    assert await noticed() == [False, False]

    await change(Outbox, created_at=now - timedelta(minutes=70))
    assert await noticed() == [False, True]
    await change(Outbox, processed_at=now)
    assert await noticed() == [False, False]


async def test_seats_waiting_for_their_tickets_raise_no_alarm(
    client, make_user, show, monkeypatch, caplog
):
    """Seats are sold with the payment, and the worker issues their tickets seconds later. An
    alarm meaning "stop the sale" (roadmap 5.5) must not go off during every sale."""
    monkeypatch.setattr(worker, "_reported", {})
    caplog.set_level(logging.ERROR, logger="eventhub.worker")
    _, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    await pay(client, await checkout(client, h, show, seats[:2]))  # no tickets yet

    await worker.measure()
    assert metric("sales_invariant_violations", check="sold seats without a ticket") == 0

    # As if the worker had skipped them, as it did for an order of a cancelled show.
    async with SessionLocal() as session:
        await session.execute(update(Outbox).values(processed_at=func.now()))
        await session.commit()
    await worker.measure()
    await worker.measure()  # not fixed yet: reported once, or Sentry's monthly quota goes in days

    assert metric("sales_invariant_violations", check="sold seats without a ticket") == 2
    assert [r.getMessage() for r in caplog.records if r.name == "eventhub.worker"] == [
        "check.sql: 2 sold seats without a ticket. Stop the sale: roadmap D.5"
    ]


async def test_wrong_sales_data_is_reported_while_redis_is_down(client, monkeypatch, caplog):
    """Redis holds none of it, and a sale goes on without Redis."""

    async def down(_):
        raise RedisConnectionError("Redis is down")

    monkeypatch.setattr(worker.redis_client, "info", down)
    monkeypatch.setattr(worker, "_reported", {})
    wrong = select(literal("seats sold twice"), literal(3))
    monkeypatch.setattr(worker, "CHECKS", wrong)
    with pytest.raises(RedisConnectionError):  # reported as well, by run_every
        await worker.measure()
    assert metric("sales_invariant_violations", check="seats sold twice") == 3
    assert "check.sql: 3 seats sold twice. Stop the sale: roadmap D.5" in caplog.messages
