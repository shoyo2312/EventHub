"""Logs as one JSON object a line on stdout, each tagged with the request it belongs to, so a
customer's complaint leads to its log lines (roadmap 5.1). Error reports to Sentry (5.2), and
the Prometheus series behind the dashboards (5.4).

Never log emails, names, passwords, tokens, ticket codes or account numbers: IDs are enough.
"""

import json
import logging
import re
import sys
import time
import uuid
from contextvars import ContextVar
from datetime import UTC, datetime

import sentry_sdk
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest
from sentry_sdk.integrations.logging import LoggingIntegration
from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.config import settings

request_id: ContextVar[str | None] = ContextVar("request_id", default=None)
_FIT_FOR_LOG = re.compile(r"[A-Za-z0-9._-]{1,64}")  # what nginx's $request_id looks like
log = logging.getLogger("eventhub.request")

# Every label takes a few values only: a show id or a raw URL as a label would make a series per
# show, and Grafana Cloud's free tier holds 10,000 series.
REQUESTS = Histogram(
    "http_request_seconds",
    "Time to answer, by route template",
    ["method", "route", "status"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)
_METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}  # the rest: "other"
JOB_LAST_SUCCESS = Gauge(
    "worker_job_last_success_timestamp_seconds", "When a job last ran without an error", ["job"]
)
PAYMENTS = Counter("payments_total", "Transfers recorded, by outcome", ["outcome"])
HOLDS = Counter("holds_total", "Hold requests by result", ["result"])  # see _count_hold
# The worker sets these every minute.
ATTENTION = {
    name: Gauge(name, doc)
    for name, doc in (
        ("outbox_pending", "Outbox events not processed yet"),
        ("outbox_failed", "Outbox events given up on"),
        ("orders_flagged", "Orders waiting for an admin: NEEDS_REVIEW or NEEDS_REFUND"),
        ("payments_flagged", "Transfers waiting for an admin"),
    )
}
INVARIANTS = Gauge("sales_invariant_violations", "Rows breaking ops/load/check.sql", ["check"])


def metrics() -> Response:
    """GET /metrics, for Alloy inside the cluster. nginx answers it 404 from outside."""
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", None),
        }
        if record.exc_info:
            out["exception"] = self.formatException(record.exc_info)
        return json.dumps(out, ensure_ascii=False)


def configure() -> None:
    """For the API and the worker. Safe to call twice."""
    if getattr(logging.getLogRecordFactory(), "tags_request", False):
        return
    make_record = logging.getLogRecordFactory()

    def tagged(*args, **kwargs) -> logging.LogRecord:
        # Tagged when created, inside the request; a handler may format it later.
        record = make_record(*args, **kwargs)
        record.request_id = request_id.get()
        return record

    tagged.tags_request = True
    logging.setLogRecordFactory(tagged)
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    for name in ("uvicorn", "uvicorn.error"):  # through the handler above
        logging.getLogger(name).handlers.clear()
        logging.getLogger(name).propagate = True
    # Its lines carry the query string (?email=) and no request ID; RequestMiddleware logs
    # every request instead. httpx logs every URL it calls.
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if settings.sentry_dsn:
        start_sentry()


def alert(logger: logging.Logger, message: str, *args) -> None:
    """Logs an error that someone has to act on now. Each is an issue of its own in Sentry, which
    sends an email for a new issue only."""
    with sentry_sdk.new_scope() as scope:
        scope.fingerprint = [uuid.uuid4().hex]
        logger.error(message, *args)


# The free plan takes 5,000 errors a month. Without PostgreSQL the worker logs 9,500 an hour, and
# every email waiting for a mail server that is away logs 15. Once they are used up, no alert comes
# until the next month, not even for wrong sales data. The log still has every error.
REPEAT_AFTER = 15 * 60  # seconds, in each process
_reported_at: dict[object, float] = {}


def _not_lately(event: dict, _hint: dict) -> dict | None:
    """Drops the report of an error whose like was reported a short while ago: the same kind, from
    the same line of ours, or the same message where there is no exception."""
    like: object = (event.get("logentry") or {}).get("formatted")
    for error in (event.get("exception") or {}).get("values", [])[-1:]:
        frames = (error.get("stacktrace") or {}).get("frames", [])
        ours = [(f.get("filename"), f.get("lineno")) for f in frames if f.get("in_app")]
        like = (error.get("type"), *ours[-1:])
    now = time.monotonic()
    if now - _reported_at.get(like, -REPEAT_AFTER) < REPEAT_AFTER:
        return None
    _reported_at[like] = now
    return event


def start_sentry(**options) -> None:
    """Reports every log line at ERROR or above, with its traceback (roadmap 5.2). Customer
    mistakes (4xx) are not errors, so they never use up the monthly quota."""
    sentry_sdk.init(
        dsn=settings.sentry_dsn,
        environment=settings.sentry_environment,
        release=settings.release,
        traces_sample_rate=settings.sentry_traces_sample_rate,
        # SDK 3 reports log.exception() only if asked, and the worker reports errors that way.
        integrations=[LoggingIntegration(event_level=logging.ERROR)],
        before_send=_not_lately,
        # The defaults send client addresses, request headers, bodies and query strings, SQL
        # parameters and local variables: here passwords, tokens, emails and names.
        data_collection={
            "user_info": False,
            "cookies": {"mode": "off"},
            "http_headers": {"request": {"mode": "off"}},
            "http_bodies": [],
            "url_query_params": {"mode": "off"},
            "database_query_data": False,
            "stack_frame_variables": False,
        },
        **options,
    )


class RequestMiddleware:
    """Takes the X-Request-ID nginx made, or makes one, and returns it. Logs each request with
    its route (without the /api/v1 prefix), never its URL, which can hold a queue token.
    Responses are `no-store` unless they say otherwise. Logs an unhandled error with its
    request ID and answers 500."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        given = dict(scope["headers"]).get(b"x-request-id", b"").decode("latin-1")
        rid = given if _FIT_FOR_LOG.fullmatch(given) else uuid.uuid4().hex
        token = request_id.set(rid)
        sentry_sdk.set_tag("request_id", rid)  # from an error report to its log lines
        started, status, answered = time.perf_counter(), 500, False

        async def send_tagged(message: Message) -> None:
            nonlocal status, answered
            if message["type"] == "http.response.start":
                status, answered = message["status"], True
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = rid
                headers.setdefault("Cache-Control", "no-store")
                headers["X-Content-Type-Options"] = "nosniff"  # JSON is never run as a page
            await send(message)

        try:
            await self.app(scope, receive, send_tagged)
        except Exception:
            log.exception("unhandled error")
            if answered:  # too late for a 500
                return
            body = {
                "error": {
                    "code": "INTERNAL_ERROR",
                    "message": "Something went wrong on our side. Please try again.",
                }
            }
            # By hand, because this answer is made outside CORSMiddleware: without them a browser
            # hides it, and the website sees only a network error.
            cors = {
                "Access-Control-Allow-Origin": "*",
                "Access-Control-Expose-Headers": "X-Request-ID",
            }
            await JSONResponse(body, status_code=500, headers=cors)(scope, receive, send_tagged)
        finally:
            route = getattr(scope.get("route"), "path", None) or "(no route)"
            seconds = time.perf_counter() - started
            method = scope["method"] if scope["method"] in _METHODS else "other"
            REQUESTS.labels(method, route, status).observe(seconds)
            log.info("%s %s %d %.0fms", scope["method"], route, status, seconds * 1000)
            request_id.reset(token)
