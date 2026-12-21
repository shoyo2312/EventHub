"""Background jobs, run as their own process: `uv run python -m app.worker`.

Every job uses conditional UPDATEs or SKIP LOCKED, so running several workers at once is safe.
"""

import asyncio
import logging
from pathlib import Path

from prometheus_client import start_http_server
from sentry_sdk.crons import monitor
from sqlalchemy import func, select, text

from app import observability
from app.admin.router import FLAGGED_ORDERS, FLAGGED_PAYMENTS
from app.booking.router import EXPIRE_BATCH, expire_holds
from app.db import SessionLocal
from app.models import Order, Outbox, PaymentEvent
from app.payments.router import reconcile_payments, sweep_transfers
from app.ticketing.router import HANDLERS, process_outbox

TICK_SECONDS = 2
EMAIL_EVENTS = [t for t in HANDLERS if t != "OrderPaid"]  # every other handler sends an email
# Emails sent at once; each holds a DB connection while it is sent. Resend accepts 10 emails a
# second for the whole account and each takes a few hundred ms, so 4 stay under it; an email
# over the limit fails and the outbox retries it.
EMAIL_SENDERS = 4
ALIVE_FILE = Path("/tmp/worker-alive")  # touched after every successful run
METRICS_PORT = 9100  # reached by Alloy inside the cluster only
# The same checks the load test runs: the Dockerfile copies this one file into the image.
CHECKS = text((Path(__file__).resolve().parents[1] / "ops/load/check.sql").read_text())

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
    """Takes milliseconds per order, so a burst of payments is finished in one run. With the
    default of 100 orders, everyone after them waited out a pause of TICK_SECONDS each time."""
    return await process_outbox(max_events=1000, event_types=["OrderPaid"])


async def send_emails() -> int:
    """Runs in several loops at once: SKIP LOCKED gives each its own events."""
    return await process_outbox(event_types=EMAIL_EVENTS)


def _count(model, *where):
    return select(func.count()).select_from(model).where(*where).scalar_subquery()


_ATTENTION = select(
    _count(Outbox, Outbox.processed_at.is_(None), Outbox.failed_at.is_(None)).label(
        "outbox_pending"
    ),
    _count(Outbox, Outbox.failed_at.is_not(None)).label("outbox_failed"),
    _count(Order, Order.status.in_(FLAGGED_ORDERS)).label("orders_flagged"),
    _count(
        PaymentEvent, PaymentEvent.outcome.in_(FLAGGED_PAYMENTS), PaymentEvent.resolved_at.is_(None)
    ).label("payments_flagged"),
)


# Each check as last measured: a problem not fixed yet is logged once, not every minute, which would
# use up Sentry's monthly quota in days. A restarted worker logs it again.
_reported: dict[str, int] = {}


async def measure() -> int:
    """Sets the gauges the dashboards and alerts read. Wrong sales data is also logged as an error,
    so Sentry raises the alert without Grafana (roadmap 5.5)."""
    async with SessionLocal() as session:
        counts = (await session.execute(_ATTENTION)).mappings().one()
        checks = (await session.execute(CHECKS)).all()
    for name, value in counts.items():
        observability.ATTENTION[name].set(value)
    for problem, value in checks:
        observability.INVARIANTS.labels(problem).set(value)
        # Each event given up on logged its own error, and stopping the sale sends no email.
        if problem != "outbox events given up on" and value > _reported.get(problem, 0):
            log.error("check.sql: %d %s. Stop the sale: roadmap D.5", value, problem)
        _reported[problem] = value
    return 0


# A worker that died or hangs cannot report it: Sentry raises an alert after three check-ins in a
# row are missing or failed (roadmap 5.3). The free plan has one monitor; reconciliation matters
# most. Without SENTRY_DSN nothing is sent.
_HEARTBEAT = monitor(
    monitor_slug="reconcile-payments",
    monitor_config={
        "schedule": {"type": "interval", "value": 1, "unit": "minute"},
        "checkin_margin": 3,  # minutes
        "max_runtime": 5,
        "failure_issue_threshold": 3,
    },
)

# (job, seconds between runs)
JOBS = [
    # US-24: tickets a few seconds after payment, however slow the mail server is
    (issue_tickets, TICK_SECONDS),
    *[(send_emails, TICK_SECONDS)] * EMAIL_SENDERS,
    (release_expired_holds, 10),  # US-13: seats back within 60 seconds of expiry
    (_HEARTBEAT(reconcile_payments), 60),  # US-23: every minute
    (sweep_transfers, 600),  # US-22: late transfers whose webhook was lost
    (measure, 60),  # dashboards and alerts (roadmap 5.4)
]


async def run_every(job, every: float) -> None:
    """Runs one job forever. Each job has its own loop, so a slow one cannot delay the others."""
    while True:
        try:
            if n := await job():
                log.info("%s: %d", job.__name__, n)
            # compose.prod.yml calls the worker unhealthy when this file gets old. One tiny syscall.
            ALIVE_FILE.touch()  # noqa: ASYNC240
            observability.JOB_LAST_SUCCESS.labels(job.__name__).set_to_current_time()
        except Exception:
            # A database or SePay blip must not kill the loop; the next run retries.
            log.exception("%s failed", job.__name__)
        await asyncio.sleep(every)


async def main() -> None:
    await asyncio.gather(*(run_every(job, every) for job, every in JOBS))


if __name__ == "__main__":
    observability.configure()
    start_http_server(METRICS_PORT)
    asyncio.run(main())
