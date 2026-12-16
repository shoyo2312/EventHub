"""Background jobs, run as their own process: `uv run python -m app.worker`.

Every job uses conditional UPDATEs or SKIP LOCKED, so running several workers at once is safe.
"""

import asyncio
import logging
from pathlib import Path

from app.booking.router import EXPIRE_BATCH, expire_holds
from app.db import SessionLocal
from app.payments.router import reconcile_payments, sweep_transfers
from app.ticketing.router import HANDLERS, process_outbox

TICK_SECONDS = 2
EMAIL_EVENTS = [t for t in HANDLERS if t != "OrderPaid"]  # every other handler sends an email
# Emails sent at once; each holds a DB connection while it is sent. Resend accepts 10 emails a
# second for the whole account and each takes a few hundred ms, so 4 stay under it; an email
# over the limit fails and the outbox retries it.
EMAIL_SENDERS = 4
ALIVE_FILE = Path("/tmp/worker-alive")  # touched after every successful run

log = logging.getLogger("eventhub.worker")


async def release_expired_holds() -> int:
    total = 0
    while True:
        async with SessionLocal() as session:
            n = await expire_holds(session)
            await session.commit()
        total += n
        if n < EXPIRE_BATCH:
            return total


async def issue_tickets() -> int:
    return await process_outbox(event_types=["OrderPaid"])


async def send_emails() -> int:
    """Runs in several loops at once: SKIP LOCKED gives each its own events."""
    return await process_outbox(event_types=EMAIL_EVENTS)


# (job, seconds between runs)
JOBS = [
    # US-24: tickets a few seconds after payment, however slow the mail server is
    (issue_tickets, TICK_SECONDS),
    *[(send_emails, TICK_SECONDS)] * EMAIL_SENDERS,
    (release_expired_holds, 10),  # US-13: seats back within 60 seconds of expiry
    (reconcile_payments, 60),  # US-23: every minute
    (sweep_transfers, 600),  # US-22: late transfers whose webhook was lost
]


async def run_every(job, every: float) -> None:
    """Runs one job forever. Each job has its own loop, so a slow one cannot delay the others."""
    while True:
        try:
            if n := await job():
                log.info("%s: %d", job.__name__, n)
            # Docker restarts the worker when this file gets old. One tiny syscall.
            ALIVE_FILE.touch()  # noqa: ASYNC240
        except Exception:
            # A database or SePay blip must not kill the loop; the next run retries.
            log.exception("%s failed", job.__name__)
        await asyncio.sleep(every)


async def main() -> None:
    await asyncio.gather(*(run_every(job, every) for job, every in JOBS))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    asyncio.run(main())
