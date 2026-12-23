"""Email sending: the real SMTP branch against a fake server."""

import base64
import hashlib
import hmac
import json
import smtplib
import ssl
import time
import traceback
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select, update

from app import mailer
from app.auth import router as auth_router
from app.config import settings
from app.db import SessionLocal
from app.models import Event, Outbox, Show
from app.ticketing import router as ticketing
from tests.test_booking import seat_map
from tests.test_payments import checkout, db, pay


class FakeSMTP:
    """Records what would have gone to the mail server."""

    sent: list

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def starttls(self, context=None):
        self.sent.append(context)

    def login(self, user, password):
        pass

    def send_message(self, msg):
        self.sent.append(msg)


def fake_smtp(monkeypatch, user: str = "") -> list:
    FakeSMTP.sent = []
    monkeypatch.setattr(settings, "smtp_host", "smtp.test")
    monkeypatch.setattr(settings, "smtp_user", user)
    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)
    return FakeSMTP.sent


def test_a_line_break_in_the_subject_cannot_break_the_email(monkeypatch):
    sent = fake_smtp(monkeypatch)

    mail = mailer.Email("Vé của bạn: Dem nhac\r\nBcc: x@evil.test", "<p>body</p>", "body")
    mailer.send_email("a@b.test", mail)

    [msg] = sent
    assert msg["Subject"] == "Vé của bạn: Dem nhac Bcc: x@evil.test"
    assert msg["Bcc"] is None


def test_an_error_of_the_mail_server_does_not_name_the_customer(monkeypatch):
    """smtplib names the recipients a server refused, and the server may too. The error goes to
    the log, to Sentry and to outbox.last_error, where only the reason is needed."""
    fake_smtp(monkeypatch)
    customer = "khach.hang@b.test"

    def refuse(self, msg):
        why = b"5.1.1 <KHACH.Hang@b.test>: user unknown, monthly quota"
        raise smtplib.SMTPRecipientsRefused({msg["To"]: (550, why)})

    monkeypatch.setattr(FakeSMTP, "send_message", refuse)
    with pytest.raises(smtplib.SMTPException) as failed:
        mailer.send_email(customer, mailer.Email("Vé", "<p>vé</p>", "vé"))

    logged = "".join(traceback.format_exception(failed.value))
    for text in (logged, repr(failed.value)):
        assert "SMTPRecipientsRefused" in text and "550" in text
        assert "user unknown, monthly quota" in text  # what the runbook looks for (roadmap D.4)
        assert "hang" not in text.lower()


def test_money_and_times_read_the_vietnamese_way():
    assert mailer.vnd(2_500_000) == "2.500.000đ"
    assert mailer.vnd(0) == "0đ"
    assert mailer.when(datetime(2026, 12, 19, 13, 0, tzinfo=UTC)) == "20:00 Thứ Bảy, 19/12/2026"
    # 18:05 UTC is already past midnight in Vietnam.
    assert mailer.when(datetime(2026, 12, 19, 18, 5, tzinfo=UTC)) == "01:05 Chủ Nhật, 20/12/2026"


async def _rename_event(show, title: str) -> None:
    event_id = select(Show.event_id).where(Show.id == show).scalar_subquery()
    async with SessionLocal() as session:
        await session.execute(update(Event).where(Event.id == event_id).values(title=title))
        await session.commit()


async def test_ticket_email_has_html_and_text_and_shows_each_qr_inline_and_attached(
    client, make_user, show, monkeypatch
):
    sent = fake_smtp(monkeypatch)
    _, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    order = await checkout(client, h, show, seats[:2])
    await pay(client, order)

    await ticketing.process_outbox()

    [msg] = sent
    text = msg.get_body(("plain",)).get_content()
    html = msg.get_body(("html",)).get_content()
    tickets = (await client.get(f"/orders/{order['id']}", headers=h)).json()["tickets"]
    for t in tickets:
        assert t["code"] in text and t["code"] in html
    assert "2.500.000đ" in text and "2.500.000đ" in html
    inline = [p["Content-ID"].strip("<>") for p in msg.walk() if p["Content-ID"]]
    assert len(inline) == 2 and all(f'src="cid:{cid}"' in html for cid in inline)
    files = [a.get_filename() for a in msg.iter_attachments()]
    assert len(files) == 2 and all(f.endswith(".png") for f in files)


