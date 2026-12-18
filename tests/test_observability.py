"""Structured logs and request IDs (roadmap 5.1)."""

import json
import logging

from httpx import ASGITransport, AsyncClient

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
