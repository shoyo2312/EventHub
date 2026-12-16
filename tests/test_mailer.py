"""Email sending: the real SMTP branch against a fake server."""

import ssl
from datetime import UTC, datetime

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

    mail = mailer.Email("Vé của bạn: Dem nhac\r\nBcc: x@evil.test", "<p>body</p>", "body")
    mailer.send_email("a@b.test", mail)

    [msg] = sent
    assert msg["Subject"] == "Vé của bạn: Dem nhac Bcc: x@evil.test"
    assert msg["Bcc"] is None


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
