"""Changing the email of an account: the new address confirms it, the old one hears of it."""

import asyncio
import re
from datetime import timedelta

import pytest
from sqlalchemy import func, select, update

from app import worker
from app.auth import router as auth_router
from app.auth.security import create_access_token
from app.config import settings
from app.db import SessionLocal
from app.models import Outbox, User
from tests.conftest import PASSWORD
from tests.test_admin import blocked_or_done, stalled
from tests.test_auth import _login, capture_reset_links

NEW = "Lan.New@example.com"


@pytest.fixture
def mailbox(monkeypatch) -> list[tuple[str, str]]:
    """(address, text) of every account email the worker sends."""
    sent = []

    def send(to, mail, *rest, **kwargs):
        if link := re.search(r"https?://\S+token=\S+", mail.text):
            assert link[0] in mail.html
        sent.append((to, mail.text))

    monkeypatch.setattr(auth_router, "send_email", send)
    return sent


async def ask(client, headers, email=NEW, password=PASSWORD):
    body = {"email": email, "current_password": password}
    return await client.post("/me/email", json=body, headers=headers)


async def link_sent_to(mailbox, address=NEW) -> str:
    """The token in the last link mailed to `address`."""
    await worker.send_emails()
    prefix = re.escape(f"{settings.frontend_url}/change-email?token=")
    return [re.search(prefix + r"([\w.-]+)", text)[1] for to, text in mailbox if to == address][-1]


async def confirm(client, token):
    return await client.post("/auth/change-email/confirm", json={"token": token})


async def set_user(user, **values) -> None:
    async with SessionLocal() as session:
        await session.execute(update(User).where(User.id == user.id).values(**values))
        await session.commit()


async def email_of(client, headers) -> str:
    return (await client.get("/me", headers=headers)).json()["email"]


async def test_email_changes_once_the_new_address_confirms(client, make_user, mailbox):
    user, h = await make_user()
    assert (await ask(client, h)).status_code == 202
    token = await link_sent_to(mailbox)
    assert [to for to, _ in mailbox] == [NEW]
    assert await email_of(client, h) == user.email  # a typo costs nothing
    assert (await _login(client, user.email, PASSWORD)).status_code == 200

    assert (await confirm(client, token)).status_code == 204
    me = (await client.get("/me", headers=h)).json()  # this device stays signed in
    assert (me["email"], me["email_verified"]) == (NEW, True)
    assert (await _login(client, NEW.lower(), PASSWORD)).status_code == 200
    assert (await _login(client, user.email, PASSWORD)).status_code == 401

    mailbox.clear()
    assert (await confirm(client, token)).status_code == 204  # opened twice: nothing new
    await worker.send_emails()
    [(to, text)] = mailbox
    assert to == user.email and "đã được đổi" in text and NEW not in text


async def test_a_bounced_or_mistyped_address_can_be_replaced(client, make_user, mailbox):
    """Where email matters most: nothing reaches the old address, so nothing is sent there."""
    for i, state in enumerate(
        ({"email_undeliverable_at": func.now()}, {"email_verified_at": None})
    ):
        user, h = await make_user()
        await set_user(user, **state)
        new = f"right{i}@example.com"
        assert (await ask(client, h, new)).status_code == 202
        assert (await confirm(client, await link_sent_to(mailbox, new))).status_code == 204
        me = (await client.get("/me", headers=h)).json()
        assert (me["email"], me["email_verified"], me["email_undeliverable"]) == (new, True, False)
        await worker.send_emails()
        assert user.email not in [to for to, _ in mailbox]


async def test_changing_the_email_needs_the_password_and_is_limited(client, make_user, mailbox):
    """A borrowed phone is signed in, but its holder does not know the password."""
    user, h = await make_user()
    for _ in range(auth_router.EMAIL_CHANGES):
        r = await ask(client, h, password="not my password")
        assert (r.status_code, r.json()["error"]["code"]) == (422, "WRONG_PASSWORD")
    assert (await ask(client, h)).status_code == 429
    assert (await client.post("/me/email", json={"email": NEW})).status_code == 401
    await worker.send_emails()
    assert (mailbox, await email_of(client, h)) == ([], user.email)


