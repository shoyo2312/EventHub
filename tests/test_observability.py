"""Structured logs and request IDs (roadmap 5.1)."""

import json
import logging
import re
import uuid

import pytest
import sentry_sdk
from httpx import ASGITransport, AsyncClient
from sentry_sdk.transport import Transport

from app import mailer, observability
from app.catalog import router as catalog_router
from app.mailer import Email
from app.main import app


def _requests(caplog) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == "eventhub.request"]


async def test_request_id_is_in_the_response_and_the_log(client, caplog):
    caplog.set_level(logging.INFO)
    r = await client.get("/shows", headers={"X-Request-ID": "nginx-abc.123"})
    assert r.headers["x-request-id"] == "nginx-abc.123"  # the one nginx logged
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["x-content-type-options"] == "nosniff"
    [line] = _requests(caplog)
    assert line.request_id == "nginx-abc.123"
    assert line.getMessage().startswith("GET /shows 200 ")

    out = json.loads(observability.JsonFormatter().format(line))
    assert out["request_id"] == "nginx-abc.123" and out["level"] == "INFO"
    assert out["logger"] == "eventhub.request" and out["time"].endswith("+00:00")

    # Without one, or with one not fit for a log line, the API makes its own.
    for given in ({}, {"X-Request-ID": "x" * 200}, {"X-Request-ID": "a\nb"}):
        r = await client.get("/shows", headers=given)
        assert len(r.headers["x-request-id"]) == 32, given


async def test_logs_name_the_route_not_the_tokens_in_its_url(client, caplog):
    caplog.set_level(logging.INFO)
    await client.get("/queue/secret-queue-token")
    await client.get("/admin/users", params={"email": "someone@example.com"})
    messages = " ".join(r.getMessage() for r in _requests(caplog))
    assert "GET /queue/{queue_token} " in messages
    assert "secret-queue-token" not in messages and "someone@" not in messages


async def test_a_500_is_logged_with_its_request_id(make_user, monkeypatch, caplog):
    async def broken(*args):
        raise RuntimeError("database exploded")

    monkeypatch.setattr(catalog_router, "venues_out", broken)
    _, org_h = await make_user("organizer")
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test/api/v1") as client:
        r = await client.get("/venues", headers=org_h | {"X-Request-ID": "req-500"})
    assert (r.status_code, r.json()["error"]["code"]) == (500, "INTERNAL_ERROR")
    assert "exploded" not in r.text
    assert r.headers["x-request-id"] == "req-500"
    # Without these two a browser hides the answer, and the website sees only a network error.
    assert r.headers["access-control-allow-origin"] == "*"
    assert r.headers["access-control-expose-headers"] == "X-Request-ID"
    [error] = [rec for rec in caplog.records if rec.exc_info]
    assert error.request_id == "req-500"
    assert "exploded" in json.loads(observability.JsonFormatter().format(error))["exception"]


