"""Background jobs, run as their own process: `uv run python -m app.worker`.

Every job uses conditional writes or SKIP LOCKED, so running several workers at once is safe.
"""

import asyncio
import faulthandler
import logging
import shutil
from collections import Counter
from datetime import timedelta
from pathlib import Path

import httpx
from prometheus_client import start_http_server
from sentry_sdk.crons import monitor
from sqlalchemy import delete, exists, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app import observability
from app.admin.router import FLAGGED_ORDERS, FLAGGED_PAYMENTS
from app.booking.router import EXPIRE_BATCH, expire_holds
from app.config import settings
from app.db import SessionLocal, redis_client
from app.models import Order, Outbox, PasswordResetToken, PaymentEvent
from app.payments.router import reconcile_payments, sweep_transfers
from app.ticketing.router import HANDLERS, process_outbox

TICK_SECONDS = 2
EMAIL_EVENTS = [t for t in HANDLERS if t != "OrderPaid"]  # every other handler sends an email
# Emails sent at once. Resend accepts 10 emails a second for the whole account and each takes a few
# hundred ms, so 4 stay under it; an email over the limit fails and the outbox retries it.
EMAIL_SENDERS = 4
KEEP_ROWS = timedelta(days=90)  # see delete_old_rows
ALIVE_FILE = Path("/tmp/worker-alive")  # touched after every successful run
BLOCKED_SECONDS = 60  # see _end_if_blocked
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


async def delete_old_rows() -> int:
    """Outbox events long processed, and password reset links long expired. Every order adds two
    events or more, and once processed they are only read in the admin's order detail. One statement
    is enough: 1.3 million took half a second, of the 10 allowed."""
    deleted = 0
    async with SessionLocal() as session:
        for table, done_at in (
            (Outbox, Outbox.processed_at),
            (PasswordResetToken, PasswordResetToken.expires_at),
        ):
            old = delete(table).where(done_at < func.now() - KEEP_ROWS)
            result = await session.execute(old.execution_options(synchronize_session=False))
            deleted += result.rowcount
        await session.commit()
    return deleted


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


# What fills up or stops without a sound, until sales stop too: how many measurements in a row each
# has been true. One may be a blip, so the tenth is reported. Then one a day, for as long as it is
# true: a refund that was forgotten must not hide those that come after it.
_lasting: Counter[str] = Counter()
LASTING = 10
A_DAY = 24 * 60  # measurements, one a minute

# The last try to send a file to the backup, against the last one that worked.
_BACKUP_FAILS = text(
    "SELECT last_failed_time > coalesce(last_archived_time, '-infinity') FROM pg_stat_archiver"
)


# PostgreSQL keeps the history file of its last backup until the next one ends. One is made every
# night. Without archiving there is no backup to wait for, as in development.
_BACKUP_IS_OLD = text("""
    SELECT current_setting('archive_mode') = 'on'
       AND coalesce(max(modification), '-infinity') < now() - interval '26 hours'
    FROM pg_ls_waldir() WHERE name LIKE '%.backup'
""")


# SePay sends a message about each transfer. One that no message told of is found in SePay's list
# minutes later, and stored as the list has it. The last three all found there: messages do not
# arrive. Counting refused messages would let anyone raise this alarm, by sending bad ones.
_NO_MESSAGES = text("""
    SELECT count(*) = 3 AND bool_and(payload ? 'amount_in') FROM (
        SELECT payload FROM payment_events WHERE received_at > now() - interval '1 day'
        ORDER BY received_at DESC LIMIT 3
    ) AS latest
""")


# Only an admin can close these, and the customer waits for the money.
_MONEY_WAITS = select(
    or_(
        exists().where(
            Order.status.in_(FLAGGED_ORDERS), Order.updated_at < func.now() - timedelta(days=1)
        ),
        exists().where(
            PaymentEvent.outcome.in_(FLAGGED_PAYMENTS),
            PaymentEvent.resolved_at.is_(None),
            PaymentEvent.received_at < func.now() - timedelta(days=1),
        ),
    )
)


# How long, not how many: thousands wait for some minutes in every large sale. The worker gives up
# on one after four hours, so this has told of it by then.
_OUTBOX_WAITS = select(
    exists().where(
        Outbox.processed_at.is_(None),
        Outbox.failed_at.is_(None),
        Outbox.created_at < func.now() - timedelta(hours=1),
    )
)


async def _website_is_down() -> bool:
    """The check from outside (roadmap 5.3) asks the API, which goes on without the website."""
    if settings.app_env != "production":
        return False  # no nginx there
    try:
        async with httpx.AsyncClient(timeout=5) as http:
            return (await http.get("http://nginx/")).status_code != 200
    except httpx.HTTPError:
        return True


