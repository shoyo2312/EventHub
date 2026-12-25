import logging
import re
import smtplib
import ssl
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from email.message import EmailMessage

from jinja2 import Environment, PackageLoader, StrictUndefined, select_autoescape

from app.config import LOCAL_TZ, settings

log = logging.getLogger(__name__)

_ADDRESS = re.compile(r"""[^\s<>()\[\]{}"']+@[^\s<>()\[\]{}"',;:]+""")
WEEKDAYS = ("Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật")


def vnd(amount: int) -> str:
    """2500000 -> "2.500.000đ"."""
    return f"{amount:,}đ".replace(",", ".")


def when(moment: datetime) -> str:
    """A show time in Vietnam: "20:00 Thứ Bảy, 20/12/2026"."""
    local = moment.astimezone(LOCAL_TZ)
    return f"{local:%H:%M} {WEEKDAYS[local.weekday()]}, {local:%d/%m/%Y}"


# Autoescape: event titles typed by organizers end up in the HTML.
_templates = Environment(
    loader=PackageLoader("app", "templates/email"),
    autoescape=select_autoescape(["html"]),
    undefined=StrictUndefined,
    trim_blocks=True,
    lstrip_blocks=True,
)
_templates.filters.update(vnd=vnd, when=when)


@dataclass(frozen=True)
class Email:
    subject: str
    html: str
    text: str


def render(name: str, /, **context) -> Email:
    """Fills templates/email/<name>.html and <name>.txt. The subject is the .txt template's
    `{% set subject = ... %}`."""
    text = _templates.get_template(f"{name}.txt").make_module(context)
    html = _templates.get_template(f"{name}.html").render(context)
    return Email(subject=text.subject, html=html, text=str(text))


def send_email(
    to: str,
    mail: Email,
    images: Sequence[tuple[str, bytes]] = (),
    idempotency_key: str | None = None,
) -> None:
    """Blocking SMTP send. Run it in a worker thread (asyncio.to_thread).

    Each (filename, png) in images is shown in the HTML as `cid:<filename>`, and attached too,
    because some mail apps block inline images. Resend drops a second email with the same
    idempotency key within 24 hours, and refuses one with the same key but other content."""
    if not settings.smtp_host:
        # The text holds reset links and ticket codes: only on a developer's machine.
        if settings.app_env == "development":
            log.info("Email to %s: %s (%d images)\n%s", to, mail.subject, len(images), mail.text)
        else:
            log.warning("SMTP_HOST is empty: an email was not sent")
        return
    msg = EmailMessage()
    msg["From"], msg["To"] = settings.mail_from, to
    msg["Subject"] = " ".join(mail.subject.split())
    if settings.support_email:
        msg["Reply-To"] = settings.support_email
    if idempotency_key:
        msg["Resend-Idempotency-Key"] = idempotency_key
    msg.set_content(mail.text)
    msg.add_alternative(mail.html, subtype="html")
    html = msg.get_payload()[1]
    for filename, data in images:
        html.add_related(data, maintype="image", subtype="png", cid=f"<{filename}>")
    for filename, data in images:
        msg.add_attachment(data, maintype="image", subtype="png", filename=filename)
    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as smtp:
            if settings.smtp_user:
                # Without a context, smtplib encrypts but never checks who it is talking to.
                smtp.starttls(context=ssl.create_default_context())
                smtp.login(settings.smtp_user, settings.smtp_password)
            smtp.send_message(msg)
    except smtplib.SMTPException as exc:
        # It names the recipient, and goes to the log, Sentry and outbox.last_error, which never
        # show a customer's address (as in app/db.py).
        raise smtplib.SMTPException(_ADDRESS.sub("<address>", repr(exc))) from None
