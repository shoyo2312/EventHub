"""Worker: jobs never wait on each other, and parallel outbox runs never duplicate work."""

import asyncio
import contextlib

from sqlalchemy import func, select

from app import worker
from app.models import Ticket
from tests.test_booking import seat_map
from tests.test_payments import capture_emails, checkout, db, pay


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


async def test_parallel_outbox_runs_issue_and_email_each_order_once(
    client, make_user, show, monkeypatch
):
    sent = capture_emails(monkeypatch)
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    for seat in seats[:4]:
        _, h = await make_user()
        await pay(client, await checkout(client, h, show, [seat]))

    assert await worker.drain_outbox() == 8  # 4 OrderPaid, then 4 TicketsIssued
    assert await db(select(func.count()).select_from(Ticket)) == 4
    assert len(sent) == 4
    assert len({to for to, *_ in sent}) == 4  # one email per customer