async def _running_out(session: AsyncSession) -> dict[str, bool]:
    disk = shutil.disk_usage("/")  # the server's own disk, from inside a container too
    memory = await redis_client.info("memory")
    limit = memory["maxmemory"]  # 0 without one, as in development
    return {
        "PostgreSQL cannot send its changes to the backup: roadmap 4.8": bool(
            await session.scalar(_BACKUP_FAILS)
        ),
        "The last backup is more than 26 hours old: roadmap 4.8": bool(
            await session.scalar(_BACKUP_IS_OLD)
        ),
        "Less than 20% of the server's disk is free: roadmap 5.5": disk.free < 0.2 * disk.total,
        "The website does not open: roadmap D.11": await _website_is_down(),
        "The messages of SePay do not arrive: roadmap D.7": bool(
            await session.scalar(_NO_MESSAGES)
        ),
        "Money has waited for an admin for over a day: roadmap 5.5": await session.scalar(
            _MONEY_WAITS
        ),
        "A ticket or an email has waited for over an hour: roadmap D.4": await session.scalar(
            _OUTBOX_WAITS
        ),
        "Redis is over 70% full: roadmap D.8": 0 < 0.7 * limit < memory["used_memory"],
    }


async def measure() -> int:
    """Sets the gauges the dashboards and alerts read. Wrong sales data, and what is running out,
    is also logged as an error, so Sentry raises the alert without Grafana (roadmap 5.5)."""
    async with SessionLocal() as session:
        counts = (await session.execute(_ATTENTION)).mappings().one()
        checks = (await session.execute(CHECKS)).all()
    for name, value in counts.items():
        observability.ATTENTION[name].set(value)
    for problem, value in checks:
        observability.INVARIANTS.labels(problem).set(value)
        # Each event given up on logged its own error, and stopping the sale sends no email.
        if problem != "outbox events given up on" and value > _reported.get(problem, 0):
            message = "check.sql: %d %s. Stop the sale: roadmap D.5"
            observability.alert(log, message, value, problem)
        _reported[problem] = value
    # Last, because it fails without Redis, and the sale to stop goes on without Redis.
    async with SessionLocal() as session:
        running_out = await _running_out(session)
    for problem, lasts in running_out.items():
        _lasting[problem] = _lasting[problem] + 1 if lasts else 0
        if _lasting[problem] % A_DAY == LASTING:
            observability.alert(log, problem)
    return 0


# A worker that died or hangs cannot report it: Sentry raises an alert after two check-ins in a row
# are missing or failed. That is 3 to 5 minutes after it stopped, and the email took 4 more on
# staging (roadmap 5.3). The free plan has one monitor; reconciliation matters most. Without
# SENTRY_DSN nothing is sent.
_HEARTBEAT = monitor(
    monitor_slug="reconcile-payments",
    monitor_config={
        "schedule": {"type": "interval", "value": 1, "unit": "minute"},
        "checkin_margin": 2,  # minutes
        "max_runtime": 5,
        "failure_issue_threshold": 2,
    },
)

# (job, seconds between runs, and how long one may take where that is more than five minutes)
JOBS = [
    # US-24: tickets a few seconds after payment, however slow the mail server is
    (issue_tickets, TICK_SECONDS),
    # 100 emails a run, and a mail server that does not answer costs 10 seconds each
    *[(send_emails, TICK_SECONDS, 3600)] * EMAIL_SENDERS,
    (release_expired_holds, 10),  # US-13: seats back within 60 seconds of expiry
    (_HEARTBEAT(reconcile_payments), 60),  # US-23: every minute
    # US-22: late transfers whose webhook was lost; days of them after an outage of SePay's
    (sweep_transfers, 600, 3600),
    (measure, 60),  # dashboards and alerts (roadmap 5.4)
    (delete_old_rows, 24 * 3600),
]


async def run_every(job, every: float, limit: float = 300) -> None:
    """Runs one job forever. Each job has its own loop, so a slow one cannot delay the others. A
    run longer than `limit` seconds hangs, on a server that never answers for example: it is given
    up on, which is logged as an error, and the next one starts afresh."""
    while True:
        try:
            async with asyncio.timeout(limit):
                n = await job()
            if n:
                log.info("%s: %d", job.__name__, n)
            # compose.prod.yml calls the worker unhealthy when this file gets old. One tiny syscall.
            ALIVE_FILE.touch()  # noqa: ASYNC240
            observability.JOB_LAST_SUCCESS.labels(job.__name__).set_to_current_time()
        except Exception:
            # A database or SePay blip must not kill the loop; the next run retries.
            log.exception("%s failed", job.__name__)
        await asyncio.sleep(every)


async def _end_if_blocked() -> None:
    """Whatever blocks the event loop also blocks run_every's timeouts, and Docker restarts only a
    process that ended. So a thread prints where each one stands and ends this process, unless the
    loop comes round to put it off."""
    while True:
        faulthandler.dump_traceback_later(BLOCKED_SECONDS, exit=True)  # replaces the last one
        await asyncio.sleep(BLOCKED_SECONDS / 4)


async def main() -> None:
    await asyncio.gather(_end_if_blocked(), *(run_every(*job) for job in JOBS))


if __name__ == "__main__":
    observability.configure()
    start_http_server(METRICS_PORT)
    asyncio.run(main())
