"""US-06 register and log in, US-07 password reset, US-32 limits on both."""

import asyncio
import base64
import contextlib
import json
import re
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import jwt
import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import event, func, select, text, update

from app import health, seed, worker
from app.auth import router as auth_router
from app.config import Settings, settings
from app.db import SessionLocal, engine, get_session, redis_client
from app.main import app
from app.models import Outbox, PasswordResetToken, User
from tests.conftest import PASSWORD
from tests.test_admin import blocked_or_done

TERMS = {"terms_version": "dev"}  # what conftest.py sets TERMS_VERSION to


async def _login(client, email, password):
    return await client.post("/auth/token", data={"username": email, "password": password})


async def test_register_login_me(client):
    r = await client.post(
        "/auth/register",
        json={"email": "lan@example.com", "password": PASSWORD, "full_name": "Nguyễn Thị Lan"}
        | TERMS,
    )
    assert r.status_code == 201
    assert r.json()["role"] == "customer"
    assert "password" not in str(r.json())

    r = await _login(client, "LAN@example.com", PASSWORD)
    assert r.status_code == 200
    token = r.json()["access_token"]

    r = await client.get("/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200
    assert r.json()["email"] == "lan@example.com"


async def test_register_rejects_taken_email_case_insensitively(client, make_user):
    await make_user(email="taken@example.com")
    r = await client.post(
        "/auth/register",
        json={"email": "Taken@Example.com", "password": PASSWORD, "full_name": "X"} | TERMS,
    )
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "EMAIL_TAKEN"


async def test_register_validates_password_length(client):
    r = await client.post(
        "/auth/register",
        json={"email": "a@example.com", "password": "short", "full_name": "A"} | TERMS,
    )
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"
    assert r.json()["error"]["details"]["fields"]


async def test_login_errors_do_not_reveal_which_part_was_wrong(client, make_user):
    user, _ = await make_user()
    wrong_password = await _login(client, user.email, "wrong password!!")
    unknown_email = await _login(client, "nobody@example.com", PASSWORD)
    assert wrong_password.status_code == unknown_email.status_code == 401
    assert wrong_password.json() == unknown_email.json()
    assert wrong_password.json()["error"]["code"] == "INVALID_CREDENTIALS"


async def test_me_requires_valid_token(client):
    assert (await client.get("/me")).json()["error"]["code"] == "UNAUTHENTICATED"
    r = await client.get("/me", headers={"Authorization": "Bearer not-a-jwt"})
    assert r.status_code == 401


async def test_forged_expired_and_borrowed_tokens_do_not_sign_in(client, make_user):
    """Roadmap 7.3. Each is a token someone could hold or make without the user's password."""
    from app.queue.router import _sign

    user, h = await make_user()
    assert (await client.get("/me", headers=h)).status_code == 200
    token = h["Authorization"].removeprefix("Bearer ")
    head, body, signature = token.split(".")
    now = datetime.now(UTC)
    claims = {"sub": str(user.id), "iat": now.timestamp(), "exp": now + timedelta(hours=1)}
    bad = {
        "expired": jwt.encode(
            claims | {"exp": now - timedelta(seconds=1)}, settings.jwt_secret, algorithm="HS256"
        ),
        # One character of the signature changed. Not the last: its low bits are padding.
        "edited": ".".join([head, body, signature[:5] + "AB"[signature[5] == "A"] + signature[6:]]),
        "unsigned": jwt.encode(claims, None, algorithm="none"),
        "signed with another key": jwt.encode(claims, "x" * 32, algorithm="HS256"),
        "waiting room": _sign({"typ": "queue", "sub": str(user.id), "show": str(uuid.uuid4())}),
        "email verification": auth_router.verification_token(user.id, user.email),
    }
    for name, forged in bad.items():
        r = await client.get("/me", headers={"Authorization": f"Bearer {forged}"})
        assert r.status_code == 401, name


def capture_reset_links(monkeypatch) -> list[str]:
    """Reset tokens from the emails the worker sends, after checking where each link goes."""
    tokens = []

    def send(to, mail, *rest, **kwargs):
        prefix = re.escape(f"{settings.frontend_url}/reset-password#token=")
        for body in (mail.text, mail.html):
            assert re.search(prefix + r"[\w-]+", body), body
        tokens.append(re.search(prefix + r"([\w-]+)", mail.text).group(1))

    monkeypatch.setattr(auth_router, "send_email", send)
    return tokens


async def _outbox_resets() -> list[dict]:
    async with SessionLocal() as session:
        rows = await session.scalars(
            select(Outbox.payload).where(Outbox.event_type == "PasswordResetRequested")
        )
        return list(rows)


async def test_password_reset_works_once(client, make_user, monkeypatch):
    sent = capture_reset_links(monkeypatch)
    user, h = await make_user()

    r = await client.post("/auth/password-reset/request", json={"email": user.email})
    assert r.status_code == 202
    assert await worker.send_emails() == 1
    [token] = sent

    new_password = "a brand new password"
    r = await client.post(
        "/auth/password-reset/confirm", json={"token": token, "new_password": new_password}
    )
    assert r.status_code == 204
    # Whoever knew the old password is signed out everywhere.
    assert (await client.get("/me", headers=h)).status_code == 401
    assert (await _login(client, user.email, new_password)).status_code == 200
    assert (await _login(client, user.email, PASSWORD)).status_code == 401

    r = await client.post(
        "/auth/password-reset/confirm", json={"token": token, "new_password": "yet another one!"}
    )
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "INVALID_RESET_TOKEN"


async def test_password_reset_does_not_reveal_unknown_email(client):
    r = await client.post("/auth/password-reset/request", json={"email": "ghost@example.com"})
    assert r.status_code == 202
    assert await _outbox_resets() == []


async def test_reset_email_survives_a_mail_server_failure(client, make_user, monkeypatch):
    """#15: the email goes through the outbox, so an SMTP error is retried, not lost. An error may
    also hide that the email arrived, so its link must work too."""
    sent = capture_reset_links(monkeypatch)
    capture = auth_router.send_email

    def flaky(*args, **kwargs):
        capture(*args, **kwargs)
        if len(sent) == 1:
            raise OSError("SMTP down")

    monkeypatch.setattr(auth_router, "send_email", flaky)
    user, _ = await make_user()
    await client.post("/auth/password-reset/request", json={"email": user.email})

    assert await worker.send_emails() == 1
    async with SessionLocal() as session:
        await session.execute(update(Outbox).values(next_attempt_at=func.now()))
        await session.commit()
    assert await worker.send_emails() == 1
    assert len(set(sent)) == 2  # each attempt made its own token
    # The outbox holds only who asked.
    assert await _outbox_resets() == [{"user_id": str(user.id)}]
    async with SessionLocal() as session:
        outbox = (await session.execute(text("SELECT o::text FROM outbox o"))).scalars().all()
        assert outbox and not any(token in row for token in sent for row in outbox)
    # The first link works, and using it ends the other.
    for token, status in zip(sent, (204, 422), strict=True):
        body = {"token": token, "new_password": "a brand new password"}
        r = await client.post("/auth/password-reset/confirm", json=body)
        assert r.status_code == status, r.text


async def test_expired_reset_token_is_rejected(client, make_user, monkeypatch):
    sent = capture_reset_links(monkeypatch)
    user, _ = await make_user()
    await client.post("/auth/password-reset/request", json={"email": user.email})
    await worker.send_emails()
    [token] = sent
    async with SessionLocal() as session:
        await session.execute(
            update(PasswordResetToken).values(expires_at=PasswordResetToken.created_at)
        )
        await session.commit()

    r = await client.post(
        "/auth/password-reset/confirm",
        json={"token": token, "new_password": "a brand new password"},
    )
    assert r.json()["error"]["code"] == "INVALID_RESET_TOKEN"


async def test_only_admin_changes_roles(client, make_user):
    user, user_headers = await make_user()
    _, admin_headers = await make_user("admin")

    r = await client.patch(
        f"/admin/users/{user.id}", json={"role": "organizer"}, headers=user_headers
    )
    assert r.status_code == 403

    r = await client.patch(
        f"/admin/users/{user.id}", json={"role": "organizer"}, headers=admin_headers
    )
    assert r.status_code == 200
    # The role is read from the database, so the old token already carries the new role.
    assert (await client.get("/me", headers=user_headers)).json()["role"] == "organizer"


async def test_health(client):
    # "release" says which commit a server runs; the image sets it from ARG RELEASE.
    assert (await client.get("http://test/health/live")).json() == {
        "status": "ok",
        "release": "dev",
    }
    r = await client.get("http://test/health/ready")
    assert r.status_code == 200
    assert r.json()["checks"] == {"database": "ok", "redis": "ok"}


async def test_only_the_database_takes_an_instance_out_of_rotation(client, monkeypatch):
    async def down():
        raise RedisConnectionError("down")

    monkeypatch.setattr(redis_client, "ping", down)
    r = await client.get("http://test/health/ready")
    assert (r.status_code, r.json()["status"]) == (200, "degraded")  # tickets still sell
    monkeypatch.setattr(health, "_database", down)
    r = await client.get("http://test/health/ready")
    assert (r.status_code, r.json()["status"]) == (503, "error")


async def test_bad_input_is_a_422_not_a_500(client):
    r = await client.get("/shows", params={"city": "\x00"})  # PostgreSQL cannot store a NUL
    assert (r.status_code, r.json()["error"]["code"]) == (422, "VALIDATION_ERROR")
    raw = json.dumps({"s": "2026-12-20T19:00:00+07:00", "i": 1}).encode()
    r = await client.get("/shows", params={"cursor": base64.urlsafe_b64encode(raw).decode()})
    assert (r.status_code, r.json()["error"]["code"]) == (422, "VALIDATION_ERROR")


def _assert_busy(r) -> None:
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
    assert r.headers["Retry-After"] == "2"


async def test_overload_is_a_503_with_retry_after(client, make_user):
    _, h = await make_user()
    held = [await engine.connect() for _ in range(engine.pool.size() - engine.pool.checkedout())]
    try:
        r = await client.get("/me", headers=h)
    finally:
        for conn in held:
            await conn.close()
    _assert_busy(r)


async def test_statement_timeout_is_a_503(client, make_user):
    _, h = await make_user()

    async def impatient_session():
        async with SessionLocal() as session:
            await session.execute(text("SET LOCAL statement_timeout = '100ms'"))
            yield session

    app.dependency_overrides[get_session] = impatient_session
    try:
        async with engine.connect() as blocker:
            await blocker.execute(text("LOCK TABLE users IN ACCESS EXCLUSIVE MODE"))
            r = await client.get("/me", headers=h)
    finally:
        app.dependency_overrides.pop(get_session)
    _assert_busy(r)


@contextlib.asynccontextmanager
async def _connecting(**changed):
    """Connections made from here on use these settings instead of the engine's."""

    def change(dialect, record, args, params):
        # PostgreSQL's own limit of 10 seconds comes first, and nginx's of 30 last.
        assert params["timeout"] < 10 < params["command_timeout"] < 30
        params.update(changed)

    event.listen(engine.sync_engine, "do_connect", change)
    await engine.dispose()
    try:
        yield
    finally:
        event.remove(engine.sync_engine, "do_connect", change)
        await engine.dispose()


def _fatal(code: str, message: str) -> bytes:
    """How PostgreSQL refuses a connection."""
    fields = f"SFATAL\0C{code}\0M{message}\0\0".encode()
    return b"E" + (len(fields) + 4).to_bytes(4, "big") + fields


@pytest.mark.parametrize("while_", ["gone", "stopped", "stopping", "starting", "hanging"])
async def test_no_connection_to_the_database_is_a_503(client, make_user, caplog, while_):
    """What a restart of PostgreSQL looks like from here, one after the other. Each was a 500, and
    a server that accepts but never answers kept requests waiting for a minute."""
    _, h = await make_user()

    async def answer(reader, writer):
        if while_ != "stopping":
            await reader.read(8)  # asks whether it speaks TLS
            writer.write(b"N")
            await reader.read(1000)
        if while_ == "starting":
            writer.write(_fatal("57P03", "the database system is starting up"))
        if while_ != "hanging":
            writer.close()

    server = await asyncio.start_server(answer, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    if while_ == "stopped":
        server.close()
    # A socket that does not exist fails like a host that does not: not a ConnectionError.
    host = "/nonexistent" if while_ == "gone" else "127.0.0.1"
    try:
        async with _connecting(host=host, port=port, timeout=0.3):
            _assert_busy(await client.get("/me", headers=h))
    finally:
        server.close()
    assert "PostgreSQL is busy or away" in caplog.text  # instead of the traceback of a 500
    assert (await client.get("/me", headers=h)).status_code == 200


async def test_a_query_cut_off_by_a_restart_is_a_503(client, make_user):
    _, h = await make_user()
    async with engine.connect() as admin:
        await admin.execute(text("LOCK TABLE users IN ACCESS EXCLUSIVE MODE"))
        me = asyncio.ensure_future(client.get("/me", headers=h))
        await blocked_or_done(me, 1)
        await admin.execute(
            text(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
                " WHERE datname = current_database() AND wait_event_type = 'Lock'"
            )
        )
        _assert_busy(await me)
    assert (await client.get("/me", headers=h)).status_code == 200


async def test_a_connection_lost_between_two_queries_is_a_503(client, make_user):
    _, h = await make_user()

    async def cut_off_session():
        async with SessionLocal() as session:
            pid = await session.scalar(text("SELECT pg_backend_pid()"))
            raw = await (await session.connection()).get_raw_connection()
            closed = asyncio.Event()
            raw.driver_connection.add_termination_listener(lambda _: closed.set())
            async with engine.connect() as admin:
                await admin.execute(text("SELECT pg_terminate_backend(:pid)"), {"pid": pid})
            await closed.wait()
            yield session

    app.dependency_overrides[get_session] = cut_off_session
    try:
        _assert_busy(await client.get("/me", headers=h))
    finally:
        app.dependency_overrides.pop(get_session)
    assert (await client.get("/me", headers=h)).status_code == 200


async def test_a_database_that_stops_answering_is_a_503(client, make_user):
    """statement_timeout is PostgreSQL's own, so nothing ended a query when PostgreSQL itself hung,
    or the network to it: the request waited, and kept its connection, as long as that lasted."""
    _, h = await make_user()
    async with engine.connect() as blocker:
        await blocker.execute(text("LOCK TABLE users IN ACCESS EXCLUSIVE MODE"))
        async with _connecting(command_timeout=0.3):
            _assert_busy(await client.get("/me", headers=h))
            assert engine.pool.checkedout() == 0
    assert (await client.get("/me", headers=h)).status_code == 200


async def test_a_bug_is_still_a_500(client, monkeypatch):
    """A file that is missing is an OSError too, like a connection that is refused."""

    async def broken():
        raise FileNotFoundError(2, "No such file or directory")
        yield

    app.dependency_overrides[get_session] = broken
    try:
        assert (await client.get("/venues")).status_code == 500
    finally:
        app.dependency_overrides.pop(get_session)


def test_env_example_lists_every_setting():
    path = Path(__file__).parents[1] / ".env.example"
    lines = path.read_text().splitlines()
    names = {line.split("=", 1)[0] for line in lines if line and not line.startswith("#")}
    # RELEASE comes from the image (ARG RELEASE). Copied into an env file, it would hide the commit.
    assert {name.upper() for name in Settings.model_fields} - {"RELEASE"} <= names
    assert "RELEASE" not in names
    # It parses as an env file: MAIL_FROM has spaces and angle brackets.
    s = Settings(_env_file=path, jwt_secret="x" * 32)
    assert s.mail_from == "EventHub <no-reply@eventhub.local>"


PRODUCTION_REQUIRED = {
    "sepay_webhook_secret": "s",
    "sepay_api_token": "t",
    "bank_account_number": "1",
    "bank_bin": "970422",
    "bank_code": "MBBank",
    "smtp_host": "smtp.example.com",
    "smtp_user": "resend",
    "smtp_password": "re_x",
    "mail_from": "EventHub <ve@mail.eventhub.example>",
    "support_email": "hotro@eventhub.example",
    "frontend_url": "https://eventhub.example",
    "s3_endpoint_url": "https://acc.r2.cloudflarestorage.com",
    "s3_access_key_id": "k",
    "s3_secret_access_key": "s",
    "s3_bucket": "eventhub-media",
    "media_base_url": "https://media.eventhub.example",
    "resend_webhook_secret": "whsec_x",
    "turnstile_secret_key": "0x4AAA",
    "sentry_dsn": "https://key@o1.ingest.sentry.io/1",
    "terms_version": "2026-12",
}
PRODUCTION = {
    "jwt_secret": "x" * 32,
    "app_env": "production",
    "smtp_port": 587,
    "_env_file": None,
} | PRODUCTION_REQUIRED


def test_production_requires_real_settings():
    Settings(**PRODUCTION)
    for name in PRODUCTION_REQUIRED:
        with pytest.raises(ValidationError, match=name.upper()):
            Settings(**PRODUCTION | {name: ""})
    with pytest.raises(ValidationError, match="FRONTEND_URL"):
        Settings(**PRODUCTION | {"frontend_url": "http://eventhub.example"})
    with pytest.raises(ValidationError, match="bank_bin"):
        Settings(**PRODUCTION | {"bank_bin": "MB"})  # the six digits, not the name
    with pytest.raises(ValidationError, match="support_email"):
        Settings(**PRODUCTION | {"support_email": "EventHub <hotro@eventhub.example>"})
    Settings(**PRODUCTION | {"support_email": "", "sentry_environment": "staging"})
    without_sender = {k: v for k, v in PRODUCTION.items() if k != "mail_from"}
    with pytest.raises(ValidationError, match="MAIL_FROM"):
        Settings(**without_sender)
    with pytest.raises(ValidationError, match="TERMS_VERSION"):
        Settings(**{k: v for k, v in PRODUCTION.items() if k != "terms_version"})
    # Their defaults are for a developer's machine: another bank's name, a port nothing listens on.
    for name in ("bank_code", "smtp_port"):
        with pytest.raises(ValidationError, match=name.upper()):
            Settings(**{k: v for k, v in PRODUCTION.items() if k != name})


def _from_ip(ip: str) -> AsyncClient:
    transport = ASGITransport(app=app, client=(ip, 1234))
    return AsyncClient(transport=transport, base_url="http://test/api/v1")


def _assert_rate_limited(r, window: int) -> None:
    assert r.status_code == 429
    assert r.json()["error"]["code"] == "RATE_LIMITED"
    assert 1 <= int(r.headers["Retry-After"]) <= window


async def test_wrong_passwords_block_that_ip_but_not_the_account_owner(client, make_user):
    user, _ = await make_user()
    for _ in range(10):
        assert (await _login(client, user.email, "wrong password!!")).status_code == 401
    # Blocked even with the right password, and changing the case of the email does not help.
    _assert_rate_limited(await _login(client, user.email.upper(), PASSWORD), 900)
    async with _from_ip("203.0.113.9") as owner:
        assert (await _login(owner, user.email, PASSWORD)).status_code == 200


async def test_successful_logins_are_not_counted(client, make_user):
    user, _ = await make_user()
    for _ in range(12):
        assert (await _login(client, user.email, PASSWORD)).status_code == 200


async def test_parallel_guesses_cannot_slip_past_the_limit(client, make_user):
    user, _ = await make_user()
    rs = await asyncio.gather(*(_login(client, user.email, f"wrong {i}") for i in range(30)))
    assert sorted(r.status_code for r in rs) == [401] * 10 + [429] * 20


async def test_one_ip_cannot_try_many_accounts(client, make_user, monkeypatch):
    monkeypatch.setattr(auth_router, "LOGIN_FAILURES_PER_IP", 3)
    user, _ = await make_user()
    for i in range(3):
        assert (await _login(client, f"u{i}@example.com", PASSWORD)).status_code == 401
    _assert_rate_limited(await _login(client, user.email, PASSWORD), 900)


async def test_many_ips_cannot_guess_one_account(make_user, monkeypatch):
    monkeypatch.setattr(auth_router, "LOGIN_FAILURES_PER_ACCOUNT", 3)
    user, _ = await make_user()
    for i in range(4):
        async with _from_ip(f"203.0.113.{i}") as bot:
            r = await _login(bot, user.email, "wrong password!!")
        if i < 3:
            assert r.status_code == 401
    _assert_rate_limited(r, 900)


@pytest.mark.parametrize("exists", [True, False])
async def test_reset_emails_are_limited_per_address(client, make_user, exists):
    if exists:
        await make_user(email="lan@example.com")
    for email in ("lan@example.com", "LAN@example.com", "lan@example.com"):
        r = await client.post("/auth/password-reset/request", json={"email": email})
        assert r.status_code == 202
    # The same answer whether or not the account exists, and from any IP.
    async with _from_ip("203.0.113.9") as other:
        r = await other.post("/auth/password-reset/request", json={"email": "lan@example.com"})
    _assert_rate_limited(r, 3600)
    assert len(await _outbox_resets()) == (3 if exists else 0)


async def test_one_ip_cannot_send_resets_to_many_addresses(client, monkeypatch):
    monkeypatch.setattr(auth_router, "RESETS_PER_IP", 2)
    for i in range(3):
        r = await client.post("/auth/password-reset/request", json={"email": f"u{i}@example.com"})
        if i < 2:
            assert r.status_code == 202
    _assert_rate_limited(r, 3600)


async def test_one_ip_cannot_mass_register(client, monkeypatch):
    monkeypatch.setattr(auth_router, "REGISTRATIONS_PER_IP", 2)
    for i in range(3):
        body = {"email": f"u{i}@example.com", "password": PASSWORD, "full_name": "Bot"} | TERMS
        r = await client.post("/auth/register", json=body)
        if i < 2:
            assert r.status_code == 201
    _assert_rate_limited(r, 3600)


@pytest.mark.parametrize("command", ["pipeline", "decr"])  # counting, undoing the count
async def test_login_works_while_redis_is_down(client, make_user, monkeypatch, command):
    def down(*args, **kwargs):
        raise RedisConnectionError("redis is down")

    monkeypatch.setattr(redis_client, command, down)
    user, _ = await make_user()
    assert (await _login(client, user.email, PASSWORD)).status_code == 200


@pytest.mark.parametrize(
    ("host", "same_as"),
    [
        ("2001:db8:1:2::1", "2001:db8:1:2:ffff::9"),  # one home or phone owns the whole /64
        ("::ffff:203.0.113.9", "203.0.113.9"),
    ],
)
async def test_addresses_of_one_client_share_a_limit(monkeypatch, host, same_as):
    monkeypatch.setattr(auth_router, "LOGIN_FAILURES_PER_IP", 1)
    async with _from_ip(host) as a, _from_ip(same_as) as b, _from_ip("::ffff:192.0.2.1") as c:
        assert (await _login(a, "x@example.com", PASSWORD)).status_code == 401
        assert (await _login(b, "y@example.com", PASSWORD)).status_code == 429
        assert (await _login(c, "z@example.com", PASSWORD)).status_code == 401


async def test_login_survives_a_proxy_that_sends_no_ip_address(make_user):
    user, _ = await make_user()
    async with _from_ip("203.0.113.9:5123") as client:
        assert (await _login(client, user.email, PASSWORD)).status_code == 200


async def test_login_does_not_hold_a_connection_while_hashing(client, make_user, monkeypatch):
    """A burst of logins would otherwise take every connection in the pool for ~100 ms each."""
    from app.db import engine

    user, _ = await make_user()
    real, checked_out = auth_router.verify_password, []

    def watched(password_hash, password):
        checked_out.append(engine.pool.checkedout())
        return real(password_hash, password)

    monkeypatch.setattr(auth_router, "verify_password", watched)
    assert (await _login(client, user.email, PASSWORD)).status_code == 200
    assert checked_out == [0]


async def test_only_a_few_passwords_are_hashed_at_once(client, make_user, monkeypatch):
    """Each argon2 hash takes 64 MiB; 40 at once in one process was enough to kill it."""
    for limit in ("LOGIN_FAILURES", "LOGIN_FAILURES_PER_IP", "LOGIN_FAILURES_PER_ACCOUNT"):
        monkeypatch.setattr(auth_router, limit, 1_000)
    user, _ = await make_user()
    real, lock = auth_router.verify_password, threading.Lock()
    running, most = 0, 0

    def counted(password_hash, password):
        nonlocal running, most
        with lock:
            running += 1
            most = max(most, running)
        try:
            time.sleep(0.02)  # long enough for the others to pile up
            return real(password_hash, password)
        finally:
            with lock:
                running -= 1

    monkeypatch.setattr(auth_router, "verify_password", counted)
    rs = await asyncio.gather(*(_login(client, user.email, PASSWORD) for _ in range(30)))
    assert {r.status_code for r in rs} == {200}
    assert most <= 4


async def test_password_change_ends_every_other_session(client, make_user):
    user, old_h = await make_user()
    body = {"current_password": PASSWORD, "new_password": "a brand new password"}
    r = await client.post("/me/password", json=body, headers=old_h)
    assert r.status_code == 200, r.text
    new_h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    assert (await client.get("/me", headers=old_h)).status_code == 401
    assert (await client.get("/me", headers=new_h)).status_code == 200
    assert (await _login(client, user.email, "a brand new password")).status_code == 200

    # Within the same second as the token was issued: still signed out.
    assert (await client.post("/auth/logout-all", headers=new_h)).status_code == 204
    assert (await client.get("/me", headers=new_h)).status_code == 401


async def _reset_link(client, user, sent: list[str]) -> str:
    await client.post("/auth/password-reset/request", json={"email": user.email})
    await worker.send_emails()
    return sent[-1]


@pytest.mark.parametrize("secured_by", ["/me/password", "/auth/logout-all"])
async def test_securing_the_account_ends_reset_links_sent_before(
    client, make_user, monkeypatch, secured_by
):
    sent = capture_reset_links(monkeypatch)
    user, h = await make_user()
    old = await _reset_link(client, user, sent)
    body = {"current_password": PASSWORD, "new_password": "a brand new password"}
    assert (await client.post(secured_by, json=body, headers=h)).is_success

    confirm = {"token": old, "new_password": "someone else's password"}
    r = await client.post("/auth/password-reset/confirm", json=confirm)
    assert (r.status_code, r.json()["error"]["code"]) == (422, "INVALID_RESET_TOKEN")
    confirm = {"token": await _reset_link(client, user, sent), "new_password": "one more password"}
    assert (await client.post("/auth/password-reset/confirm", json=confirm)).status_code == 204


def pause_hash(monkeypatch, password: str) -> tuple[asyncio.Event, asyncio.Event]:
    """Stops where this password is hashed for the first time, as if that took long. Returns the
    event that tells it got there, and the one that lets it go on."""
    hashing, go, real = asyncio.Event(), asyncio.Event(), auth_router.in_hash_thread

    async def slow(function, *args):
        if args[-1] == password and not hashing.is_set():
            hashing.set()
            await go.wait()
        return await real(function, *args)

    monkeypatch.setattr(auth_router, "in_hash_thread", slow)
    return hashing, go


async def test_a_password_change_wins_over_a_reset_link_in_use(client, make_user, monkeypatch):
    sent = capture_reset_links(monkeypatch)
    user, h = await make_user()
    thiefs = {"token": await _reset_link(client, user, sent), "new_password": "a thief's password"}
    hashing, go = pause_hash(monkeypatch, "a thief's password")
    using = asyncio.create_task(client.post("/auth/password-reset/confirm", json=thiefs))
    await asyncio.wait_for(hashing.wait(), 5)  # the link was accepted, its password not yet saved
    body = {"current_password": PASSWORD, "new_password": "a brand new password"}
    assert (await client.post("/me/password", json=body, headers=h)).status_code == 200
    go.set()
    assert (await using).status_code == 422
    assert (await _login(client, user.email, "a brand new password")).status_code == 200


async def test_a_reset_wins_over_a_password_change_in_progress(client, make_user, monkeypatch):
    sent = capture_reset_links(monkeypatch)
    user, h = await make_user()
    owners = {"token": await _reset_link(client, user, sent), "new_password": "owner's password"}
    hashing, go = pause_hash(monkeypatch, "a thief's password")
    thiefs = {"current_password": PASSWORD, "new_password": "a thief's password"}
    changing = asyncio.create_task(client.post("/me/password", json=thiefs, headers=h))
    await asyncio.wait_for(hashing.wait(), 5)  # the old password was right, the new one not saved
    assert (await client.post("/auth/password-reset/confirm", json=owners)).status_code == 204
    go.set()
    assert (await changing).status_code == 422
    assert (await _login(client, user.email, "owner's password")).status_code == 200


@pytest.mark.parametrize(
    "secured_by", ["/auth/password-reset/confirm", "/me/password", "/auth/logout-all"]
)
async def test_securing_the_account_ends_a_login_in_progress(
    client, make_user, monkeypatch, secured_by
):
    sent = capture_reset_links(monkeypatch)
    user, h = await make_user()
    body = {"token": await _reset_link(client, user, sent), "current_password": PASSWORD}
    body["new_password"] = "a brand new password"
    hashing, go = pause_hash(monkeypatch, PASSWORD)
    thiefs = asyncio.create_task(_login(client, user.email, PASSWORD))
    await asyncio.wait_for(hashing.wait(), 5)
    assert (await client.post(secured_by, json=body, headers=h)).is_success
    go.set()
    stolen = {"Authorization": f"Bearer {(await thiefs).json().get('access_token')}"}
    assert (await client.get("/me", headers=stolen)).status_code == 401


async def test_a_login_waits_for_a_new_password_being_saved(client, make_user, monkeypatch):
    sent = capture_reset_links(monkeypatch)
    user, _ = await make_user()
    links = [await _reset_link(client, user, sent) for _ in range(2)]
    unused = PasswordResetToken.token_hash == auth_router._token_hash(links[1])
    async with SessionLocal() as session:
        # The last thing a reset does is to end the other links: kept waiting there, its new
        # password is written and not yet committed.
        await session.scalar(select(PasswordResetToken).where(unused).with_for_update())
        body = {"token": links[0], "new_password": "a brand new password"}
        reset = asyncio.create_task(client.post("/auth/password-reset/confirm", json=body))
        await blocked_or_done(reset, 1)
        thiefs = asyncio.create_task(_login(client, user.email, PASSWORD))
        await blocked_or_done(thiefs, 2)
        await session.rollback()
    assert (await reset).status_code == 204
    assert (await thiefs).status_code == 401


async def test_password_change_needs_the_current_password(client, make_user):
    _, h = await make_user()
    body = {"current_password": "not my password", "new_password": "a brand new password"}
    r = await client.post("/me/password", json=body, headers=h)
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "WRONG_PASSWORD"
    assert (await client.get("/me", headers=h)).status_code == 200


@pytest.mark.parametrize(("role", "seconds"), [("customer", 7 * 86400), ("admin", 12 * 3600)])
async def test_staff_sessions_are_shorter_than_customers(client, make_user, role, seconds):
    user, _ = await make_user(role)
    r = await _login(client, user.email, PASSWORD)
    assert r.json()["expires_in"] == seconds
    claims = jwt.decode(r.json()["access_token"], options={"verify_signature": False})
    assert seconds - 1 < claims["exp"] - claims["iat"] <= seconds  # exp is whole seconds


def _issued_earlier(headers: dict, hours: int) -> dict:
    """The same token, had the customer signed in that many hours earlier."""
    token = headers["Authorization"].removeprefix("Bearer ")
    claims = jwt.decode(token, options={"verify_signature": False})
    claims |= {name: claims[name] - hours * 3600 for name in ("iat", "exp")}
    return {"Authorization": f"Bearer {jwt.encode(claims, settings.jwt_secret)}"}


async def test_a_promotion_brings_the_shorter_session_of_staff(client, make_user):
    user, h = await make_user()
    _, admin_h = await make_user("admin")
    recent, old = _issued_earlier(h, 11), _issued_earlier(h, 13)
    assert (await client.get("/me", headers=old)).status_code == 200  # a customer's: 7 days

    r = await client.patch(f"/admin/users/{user.id}", json={"role": "admin"}, headers=admin_h)
    assert r.status_code == 200, r.text
    assert (await client.get("/admin/events", headers=recent)).status_code == 200
    assert (await client.get("/admin/events", headers=old)).status_code == 401


async def test_staff_must_have_verified_their_email(client, make_user):
    """Whoever registered a colleague's address first may not be the colleague."""
    _, admin_h = await make_user("admin")
    email = "colleague@example.com"
    body = {"email": email, "password": PASSWORD, "full_name": "Someone Else"} | TERMS
    user_id = (await client.post("/auth/register", json=body)).json()["id"]

    async def give(role, to=user_id):
        return await client.patch(f"/admin/users/{to}", json={"role": role}, headers=admin_h)

    for role in ("organizer", "admin"):
        r = await give(role)
        assert (r.status_code, r.json()["error"]["code"]) == (409, "INVALID_STATE")
    token = (await _login(client, email, PASSWORD)).json()["access_token"]
    me = await client.get("/me", headers={"Authorization": f"Bearer {token}"})
    assert me.json()["role"] == "customer"
    assert (await give("admin", to=uuid.uuid4())).status_code == 404

    link = {"token": auth_router.verification_token(user_id, email)}
    assert (await client.post("/auth/verify-email", json=link)).status_code == 204
    assert (await give("admin")).status_code == 200

    # Power can always be taken away: the admins app.seed creates never verified an email.
    async with SessionLocal() as session:
        await session.execute(update(User).where(User.id == user_id).values(email_verified_at=None))
        await session.commit()
    assert (await give("customer")).status_code == 200


def capture_verify_links(monkeypatch) -> list[str]:
    """Verification tokens from the emails the worker sends, after checking the link."""
    tokens = []

    def send(to, mail, *rest, **kwargs):
        prefix = re.escape(f"{settings.frontend_url}/verify-email#token=")
        for body in (mail.text, mail.html):
            assert re.search(prefix + r"[\w.-]+", body), body
        tokens.append(re.search(prefix + r"([\w.-]+)", mail.text).group(1))

    monkeypatch.setattr(auth_router, "send_email", send)
    return tokens


async def test_new_customer_verifies_email_before_holding_seats(client, show, monkeypatch):
    from tests.test_booking import hold, seat_map

    sent = capture_verify_links(monkeypatch)
    body = {"email": "lan@example.com", "password": PASSWORD, "full_name": "Lan"} | TERMS
    assert (await client.post("/auth/register", json=body)).status_code == 201
    r = await _login(client, "lan@example.com", PASSWORD)
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert (await client.get("/me", headers=h)).json()["email_verified"] is False

    seat = (await seat_map(client, show))[0]["seat_id"]
    r = await hold(client, h, show, [seat])
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "EMAIL_NOT_VERIFIED"
    r = await client.post(f"/shows/{show}/queue", headers=h)
    assert r.json()["error"]["code"] == "EMAIL_NOT_VERIFIED"

    assert await worker.send_emails() == 1
    [token] = sent
    assert (await client.post("/auth/verify-email", json={"token": token})).status_code == 204
    # The token from before verifying keeps working.
    assert (await client.get("/me", headers=h)).json()["email_verified"] is True
    assert (await hold(client, h, show, [seat])).status_code == 201


async def test_verification_link_can_be_sent_again(client, make_user, monkeypatch):
    sent = capture_verify_links(monkeypatch)
    user, h = await make_user()
    async with SessionLocal() as session:
        await session.execute(
            update(auth_router.User)
            .where(auth_router.User.id == user.id)
            .values(email_verified_at=None)
        )
        await session.commit()
    for _ in range(3):
        r = await client.post("/auth/verify-email/resend", headers=h)
        assert r.status_code == 202
    assert (await client.post("/auth/verify-email/resend", headers=h)).status_code == 429
    assert await worker.send_emails() == 3
    assert len(sent) == 3


async def test_wrong_verification_tokens_are_refused(client, make_user):
    user, h = await make_user()
    other, _ = await make_user()
    bad = [
        "garbage",
        h["Authorization"].removeprefix("Bearer "),  # a login token is not a verification token
        auth_router.verification_token(user.id, other.email),  # someone else's address
        auth_router.verification_token(user.id, user.email, timedelta(seconds=-1)),  # expired
    ]
    for token in bad:
        r = await client.post("/auth/verify-email", json={"token": token})
        assert r.status_code == 422, token
        assert r.json()["error"]["code"] == "INVALID_VERIFICATION_TOKEN"


async def test_users_correct_their_own_name(client, make_user):
    user, h = await make_user()
    r = await client.patch("/me", json={"full_name": "Nguyễn Thị Lan"}, headers=h)
    assert (r.status_code, r.json()["full_name"]) == (200, "Nguyễn Thị Lan")
    me = (await client.get("/me", headers=h)).json()
    assert (me["full_name"], me["email"], me["role"]) == ("Nguyễn Thị Lan", user.email, "customer")
    # Nothing else is theirs to change here.
    r = await client.patch("/me", json={"full_name": "Lan", "role": "admin"}, headers=h)
    assert r.json()["role"] == "customer"
    assert (await client.patch("/me", json={"full_name": ""}, headers=h)).status_code == 422
    assert (await client.patch("/me", json={"full_name": "Lan"})).status_code == 401


@pytest.mark.parametrize(
    "name",
    [
        "Bạn trúng thưởng, mở https://evil.example/x",
        "Xem www.evil.example",
        "Lan evil.com/qua-tang",
        "Lan\x00",
        "Lan \u202egnp.exe",  # turns the text after it around
        " \n ",
    ],
)
async def test_a_name_is_not_a_message(client, make_user, name):
    _, h = await make_user()
    r = await client.patch("/me", json={"full_name": name}, headers=h)
    assert r.status_code == 422
    assert r.json()["error"]["details"]["fields"][0]["loc"] == ["body", "full_name"]
    body = {"email": "x@example.com", "password": PASSWORD, "full_name": name} | TERMS
    assert (await client.post("/auth/register", json=body)).status_code == 422


@pytest.mark.parametrize(
    ("typed", "kept"),
    [
        ("  Nguyễn\r\n\tThị\u00a0 Lan ", "Nguyễn Thị Lan"),
        ("TS.BS.Trần Văn A", "TS.BS.Trần Văn A"),
        ("J.R.R. O'Neil-Smith", "J.R.R. O'Neil-Smith"),
        ("Nguye\u0302\u0303n Lan", "Nguye\u0302\u0303n Lan"),  # accents as macOS types them
    ],
)
async def test_real_names_are_kept_on_one_line(client, make_user, typed, kept):
    _, h = await make_user()
    r = await client.patch("/me", json={"full_name": typed}, headers=h)
    assert (r.status_code, r.json().get("full_name")) == (200, kept)


async def test_mail_to_an_unconfirmed_address_carries_nothing_the_sender_wrote(
    client, make_user, monkeypatch
):
    """Anyone can register with, or change to, a stranger's address: the mail that goes there must
    not be a way to send that stranger a text of one's own from our domain."""
    sent = []
    monkeypatch.setattr(auth_router, "send_email", lambda to, mail, **_: sent.append(mail))
    text = "GỌI NGAY 0900 000 000"
    body = {"email": "stranger@example.com", "password": PASSWORD, "full_name": text} | TERMS
    assert (await client.post("/auth/register", json=body)).status_code == 201
    r = await _login(client, "stranger@example.com", PASSWORD)
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    change = {"email": "another@example.com", "current_password": PASSWORD}
    assert (await client.post("/me/email", json=change, headers=h)).status_code == 202
    reset = {"email": "stranger@example.com"}
    assert (await client.post("/auth/password-reset/request", json=reset)).status_code == 202

    assert await worker.send_emails() == 3
    assert len({mail.subject for mail in sent}) == 3
    for mail in sent:
        assert text not in mail.text + mail.html, mail.subject


COMMON = ["password12", "QWERTYuiop", "aaaaaaaaaa", "1234567890", "0912345678"]


@pytest.mark.parametrize("password", COMMON)
async def test_a_password_everyone_tries_first_is_refused(client, make_user, monkeypatch, password):
    sent = capture_reset_links(monkeypatch)
    user, h = await make_user()
    register = {"email": "lan@example.com", "password": password, "full_name": "Lan"} | TERMS
    change = {"current_password": PASSWORD, "new_password": password}
    reset = {"token": await _reset_link(client, user, sent), "new_password": password}
    for path, body, field in [
        ("/auth/register", register, "password"),
        ("/me/password", change, "new_password"),
        ("/auth/password-reset/confirm", reset, "new_password"),
    ]:
        r = await client.post(path, json=body, headers=h)
        assert r.status_code == 422, path
        assert r.json()["error"]["details"]["fields"][0]["loc"] == ["body", field]
    # Nothing changed, and the link was not used up.
    assert (await _login(client, user.email, PASSWORD)).status_code == 200
    better = reset | {"new_password": "matcha 888"}
    r = await client.post("/auth/password-reset/confirm", json=better)
    assert r.status_code == 204


@pytest.mark.parametrize("password", ["short", *COMMON])
def test_the_first_admin_needs_a_good_password_too(monkeypatch, password):
    monkeypatch.setattr("sys.argv", ["app.seed", "admin", "admin@example.com"])
    monkeypatch.setattr(seed.getpass, "getpass", lambda _: password)
    monkeypatch.setattr(seed, "create_admin", None)  # must not be reached
    with pytest.raises(SystemExit, match="[Pp]assword"):
        seed.main()


@pytest.mark.parametrize("path", ["/me/password", "/auth/password-reset/confirm"])
async def test_the_owner_hears_of_a_new_password(client, make_user, monkeypatch, path):
    links = capture_reset_links(monkeypatch)
    user, h = await make_user()
    body = {"current_password": PASSWORD, "new_password": "a brand new password"}
    if path != "/me/password":
        body = {"token": await _reset_link(client, user, links), "new_password": "a new password"}
    sent = []
    monkeypatch.setattr(auth_router, "send_email", lambda to, mail, **_: sent.append((to, mail)))
    refused = {"current_password": "wrong", "token": "wrong"}
    assert (await client.post(path, json=body | refused, headers=h)).status_code == 422
    assert await worker.send_emails() == 0

    assert (await client.post(path, json=body, headers=h)).is_success
    # Told at the address the account had then, whatever a thief does next.
    async with SessionLocal() as session:
        moved = update(User).where(User.id == user.id).values(email="thief@example.com")
        await session.execute(moved)
        await session.commit()
    assert await worker.send_emails() == 1
    [(to, mail)] = sent
    assert to == user.email and mail.subject == "Mật khẩu EventHub đã được đổi"
    for body in (mail.text, mail.html):
        assert "Nếu không phải bạn" in body and "://" not in body


@pytest.mark.parametrize("missing", ["confirmed", "deliverable"])
async def test_no_word_of_a_new_password_to_an_address_that_may_be_a_strangers(
    client, make_user, missing
):
    user, h = await make_user()
    change = {"email_verified_at": None}
    if missing == "deliverable":
        change = {"email_undeliverable_at": func.now()}
    async with SessionLocal() as session:
        await session.execute(update(User).where(User.id == user.id).values(**change))
        await session.commit()
    body = {"current_password": PASSWORD, "new_password": "a brand new password"}
    assert (await client.post("/me/password", json=body, headers=h)).status_code == 200
    assert await worker.send_emails() == 0


# ---------- consent to the terms (3.6) ----------


async def test_registering_records_which_terms_were_accepted_and_when(client):
    body = {"email": "lan@example.com", "password": PASSWORD, "full_name": "Lan"}
    for refused in ({}, {"terms_version": ""}, {"terms_version": "an older text"}):
        r = await client.post("/auth/register", json=body | refused)
        assert (r.status_code, r.json()["error"]["code"]) == (422, "VALIDATION_ERROR")
        assert "terms_version" in r.text  # the form can point at the box to tick
    async with SessionLocal() as session:
        assert await session.scalar(select(func.count()).select_from(User)) == 0

    r = await client.post("/auth/register", json=body | TERMS)
    assert (r.status_code, r.json()["terms_outdated"]) == (201, False)
    async with SessionLocal() as session:
        user = await session.scalar(select(User))
    assert user.terms_version == settings.terms_version
    assert datetime.now(UTC) - user.terms_accepted_at < timedelta(minutes=1)


async def test_new_terms_must_be_accepted_again(client, make_user, monkeypatch):
    user, h = await make_user()
    assert (await client.get("/me", headers=h)).json()["terms_outdated"] is True  # never asked

    r = await client.post("/me/terms", json=TERMS, headers=h)
    assert (r.status_code, r.json()["terms_outdated"]) == (200, False)

    monkeypatch.setattr(settings, "terms_version", "2027-01")
    assert (await client.get("/me", headers=h)).json()["terms_outdated"] is True
    # A page left open shows the old text: accepting that is not accepting the new one.
    assert (await client.post("/me/terms", json=TERMS, headers=h)).status_code == 422
    r = await client.post("/me/terms", json={"terms_version": "2027-01"}, headers=h)
    assert r.json()["terms_outdated"] is False
    async with SessionLocal() as session:
        assert (await session.get(User, user.id)).terms_version == "2027-01"
    assert (await client.post("/me/terms", json=TERMS)).status_code == 401