def test_email_bodies_are_logged_only_in_development(monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    mail = Email(subject="Đặt lại mật khẩu", html="", text="token=SECRET")
    monkeypatch.setattr(mailer.settings, "app_env", "production")
    mailer.send_email("customer@example.com", mail)
    assert "SECRET" not in caplog.text and "customer@" not in caplog.text
    monkeypatch.setattr(mailer.settings, "app_env", "development")
    mailer.send_email("customer@example.com", mail)
    assert "SECRET" in caplog.text


# ---------- Sentry (roadmap 5.2) ----------


class _Captured(Transport):
    """Keeps the events Sentry would send."""

    def __init__(self, options=None):
        super().__init__(options)
        self.events, self.check_ins = [], []

    def capture_envelope(self, envelope):
        self.events += [i.payload.json for i in envelope.items if i.type == "event"]
        self.check_ins += [i.payload.json for i in envelope.items if i.type == "check_in"]


@pytest.fixture
def sentry_transport(monkeypatch):
    monkeypatch.setattr(observability.settings, "sentry_dsn", "http://key@127.0.0.1:9/1")
    transport = _Captured()
    monkeypatch.setattr(observability, "_reported_at", {})
    observability.start_sentry(transport=transport)
    yield transport
    sentry_sdk.init()  # no DSN: nothing is sent again


@pytest.fixture
def sentry(sentry_transport):
    return sentry_transport.events


def test_logged_errors_reach_sentry_without_local_values(sentry):
    secret = "hunter" + "2" * 3  # a local variable, as a password or a token would be
    try:
        raise RuntimeError("job exploded")
    except RuntimeError:
        logging.getLogger("eventhub.worker").exception("job failed")  # how the worker reports
    sentry_sdk.flush()
    [event] = sentry
    assert event["exception"]["values"][-1]["value"] == "job exploded"
    assert secret not in json.dumps(event)


async def test_a_500_reaches_sentry_without_customer_data(sentry, make_user, monkeypatch):
    async def broken(*args):
        raise RuntimeError("database exploded")

    monkeypatch.setattr(catalog_router, "venues_out", broken)
    _, org_h = await make_user("organizer")
    # Built here, so the source lines Sentry sends with each frame do not hold them.
    ip, email = ".".join(["203", "0", "113", "9"]), "@".join(["someone", "example.com"])
    transport = ASGITransport(app=app, raise_app_exceptions=False, client=(ip, 1))
    async with AsyncClient(transport=transport, base_url="http://test/api/v1") as client:
        r = await client.get(
            "/venues",
            params={"email": email},
            headers=org_h | {"X-Request-ID": "req-sentry"},
        )
    assert r.status_code == 500
    sentry_sdk.flush()
    [event] = sentry
    assert event["tags"]["request_id"] == "req-sentry"  # leads to the log lines
    assert event["release"] == observability.settings.release
    sent = json.dumps(event)
    token = org_h["Authorization"].removeprefix("Bearer ")
    for private in (ip, email, token):
        assert private not in sent, private


async def test_every_new_admin_is_an_alert_of_its_own(sentry, client, make_user):
    """Sentry mails about a new issue, not about one more event in an old one."""
    _, admin_h = await make_user("admin")
    users = [(await make_user())[0] for _ in range(2)]
    for role in ("organizer", "admin"):
        for user in users:
            r = await client.patch(f"/admin/users/{user.id}", json={"role": role}, headers=admin_h)
            assert r.status_code == 200
    sentry_sdk.flush()
    assert len(sentry) == 2  # none for an organizer
    assert len({tuple(e["fingerprint"]) for e in sentry}) == 2
    for event, user in zip(sentry, users, strict=True):
        assert str(user.id) in json.dumps(event) and user.email not in json.dumps(event)


def test_an_outage_does_not_use_up_a_months_reports(sentry, monkeypatch):
    """The free plan takes 5,000, and without PostgreSQL the worker logs 9,500 an hour."""
    log = logging.getLogger("eventhub.worker")

    def fails(error):
        try:
            raise error
        except Exception:
            log.exception("job failed")

    for _ in range(20):
        fails(OSError("PostgreSQL is away"))
    fails(KeyError("a bug meanwhile"))  # is an alert of its own
    for problem in ("sold seats without a ticket", "seats sold twice"):  # and so is each of these
        log.error("check.sql: %d %s", 1, problem)
    monkeypatch.setattr(observability, "REPEAT_AFTER", 0)  # later: still away
    fails(OSError("PostgreSQL is away"))
    sentry_sdk.flush()
    kinds = [e["exception"]["values"][-1]["type"] for e in sentry if "exception" in e]
    assert kinds == ["OSError", "KeyError", "OSError"]
    assert len(sentry) == 5


async def test_customer_mistakes_are_not_sent(sentry, client):
    assert (await client.get(f"/shows/{uuid.uuid4()}/seats")).status_code == 404
    assert (await client.post("/auth/token", json={})).status_code == 422
    sentry_sdk.flush()
    assert sentry == []


async def test_reconciliation_checks_in_with_sentry_every_run(sentry_transport):
    # A worker that died or hangs cannot report it: Sentry notices the missing check-ins.
    from app import worker

    [job] = [job for job, *_ in worker.JOBS if job.__name__ == "reconcile_payments"]
    await job()
    sentry_sdk.flush()
    assert [(c["monitor_slug"], c["status"]) for c in sentry_transport.check_ins] == [
        ("reconcile-payments", "in_progress"),
        ("reconcile-payments", "ok"),
    ]
    # Creates the monitor on the first check-in, so nothing is set up by hand in Sentry.
    config = sentry_transport.check_ins[0]["monitor_config"]
    assert config["schedule"]["value"] == 1
    # Sentry records each miss `checkin_margin` minutes late, so it notices a worker that stopped
    # this many minutes later at most. Its email took 4 more on staging; roadmap 5.3 allows 10.
    noticed = config["failure_issue_threshold"] * config["checkin_margin"] + 1
    assert noticed + 4 <= 10


def metric(name: str, **labels) -> float:
    from prometheus_client import REGISTRY

    return REGISTRY.get_sample_value(name, labels) or 0.0


async def test_metrics_use_route_templates(client, show):
    assert (await client.get(f"/shows/{show}/seats")).status_code == 200
    r = await client.get("http://test/metrics")  # outside /api/v1, and nginx answers it 404
    assert r.status_code == 200
    assert 'route="/shows/{show_id}/seats"' in r.text
    # A show id in a label would make one series per show.
    assert not re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-", r.text)


async def test_made_up_methods_make_no_series_of_their_own(client):
    """Anyone may send them, and Grafana Cloud's free tier holds 10,000 series."""
    for method in ("PROPFIND", "MADE-UP"):
        assert (await client.request(method, "/shows")).status_code == 405
    r = await client.get("http://test/metrics")
    assert "PROPFIND" not in r.text and "MADE-UP" not in r.text
    assert 'method="other",route="/shows",status="405"' in r.text


async def test_holds_and_payments_are_counted_by_result(client, make_user, show):
    from tests.test_booking import hold, seat_map
    from tests.test_payments import checkout, pay
    from tests.test_queue import _set_show

    results = ("ok", "seat_unavailable", "limit", "not_admitted")
    before = {r: metric("holds_total", result=r) for r in results}
    paid_before = metric("payments_total", outcome="CONFIRMED")
    _, a = await make_user()
    _, b = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]

    await pay(client, await checkout(client, a, show, seats[:1]))
    assert (await hold(client, b, show, seats[:1])).status_code == 409
    assert (await hold(client, a, show, seats[1:9])).status_code == 422  # 1 + 8 is over 8
    await _set_show(show, queue_enabled=True)
    assert (await hold(client, b, show, seats[1:2])).status_code == 403

    after = {r: metric("holds_total", result=r) - before[r] for r in results}
    assert after == {"ok": 1, "seat_unavailable": 1, "limit": 1, "not_admitted": 1}
    assert metric("payments_total", outcome="CONFIRMED") - paid_before == 1
