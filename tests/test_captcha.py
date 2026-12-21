"""CAPTCHA on registering and asking for a password reset (roadmap 3.4). Cloudflare's answers
below were copied from real calls with its public test keys."""

import httpx
import pytest
from pydantic import ValidationError

from app import captcha
from app.config import Settings, settings
from tests.conftest import PASSWORD

PASSED = {"success": True, "error-codes": [], "hostname": "eventhub.example", "action": "register"}


@pytest.fixture
def cloudflare(monkeypatch):
    """Turns the check on. Replies with `answers` in order, and returns the forms it was sent."""
    monkeypatch.setattr(settings, "turnstile_secret_key", "0x-test-secret")
    monkeypatch.setattr(settings, "frontend_url", "https://eventhub.example")

    def reply(*answers):
        forms, left = [], list(answers)

        async def siteverify(form: dict) -> httpx.Response:
            forms.append(form)
            answer = left.pop(0)
            if isinstance(answer, Exception):
                raise answer
            status, body = answer if isinstance(answer, tuple) else (200, answer)
            return httpx.Response(status, json=body)

        monkeypatch.setattr(captcha, "_siteverify", siteverify)
        return forms

    return reply


async def register(client, token: str | None = "good-token", email="lan@example.com"):
    body = {"email": email, "password": PASSWORD, "full_name": "Lan", "terms_version": "dev"}
    headers = {"Captcha-Token": token} if token is not None else {}
    r = await client.post("/auth/register", json=body, headers=headers)
    return r.status_code, r.json().get("error", {}).get("code")


async def test_registering_takes_a_captcha_cloudflare_accepts(client, cloudflare):
    forms = cloudflare(PASSED)
    assert await register(client) == (201, None)
    [form] = forms
    assert (form["secret"], form["response"]) == ("0x-test-secret", "good-token")


@pytest.mark.parametrize(
    "answer",
    [
        {"success": False, "error-codes": ["invalid-input-response"]},
        {"success": False, "error-codes": ["timeout-or-duplicate"]},
        PASSED | {"action": "password-reset"},  # solved for something else
        PASSED | {"hostname": "evil.example"},  # solved on someone else's page
        {"success": True, "error-codes": []},  # names neither
    ],
)
async def test_a_captcha_not_solved_for_this_is_refused(client, cloudflare, answer):
    cloudflare(answer)
    assert await register(client) == (403, "CAPTCHA_FAILED")


@pytest.mark.parametrize("token", [None, "", "x" * 2049])
async def test_a_missing_or_huge_token_never_reaches_cloudflare(client, cloudflare, token):
    forms = cloudflare()
    assert await register(client, token) == (403, "CAPTCHA_FAILED")
    assert forms == []


async def test_cloudflare_is_asked_twice_about_the_same_token(client, cloudflare):
    forms = cloudflare(httpx.ReadTimeout("slow"), PASSED)
    assert await register(client) == (201, None)
    # The same key, or Cloudflare would call the second ask a duplicate and refuse it.
    assert forms[0]["idempotency_key"] == forms[1]["idempotency_key"]


@pytest.mark.parametrize(
    "answer",
    [
        httpx.ConnectError("down"),
        (502, {}),
        {"success": False, "error-codes": ["internal-error"]},
        (400, {"success": False, "error-codes": ["invalid-input-secret"]}),  # our mistake
        [],
    ],
)
async def test_nobody_registers_while_cloudflare_cannot_tell(client, cloudflare, answer):
    cloudflare(answer, answer)
    assert await register(client) == (503, "CAPTCHA_UNAVAILABLE")


async def test_password_reset_takes_a_captcha_too(client, cloudflare, make_user):
    user, _ = await make_user()
    url, body = "/auth/password-reset/request", {"email": user.email}
    cloudflare(*[PASSED | {"action": "password-reset"}] * 3)
    # Without a token nothing is counted against the address: a bot cannot lock its owner out.
    for _ in range(5):
        assert (await client.post(url, json=body)).status_code == 403
    for _ in range(3):
        r = await client.post(url, json=body, headers={"Captcha-Token": "good-token"})
        assert r.status_code == 202


async def test_without_a_secret_key_nothing_is_checked(client):
    assert await register(client, token=None) == (201, None)  # development


def test_production_refuses_cloudflares_test_keys():
    from tests.test_auth import PRODUCTION

    for prefix in ("1x", "2x", "3x"):  # 1x... accepts every token
        key = prefix + "0000000000000000000000000000000AA"
        with pytest.raises(ValidationError, match="TURNSTILE_SECRET_KEY"):
            Settings(**PRODUCTION | {"turnstile_secret_key": key})