async def test_event_title_cannot_inject_html_into_an_email(client, make_user, show, monkeypatch):
    sent = fake_smtp(monkeypatch)
    await _rename_event(show, "<script>alert(1)</script>")
    _, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    await pay(client, await checkout(client, h, show, seats[:1]))

    await ticketing.process_outbox()

    [msg] = sent
    html = msg.get_body(("html",)).get_content()
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "<script>" not in html


async def test_ticket_email_survives_a_line_break_in_the_event_title(
    client, make_user, show, monkeypatch
):
    sent = fake_smtp(monkeypatch, user="mailer")
    await _rename_event(show, "Dem nhac\nHa Noi")
    _, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    await pay(client, await checkout(client, h, show, seats[:1]))

    await ticketing.process_outbox()

    context, msg = sent
    assert msg["Subject"] == "Vé của bạn: Dem nhac Ha Noi"
    assert context.verify_mode == ssl.CERT_REQUIRED
    unprocessed = select(func.count()).select_from(Outbox).where(Outbox.processed_at.is_(None))
    assert await db(unprocessed) == 0


def test_idempotency_key_goes_in_resends_header(monkeypatch):
    sent = fake_smtp(monkeypatch)
    mail = mailer.Email("Vé của bạn", "<p>vé</p>", "vé")
    mailer.send_email("a@b.test", mail, idempotency_key="outbox-1")
    assert sent[0]["Resend-Idempotency-Key"] == "outbox-1"


async def _due_now() -> None:
    async with SessionLocal() as session:
        await session.execute(update(Outbox).values(next_attempt_at=func.now()))
        await session.commit()


async def test_a_retried_email_keeps_its_key_unless_its_content_changes(
    client, make_user, show, monkeypatch
):
    """#141: a worker that dies after sending sends again with the same key, and Resend drops
    the copy. A reset email carries a new token on every attempt, and Resend refuses a key
    reused for other content, so its key changes with the attempt."""
    keys = []

    def fails_every_other_time(to, mail, images=(), idempotency_key=None):
        keys.append(idempotency_key)
        if len(keys) % 2:
            raise OSError("SMTP down")

    monkeypatch.setattr(ticketing, "send_email", fails_every_other_time)
    monkeypatch.setattr(auth_router, "send_email", fails_every_other_time)
    user, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    await pay(client, await checkout(client, h, show, seats[:1]))
    await ticketing.process_outbox(event_types=["OrderPaid"])
    await client.post("/auth/password-reset/request", json={"email": user.email})

    for event_type in ("TicketsIssued", "PasswordResetRequested"):
        await ticketing.process_outbox(event_types=[event_type])  # fails
        await _due_now()
        await ticketing.process_outbox(event_types=[event_type])  # sent

    tickets = await db(select(Outbox.id).where(Outbox.event_type == "TicketsIssued"))
    reset = await db(select(Outbox.id).where(Outbox.event_type == "PasswordResetRequested"))
    assert keys == [f"outbox-{tickets}"] * 2 + [f"outbox-{reset}-0", f"outbox-{reset}-1"]