async def test_an_address_belongs_to_one_account(client, make_user, mailbox):
    user, h = await make_user()
    taken, _ = await make_user()
    r = await ask(client, h, taken.email.upper())
    assert (r.status_code, r.json()["error"]["code"]) == (409, "EMAIL_TAKEN")
    assert (await ask(client, h, user.email.upper())).status_code == 422  # already theirs

    assert (await ask(client, h)).status_code == 202
    token = await link_sent_to(mailbox)
    await make_user(email=NEW.lower())  # someone registers it before the link is opened
    r = await confirm(client, token)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "EMAIL_TAKEN")
    assert await email_of(client, h) == user.email


@pytest.mark.parametrize("way_out", ["password", "logout-all", "reset"])
async def test_securing_the_account_stops_a_change_already_asked_for(
    client, make_user, mailbox, monkeypatch, way_out
):
    """Someone who knew the password asked first; the owner then locks them out."""
    user, h = await make_user()
    assert (await ask(client, h)).status_code == 202
    if way_out == "password":
        body = {"current_password": PASSWORD, "new_password": "a brand new password"}
        assert (await client.post("/me/password", json=body, headers=h)).status_code == 200
    elif way_out == "logout-all":
        assert (await client.post("/auth/logout-all", headers=h)).status_code == 204
    token = await link_sent_to(mailbox)  # mailed after that, from a request made before it
    if way_out == "reset":
        links = capture_reset_links(monkeypatch)
        await client.post("/auth/password-reset/request", json={"email": user.email})
        await worker.send_emails()
        body = {"token": links[0], "new_password": "a brand new password"}
        assert (await client.post("/auth/password-reset/confirm", json=body)).status_code == 204

    r = await confirm(client, token)
    assert (r.status_code, r.json()["error"]["code"]) == (422, "INVALID_VERIFICATION_TOKEN")
    _, h = user, {"Authorization": f"Bearer {create_access_token(user.id, 'customer')}"}
    assert await email_of(client, h) == user.email


async def test_links_for_the_old_address_die_with_it(client, make_user, mailbox, monkeypatch):
    user, h = await make_user()
    await ask(client, h, "first@example.com")
    first = await link_sent_to(mailbox, "first@example.com")
    await ask(client, h)
    second = await link_sent_to(mailbox)
    with monkeypatch.context() as m:
        links = capture_reset_links(m)
        await client.post("/auth/password-reset/request", json={"email": user.email})
        await worker.send_emails()

    assert (await confirm(client, second)).status_code == 204
    assert (await confirm(client, first)).status_code == 422  # would move the account again
    body = {"token": links[0], "new_password": "chosen by the old mailbox"}
    r = await client.post("/auth/password-reset/confirm", json=body)
    assert (r.status_code, r.json()["error"]["code"]) == (422, "INVALID_RESET_TOKEN")
    assert (await _login(client, NEW, PASSWORD)).status_code == 200


async def test_only_a_change_email_link_changes_the_email(client, make_user):
    user, h = await make_user()
    wrong = [
        "nonsense",
        h["Authorization"].removeprefix("Bearer "),
        auth_router.verification_token(user.id, user.email),
        auth_router.change_email_token(user.id, user.email, NEW, 0, ttl=timedelta(seconds=-1)),
    ]
    for token in wrong:
        r = await confirm(client, token)
        assert (r.status_code, r.json()["error"]["code"]) == (422, "INVALID_VERIFICATION_TOKEN")
    # Nor does it work the other way round, as a login.
    token = auth_router.change_email_token(user.id, user.email, NEW, 0)
    assert (
        await client.get("/me", headers={"Authorization": f"Bearer {token}"})
    ).status_code == 401


async def test_opening_the_link_twice_at_once_tells_the_old_address_once(
    client, make_user, mailbox
):
    user, h = await make_user()
    await ask(client, h)
    token = await link_sent_to(mailbox)
    async with stalled(f"SELECT 1 FROM users WHERE id = '{user.id}' FOR UPDATE"):
        opened = asyncio.gather(*(confirm(client, token) for _ in range(5)))
        await blocked_or_done(opened, 5)  # all five are in before the first can finish
    assert {r.status_code for r in await opened} == {204}
    async with SessionLocal() as session:
        told = select(func.count()).where(Outbox.event_type == "EmailChanged")
        assert await session.scalar(told) == 1
