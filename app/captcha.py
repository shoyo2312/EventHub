"""Cloudflare Turnstile: proof that a browser, not a script, sent a form (roadmap 3.4)."""

import logging
import uuid
from urllib.parse import urlsplit

import httpx

from app.config import settings
from app.errors import AppError

VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
MAX_TOKEN = 2048  # Cloudflare's own limit
# The caller's fault. Every other error code is Cloudflare's or ours, such as a wrong secret.
REFUSED = {"missing-input-response", "invalid-input-response", "timeout-or-duplicate"}

log = logging.getLogger(__name__)


async def _siteverify(form: dict) -> httpx.Response:
    async with httpx.AsyncClient(timeout=3) as client:
        return await client.post(VERIFY_URL, data=form)


async def verify_captcha(token: str, ip: str | None, action: str) -> None:
    """Raises 403 CAPTCHA_FAILED unless Cloudflare accepts the token for this action, or
    503 CAPTCHA_UNAVAILABLE when Cloudflare cannot tell."""
    if not settings.turnstile_secret_key:  # development; production refuses to start
        return
    failed = AppError(403, "CAPTCHA_FAILED", "The CAPTCHA check failed. Please try again.")
    if not token or len(token) > MAX_TOKEN:
        raise failed
    form = {
        "secret": settings.turnstile_secret_key,
        "response": token,
        # A token works once. With this key, asking again after a timeout is not a second use.
        "idempotency_key": str(uuid.uuid4()),
    }
    if ip:
        form["remoteip"] = ip
    for _ in range(2):
        try:
            answer = (await _siteverify(form)).json()
            passed, errors = answer["success"], set(answer.get("error-codes", []))
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            log.warning("Turnstile did not answer: %r", exc)
            continue
        if passed:
            # Without these two, a token solved on another page or for another form would do.
            hostname = urlsplit(settings.frontend_url).hostname
            if (answer.get("action"), answer.get("hostname")) == (action, hostname):
                return
            raise failed
        if errors & REFUSED:
            raise failed
        log.error("Turnstile could not check a token: %s", sorted(errors))
    raise AppError(
        503,
        "CAPTCHA_UNAVAILABLE",
        "The CAPTCHA check is not available right now. Please try again in a moment.",
        headers={"Retry-After": "10"},
    )