def test_svix_signature_matches_svixs_documented_example(monkeypatch):
    """The example from docs.svix.com, "Verifying payloads manually"."""
    secret = "whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw"
    body = b'{"test": 2432232314}'
    good = "v1,g0hM9SsE+OTPJTGt/tmIKtSyZlE3uFJELVlNIOLJ1OE="
    headers = {"svix-id": "msg_p5jXN8AQM9LWM0D4loKWxJek", "svix-timestamp": "1614265330"}
    monkeypatch.setattr(auth_router, "time", SimpleNamespace(time=lambda: 1614265330 + 60))

    assert auth_router._verify_svix(secret, headers | {"svix-signature": good}, body)
    # While a secret is being rotated, Svix sends one signature per secret.
    assert auth_router._verify_svix(secret, headers | {"svix-signature": f"v1,bad= {good}"}, body)
    assert not auth_router._verify_svix(secret, headers | {"svix-signature": good}, body + b" ")
    assert not auth_router._verify_svix(secret, headers | {"svix-signature": "v1,bad="}, body)
    monkeypatch.setattr(auth_router, "time", SimpleNamespace(time=lambda: 1614265330 + 600))
    assert not auth_router._verify_svix(secret, headers | {"svix-signature": good}, body)


RESEND_SECRET = "whsec_" + base64.b64encode(b"resend-webhook-secret-for-tests").decode()


async def _resend(client, event_type: str, to: str, at: float | None = None, **data):
    """Posts a Resend webhook signed the way Svix signs it."""
    body = json.dumps({"type": event_type, "data": {"to": [to], **data}}).encode()
    ts = str(int(time.time() if at is None else at))
    key = base64.b64decode(RESEND_SECRET.removeprefix("whsec_"))
    mac = hmac.new(key, f"msg_1.{ts}.".encode() + body, hashlib.sha256).digest()
    headers = {
        "svix-id": "msg_1",
        "svix-timestamp": ts,
        "svix-signature": "v1," + base64.b64encode(mac).decode(),
        "content-type": "application/json",
    }
    return await client.post("/webhooks/resend", content=body, headers=headers)


async def _undeliverable(client, headers) -> bool:
    return (await client.get("/me", headers=headers)).json()["email_undeliverable"]


async def test_addresses_that_cannot_receive_email_are_flagged(client, make_user, monkeypatch):
    """#142: a hard bounce, a spam complaint or a suppressed address shows on GET /me."""
    monkeypatch.setattr(settings, "resend_webhook_secret", RESEND_SECRET)
    (bounced, bh), (complained, ch), (suppressed, sh), (fine, fh) = [
        await make_user() for _ in range(4)
    ]
    permanent = {"bounce": {"type": "Permanent", "subType": "General", "message": "no mailbox"}}
    temporary = {"bounce": {"type": "Temporary", "subType": "MailboxFull", "message": "full"}}
    suppressed_data = {"suppressed": {"type": "OnAccountSuppressionList", "message": "listed"}}

    for r in [
        await _resend(client, "email.bounced", bounced.email.upper(), **permanent),
        await _resend(client, "email.complained", complained.email),
        await _resend(client, "email.suppressed", suppressed.email, **suppressed_data),
        await _resend(client, "email.bounced", fine.email, **temporary),
        await _resend(client, "email.delivered", fine.email),
    ]:
        assert r.status_code == 204, r.text

    assert [await _undeliverable(client, h) for h in (bh, ch, sh, fh)] == [True, True, True, False]


async def test_resend_webhook_needs_a_fresh_valid_signature(client, make_user, monkeypatch):
    user, h = await make_user()
    permanent = {"bounce": {"type": "Permanent"}}
    # No secret configured: every webhook is refused.
    r = await _resend(client, "email.bounced", user.email, **permanent)
    assert (r.status_code, r.json()["error"]["code"]) == (401, "INVALID_SIGNATURE")

    monkeypatch.setattr(settings, "resend_webhook_secret", RESEND_SECRET)
    r = await _resend(client, "email.bounced", user.email, at=time.time() - 600, **permanent)
    assert r.status_code == 401
    monkeypatch.setattr(settings, "resend_webhook_secret", "whsec_" + "A" * 32)
    r = await _resend(client, "email.bounced", user.email, **permanent)
    assert r.status_code == 401
    assert await _undeliverable(client, h) is False
