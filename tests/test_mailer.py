"""Email sending: the real SMTP branch against a fake server."""

import ssl

from sqlalchemy import func, select, update

from app import mailer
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

    mailer.send_email("a@b.test", "Your tickets: Dem nhac\r\nBcc: x@evil.test", "body")

    [msg] = sent
    assert msg["Subject"] == "Your tickets: Dem nhac Bcc: x@evil.test"
    assert msg["Bcc"] is None


async def test_ticket_email_survives_a_line_break_in_the_event_title(
    client, make_user, show, monkeypatch
):
    sent = fake_smtp(monkeypatch, user="mailer")
    event_id = select(Show.event_id).where(Show.id == show).scalar_subquery()
    async with SessionLocal() as session:
        await session.execute(
            update(Event).where(Event.id == event_id).values(title="Dem nhac\nHa Noi")
        )
        await session.commit()
    _, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    await pay(client, await checkout(client, h, show, seats[:1]))

    await ticketing.process_outbox()

    context, msg = sent
    assert msg["Subject"] == "Your tickets: Dem nhac Ha Noi"
    assert context.verify_mode == ssl.CERT_REQUIRED
    unprocessed = select(func.count()).select_from(Outbox).where(Outbox.processed_at.is_(None))
    assert await db(unprocessed) == 0
