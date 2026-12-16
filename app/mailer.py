import logging
import smtplib
import ssl
from collections.abc import Sequence
from email.message import EmailMessage

from app.config import settings

log = logging.getLogger(__name__)


def send_email(
    to: str, subject: str, body: str, png_attachments: Sequence[tuple[str, bytes]] = ()
) -> None:
    """Blocking SMTP send. Run it in a worker thread (BackgroundTasks or asyncio.to_thread)."""
    if not settings.smtp_host:
        log.info("Email to %s: %s (%d attachments)\n%s", to, subject, len(png_attachments), body)
        return
    msg = EmailMessage()
    msg["From"], msg["To"] = settings.mail_from, to
    msg["Subject"] = " ".join(subject.split())
    msg.set_content(body)
    for filename, data in png_attachments:
        msg.add_attachment(data, maintype="image", subtype="png", filename=filename)
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as smtp:
        if settings.smtp_user:
            # Without a context, smtplib encrypts but never checks who it is talking to.
            smtp.starttls(context=ssl.create_default_context())
            smtp.login(settings.smtp_user, settings.smtp_password)
        smtp.send_message(msg)
