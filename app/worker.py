"""Background jobs, run as their own process: `uv run python -m app.worker`.

Every job uses conditional UPDATEs or SKIP LOCKED, so running several workers at once is safe.
"""

import asyncio
import logging

from app.booking.router import EXPIRE_BATCH, expire_holds
from app.db import SessionLocal
from app.payments.router import reconcile_payments, sweep_transfers
from app.ticketing.router import process_outbox

TICK_SECONDS = 2
OUTBOX_WORKERS = 10  # emails sent at once; each holds a DB connection while it is sent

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


async def drain_outbox() -> int:
    """Several process_outbox runs at once: SKIP LOCKED gives each its own events."""
    return sum(await asyncio.gather(*(process_outbox(10) for _ in range(OUTBOX_WORKERS))))


# (job, seconds between runs)
JOBS = [
    (drain_outbox, TICK_SECONDS),  # US-24: tickets a few seconds after payment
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
        except Exception:
            # A database or SePay blip must not kill the loop; the next run retries.
            log.exception("%s failed", job.__name__)
        await asyncio.sleep(every)


async def main() -> None:
    await asyncio.gather(*(run_every(job, every) for job, every in JOBS))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    asyncio.run(main())
