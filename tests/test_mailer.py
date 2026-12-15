"""Email sending: the real SMTP branch against a fake server."""

from app import mailer
from app.config import settings


def test_a_line_break_in_the_subject_cannot_break_the_email(monkeypatch):
    sent = []

    class FakeSMTP:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

        def send_message(self, msg):
            sent.append(msg)

    monkeypatch.setattr(settings, "smtp_host", "smtp.test")
    monkeypatch.setattr(settings, "smtp_user", "")
    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)

    mailer.send_email("a@b.test", "Your tickets: Dem nhac\r\nBcc: x@evil.test", "body")

    [msg] = sent
    assert msg["Subject"] == "Your tickets: Dem nhac Bcc: x@evil.test"
    assert msg["Bcc"] is None
