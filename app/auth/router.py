import base64
import hashlib
import hmac
import json
import secrets
import time
import uuid
from datetime import UTC, datetime, timedelta
from functools import partial
from ipaddress import IPv6Address, ip_address

import jwt
from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.datastructures import Headers
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import (
    DUMMY_HASH,
    NewPassword,
    create_access_token,
    get_current_user,
    hash_password,
    in_hash_thread,
    token_seconds,
    verify_password,
)
from app.captcha import verify_captcha
from app.config import settings
from app.db import get_session, rate_limit, rate_limit_undo
from app.errors import AppError, validation_error
from app.mailer import render, send_email
from app.models import Outbox, PasswordResetToken, User
from app.schemas import PersonName

router = APIRouter(tags=["auth"])

# Links in emails carry their token after the #: a browser never sends that part to a server, so it
# is in no log and no Referer header.
RESET_TOKEN_TTL = timedelta(minutes=30)

# US-32. The limits per IP are loose because mobile carriers and campuses put many customers
# behind one address; successful logins are not counted for the same reason.
LOGIN_WINDOW = 15 * 60
LOGIN_FAILURES = 10  # per account and IP, so guessing does not lock the owner out elsewhere
LOGIN_FAILURES_PER_IP = 100
LOGIN_FAILURES_PER_ACCOUNT = 50  # from all IPs together
RESET_WINDOW = REGISTER_WINDOW = 60 * 60
RESETS_PER_EMAIL = 3
RESETS_PER_IP = 30
VERIFY_TOKEN_TTL = timedelta(hours=24)
VERIFY_WINDOW = 60 * 60
VERIFY_RESENDS = 3
PASSWORD_CHANGE_WINDOW = 15 * 60
PASSWORD_CHANGES = 10
EMAIL_CHANGE_WINDOW = 60 * 60
EMAIL_CHANGES = 5  # each may be a guess at the password, or a mail to a stranger
REGISTRATIONS_PER_IP = 30


class TermsIn(BaseModel):
    terms_version: str = Field(min_length=1, max_length=50)  # of the text the customer was shown


class RegisterIn(TermsIn):
    email: EmailStr
    password: NewPassword
    full_name: PersonName


class ProfileIn(BaseModel):
    full_name: PersonName


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    full_name: str
    role: str
    # Emails to this address bounce: the frontend asks for another one, and points to the
    # tickets in the app.
    email_undeliverable: bool
    email_verified: bool  # needed to queue or hold seats
    terms_outdated: bool  # the frontend shows the current terms and asks to accept them


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


class ResetRequestIn(BaseModel):
    email: EmailStr


class ResetConfirmIn(BaseModel):
    token: str = Field(min_length=1, max_length=200)
    new_password: NewPassword


class VerifyEmailIn(BaseModel):
    token: str = Field(min_length=1, max_length=1000)


class EmailChangeIn(BaseModel):
    email: EmailStr
    current_password: str = Field(max_length=128)


class PasswordChangeIn(BaseModel):
    current_password: str = Field(max_length=128)
    new_password: NewPassword


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _email_key(email: str) -> str:
    """Names an account in Redis: same case folding as _find_by_email, bounded, not readable."""
    return hashlib.sha256(email.lower().encode()).hexdigest()


def client_ip(request: Request) -> str:
    """The caller's address. Behind a proxy it is only right if uvicorn trusts that proxy
    (FORWARDED_ALLOW_IPS); reading X-Forwarded-For here would let callers forge it."""
    if request.client is None:
        return "unknown"
    try:
        ip = ip_address(request.client.host)
    except ValueError:  # whatever a misconfigured proxy sent
        return request.client.host
    if isinstance(ip, IPv6Address):
        if ip.ipv4_mapped:
            return str(ip.ipv4_mapped)
        return ip.exploded[:19]  # the /64: one client can use every address in it
    return str(ip)


async def _check_captcha(request: Request, token: str, action: str) -> None:
    # The full address, not client_ip's /64: Cloudflare compares it with who solved it.
    await verify_captcha(token, request.client and request.client.host, action)


def _email_taken() -> AppError:
    return AppError(409, "EMAIL_TAKEN", "This email is already registered.")


def _invalid_link() -> AppError:
    return AppError(
        422, "INVALID_VERIFICATION_TOKEN", "Verification link is wrong, expired or outdated."
    )


def _check_terms(version: str) -> None:
    """Consent counts only for the text in force. A page left open may still show an older one."""
    if version != settings.terms_version:
        raise validation_error(
            "The terms have changed. Please read and accept the current version.",
            [{"loc": ["body", "terms_version"], "message": "not the current version"}],
        )


async def _find_by_email(session: AsyncSession, email: str) -> User | None:
    return await session.scalar(select(User).where(func.lower(User.email) == email.lower()))


@router.post("/auth/register", status_code=201, response_model=UserOut)
async def register(
    body: RegisterIn,
    request: Request,
    captcha_token: str = Header(default=""),
    session: AsyncSession = Depends(get_session),
) -> User:
    await rate_limit(f"register:ip:{client_ip(request)}", REGISTRATIONS_PER_IP, REGISTER_WINDOW)
    _check_terms(body.terms_version)  # first: a CAPTCHA token works only once
    await _check_captcha(request, captcha_token, "register")
    user = User(
        email=body.email,
        password_hash=await in_hash_thread(hash_password, body.password),
        full_name=body.full_name,
        role="customer",  # organizer and admin are granted by an admin, never self-assigned
        terms_version=body.terms_version,
        terms_accepted_at=datetime.now(UTC),
    )
    session.add(user)
    try:
        await session.flush()
    except IntegrityError as exc:
        raise _email_taken() from exc
    # Same transaction: no account is left without its verification email.
    session.add(_verification_requested(user))
    await session.commit()
    return user


# ---------- email verification (3.3) ----------


def _verify_key() -> str:
    # Its own key, so a login token can never pass as a verification token, nor the reverse.
    return settings.jwt_secret + ":verify-email"


def verification_token(user_id: uuid.UUID, email: str, ttl: timedelta = VERIFY_TOKEN_TTL) -> str:
    """No table: verifying twice does no harm. The email is in it, so a link sent to an address
    the account no longer has does not verify the new one."""
    claims = {"sub": str(user_id), "email": email, "exp": datetime.now(UTC) + ttl}
    return jwt.encode(claims, _verify_key(), algorithm="HS256")


def _verification_requested(user: User) -> Outbox:
    payload = {"user_id": str(user.id)}
    return Outbox(event_type="EmailVerificationRequested", aggregate_id=user.id, payload=payload)


async def email_verification(session: AsyncSession, event: Outbox) -> partial | None:
    """Outbox handler for EmailVerificationRequested."""
    user = await session.get(User, uuid.UUID(event.payload["user_id"]))
    if user.email_verified_at is not None:
        return None
    link = f"{settings.frontend_url}/verify-email#token={verification_token(user.id, user.email)}"
    mail = render("verify_email", link=link)
    # Each attempt has other content (a new token), so it needs its own key (#141).
    key = f"outbox-{event.id}-{event.attempts}"
    return partial(send_email, user.email, mail, idempotency_key=key)


@router.post("/auth/verify-email", status_code=204)
async def verify_email(
    body: VerifyEmailIn, session: AsyncSession = Depends(get_session)
) -> Response:
    try:
        claims = jwt.decode(body.token, _verify_key(), algorithms=["HS256"])
        user_id, email = uuid.UUID(claims["sub"]), str(claims["email"])
    except (jwt.PyJWTError, KeyError, ValueError):
        user_id = email = None
    verified = user_id and await session.scalar(
        update(User)
        .where(User.id == user_id, func.lower(User.email) == email.lower())
        .values(email_verified_at=func.coalesce(User.email_verified_at, func.now()))
        .returning(User.id)
    )
    if not verified:
        raise _invalid_link()
    await session.commit()
    return Response(status_code=204)


@router.post("/auth/verify-email/resend", status_code=202)
async def resend_verification(
    user: User = Depends(get_current_user), session: AsyncSession = Depends(get_session)
) -> Response:
    await rate_limit(f"verify-resend:{user.id}", VERIFY_RESENDS, VERIFY_WINDOW)
    if user.email_verified_at is None:
        session.add(_verification_requested(user))
        await session.commit()
    return Response(status_code=202)


@router.post("/auth/token", response_model=TokenOut)
async def login(
    request: Request,
    form: OAuth2PasswordRequestForm = Depends(),
    session: AsyncSession = Depends(get_session),
) -> TokenOut:
    ip, email = client_ip(request), _email_key(form.username)
    # Counted before the password check, so parallel guesses cannot all pass; a success is
    # taken back out below. Narrowest first: a blocked IP adds nothing to the account's counter.
    counted = [
        await rate_limit(f"login:pair:{ip}:{email}", LOGIN_FAILURES, LOGIN_WINDOW),
        await rate_limit(f"login:ip:{ip}", LOGIN_FAILURES_PER_IP, LOGIN_WINDOW),
        await rate_limit(f"login:email:{email}", LOGIN_FAILURES_PER_ACCOUNT, LOGIN_WINDOW),
    ]
    asked = datetime.now(UTC)
    user = await _find_by_email(session, form.username)
    await session.commit()  # hand the connection back before the slow hash
    ok = await in_hash_thread(
        verify_password, user.password_hash if user else DUMMY_HASH, form.password
    )
    wrong = AppError(401, "INVALID_CREDENTIALS", "Wrong email or password.")
    if user is None or not ok:
        raise wrong
    # A new password may have been saved during the slow hash, or be about to be: the lock waits for
    # one not committed yet. The old password signs nobody in after that.
    same = select(User.id).where(User.id == user.id, User.password_hash == user.password_hash)
    if await session.scalar(same.with_for_update(read=True)) is None:
        raise wrong
    await session.commit()
    await rate_limit_undo(*counted)
    return _token_out(user, asked)


def _token_out(user: User, asked: datetime | None = None) -> TokenOut:
    return TokenOut(
        access_token=create_access_token(user.id, user.role, asked),
        expires_in=token_seconds(user.role),
    )


@router.post("/auth/password-reset/request", status_code=202)
async def request_password_reset(
    body: ResetRequestIn,
    request: Request,
    captcha_token: str = Header(default=""),
    session: AsyncSession = Depends(get_session),
) -> Response:
    # Counted whether or not the email exists, so a 429 does not reveal accounts either.
    await rate_limit(f"reset:ip:{client_ip(request)}", RESETS_PER_IP, RESET_WINDOW)
    # Before the limit per address, which a script could otherwise use up for its owner.
    await _check_captcha(request, captcha_token, "password-reset")
    await rate_limit(f"reset:email:{_email_key(body.email)}", RESETS_PER_EMAIL, RESET_WINDOW)
    # Same response whether or not the email exists, so accounts cannot be discovered.
    user = await _find_by_email(session, body.email)
    if user is not None:
        # Through the outbox, so a mail server error is retried instead of lost (#15).
        payload = {"user_id": str(user.id)}
        session.add(
            Outbox(event_type="PasswordResetRequested", aggregate_id=user.id, payload=payload)
        )
        await session.commit()
    return Response(status_code=202)


async def email_password_reset(session: AsyncSession, event: Outbox) -> partial:
    """Outbox handler for PasswordResetRequested. The token is made here, never stored in the
    outbox: each attempt mails a new link. Its hash is saved before the email goes out, so a link
    that arrives works, even if the mail server's answer got lost."""
    user = await session.get(User, uuid.UUID(event.payload["user_id"]))
    token = secrets.token_urlsafe(32)
    session.add(
        PasswordResetToken(
            user_id=user.id,
            token_hash=_token_hash(token),
            expires_at=datetime.now(UTC) + RESET_TOKEN_TTL,
        )
    )
    link = f"{settings.frontend_url}/reset-password#token={token}"
    mail = render("password_reset", link=link)
    # Each attempt has other content (a new token), so it needs its own key (#141).
    key = f"outbox-{event.id}-{event.attempts}"
    return partial(send_email, user.email, mail, idempotency_key=key)


@router.post("/auth/password-reset/confirm", status_code=204)
async def confirm_password_reset(
    body: ResetConfirmIn, session: AsyncSession = Depends(get_session)
) -> Response:
    # One conditional UPDATE: two concurrent uses of the same token cannot both succeed.
    link = (
        await session.execute(
            update(PasswordResetToken)
            .where(
                PasswordResetToken.token_hash == _token_hash(body.token),
                PasswordResetToken.used_at.is_(None),
                PasswordResetToken.expires_at > func.now(),
            )
            .values(used_at=func.now())
            .returning(PasswordResetToken.user_id, PasswordResetToken.created_at)
        )
    ).first()
    invalid = AppError(422, "INVALID_RESET_TOKEN", "Reset link is wrong, expired or already used.")
    if link is None:
        raise invalid
    new_hash = await in_hash_thread(hash_password, body.new_password)
    # A password change or a sign-out everywhere ends older links, as it ends access tokens (#17).
    # Checked by the UPDATE itself, so one that happens during the slow hash counts too.
    user = await session.scalar(
        update(User)
        .where(
            User.id == link.user_id,
            or_(User.tokens_valid_after.is_(None), User.tokens_valid_after <= link.created_at),
        )
        .values(password_hash=new_hash, tokens_valid_after=datetime.now(UTC))
        .returning(User)
    )
    if user is None:
        raise invalid
    _tell_of_new_password(session, user)
    # Any other outstanding links for this account stop working too.
    await session.execute(
        update(PasswordResetToken)
        .where(PasswordResetToken.user_id == user.id, PasswordResetToken.used_at.is_(None))
        .values(used_at=func.now())
    )
    await session.commit()
    return Response(status_code=204)


def _hears_from_us(user: User) -> bool:
    """Not an address that bounces, or that never was confirmed: perhaps a stranger's."""
    return user.email_verified_at is not None and user.email_undeliverable_at is None


def _tell_of_new_password(session: AsyncSession, user: User) -> None:
    if _hears_from_us(user):
        # The address of now: whoever took the account over may change that next.
        payload = {"user_id": str(user.id), "email": user.email}
        session.add(Outbox(event_type="PasswordChanged", aggregate_id=user.id, payload=payload))


async def password_changed(session: AsyncSession, event: Outbox) -> partial:
    """Outbox handler for PasswordChanged, in case it was not the owner."""
    user = await session.get(User, uuid.UUID(event.payload["user_id"]))
    mail = render("password_changed", name=user.full_name)
    key = f"outbox-{event.id}"
    return partial(send_email, event.payload["email"], mail, idempotency_key=key)


# ---------- Resend webhook (#142) ----------

SIGNATURE_MAX_AGE = 5 * 60  # seconds, as for SePay's webhook


def _verify_svix(secret: str, headers: Headers, body: bytes) -> bool:
    """Resend signs webhooks the Svix way: HMAC-SHA256 of "{id}.{timestamp}.{raw body}"."""
    msg_id, ts = headers.get("svix-id", ""), headers.get("svix-timestamp", "")
    digits = len(ts) <= 12 and ts.isdecimal()  # as for SePay: anyone can send thousands
    if not (digits and abs(time.time() - int(ts)) <= SIGNATURE_MAX_AGE):
        return False
    key = base64.b64decode(secret.removeprefix("whsec_"))
    mac = hmac.new(key, f"{msg_id}.{ts}.".encode() + body, hashlib.sha256).digest()
    want = base64.b64encode(mac)
    sent = headers.get("svix-signature", "").split()  # several while a secret is being rotated
    return any(hmac.compare_digest(want, s.removeprefix("v1,").encode()) for s in sent)


def _undeliverable(event: dict) -> bool:
    if event.get("type") in ("email.complained", "email.suppressed"):
        return True
    # A Temporary bounce (mailbox full, server down) may work next time.
    bounce = (event.get("data") or {}).get("bounce") or {}
    return event.get("type") == "email.bounced" and bounce.get("type") == "Permanent"


@router.post("/webhooks/resend", status_code=204)
async def resend_webhook(
    request: Request, session: AsyncSession = Depends(get_session)
) -> Response:
    body = await request.body()  # raw bytes: re-serialized JSON would not match the signature
    secret = settings.resend_webhook_secret
    if not (secret and _verify_svix(secret, request.headers, body)):
        raise AppError(401, "INVALID_SIGNATURE", "Webhook signature is invalid or expired.")
    event = json.loads(body)
    if _undeliverable(event):
        addresses = [a.lower() for a in (event.get("data") or {}).get("to", [])]
        await session.execute(
            update(User)
            .where(func.lower(User.email).in_(addresses), User.email_undeliverable_at.is_(None))
            .values(email_undeliverable_at=func.now())
        )
        await session.commit()
    return Response(status_code=204)


@router.get("/me", response_model=UserOut)
async def me(user: User = Depends(get_current_user)) -> User:
    return user


@router.patch("/me", response_model=UserOut)
async def update_me(
    body: ProfileIn,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> User:
    """Customers may correct the personal data held about them (roadmap 7.2)."""
    user.full_name = body.full_name
    await session.commit()
    await session.refresh(user)
    return user


@router.post("/me/terms", response_model=UserOut)
async def accept_terms(
    body: TermsIn,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> User:
    _check_terms(body.terms_version)
    if user.terms_outdated:  # accepting twice keeps the first time, the one that counts
        user.terms_version, user.terms_accepted_at = body.terms_version, datetime.now(UTC)
        await session.commit()
        await session.refresh(user)
    return user


def _wrong_password() -> AppError:
    return AppError(422, "WRONG_PASSWORD", "The current password is wrong.")


async def _check_password(session: AsyncSession, user: User, password: str) -> None:
    """For what a borrowed, signed-in phone must not be enough for. Commits."""
    await session.commit()  # hand the connection back before the slow hash
    if not await in_hash_thread(verify_password, user.password_hash, password):
        raise _wrong_password()


# ---------- changing the email: nothing changes until the new address confirms ----------


def _change_email_key() -> str:
    return settings.jwt_secret + ":change-email"  # its own, as _verify_key has


def change_email_token(
    user_id: uuid.UUID, old: str, new: str, asked: float, ttl: timedelta = VERIFY_TOKEN_TTL
) -> str:
    """`asked` is when the owner asked, not when this is made: see confirm_email_change."""
    expires = datetime.now(UTC) + ttl
    claims = {"sub": str(user_id), "old": old, "new": new, "iat": asked, "exp": expires}
    return jwt.encode(claims, _change_email_key(), algorithm="HS256")


@router.post("/me/email", status_code=202)
async def change_email(
    body: EmailChangeIn,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> Response:
    asked = datetime.now(UTC).timestamp()  # before the slow hash, in case the password changes
    await rate_limit(f"email-change:{user.id}", EMAIL_CHANGES, EMAIL_CHANGE_WINDOW)
    await _check_password(session, user, body.current_password)
    if body.email.lower() == user.email.lower():
        raise validation_error(
            "This is already your email.", [{"loc": ["body", "email"], "message": "unchanged"}]
        )
    if await _find_by_email(session, body.email) is not None:
        raise _email_taken()
    payload = {"user_id": str(user.id), "old": user.email, "new": body.email, "asked": asked}
    session.add(Outbox(event_type="EmailChangeRequested", aggregate_id=user.id, payload=payload))
    await session.commit()
    return Response(status_code=202)


async def email_change_link(session: AsyncSession, event: Outbox) -> partial:
    """Outbox handler for EmailChangeRequested: to the new address."""
    payload = event.payload
    user = await session.get(User, uuid.UUID(payload["user_id"]))
    token = change_email_token(user.id, payload["old"], payload["new"], payload["asked"])
    link = f"{settings.frontend_url}/change-email#token={token}"
    mail = render("change_email", link=link)
    # Each attempt has other content (a new token), so it needs its own key (#141).
    key = f"outbox-{event.id}-{event.attempts}"
    return partial(send_email, payload["new"], mail, idempotency_key=key)


async def email_changed(session: AsyncSession, event: Outbox) -> partial:
    """Outbox handler for EmailChanged: to the old address, in case it was not the owner."""
    user = await session.get(User, uuid.UUID(event.payload["user_id"]))
    mail = render("email_changed", name=user.full_name)
    key = f"outbox-{event.id}"
    return partial(send_email, event.payload["old"], mail, idempotency_key=key)


@router.post("/auth/change-email/confirm", status_code=204)
async def confirm_email_change(
    body: VerifyEmailIn, session: AsyncSession = Depends(get_session)
) -> Response:
    """Public: the link may be opened on a device that is not signed in."""
    try:
        claims = jwt.decode(body.token, _change_email_key(), algorithms=["HS256"])
        user_id, asked = uuid.UUID(claims["sub"]), float(claims["iat"])
        old, new = str(claims["old"]), str(claims["new"])
    except (jwt.PyJWTError, KeyError, ValueError, TypeError):
        raise _invalid_link() from None
    user = await session.get(User, user_id, with_for_update=True)
    if user is None:
        raise _invalid_link()
    if user.email == new:  # the link was opened twice
        return Response(status_code=204)
    # Whoever knew the password may have asked before the owner changed it or signed out
    # everywhere: that ends the request, as it ends access tokens (#17).
    ended = user.tokens_valid_after and asked < user.tokens_valid_after.timestamp()
    if ended or user.email != old:
        raise _invalid_link()
    if _hears_from_us(user):
        payload = {"user_id": str(user.id), "old": old}
        session.add(Outbox(event_type="EmailChanged", aggregate_id=user.id, payload=payload))
    # Whoever reads the old mailbox must not be able to set a new password.
    await session.execute(
        update(PasswordResetToken)
        .where(PasswordResetToken.user_id == user_id, PasswordResetToken.used_at.is_(None))
        .values(used_at=func.now())
    )
    user.email, user.email_verified_at, user.email_undeliverable_at = new, func.now(), None
    try:
        await session.commit()
    except IntegrityError as exc:  # someone registered it since
        raise _email_taken() from exc
    return Response(status_code=204)


@router.post("/me/password", response_model=TokenOut)
async def change_password(
    body: PasswordChangeIn,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> TokenOut:
    """Changes the password and signs out every other device (#17). Returns this device's new
    token."""
    await rate_limit(f"password-change:{user.id}", PASSWORD_CHANGES, PASSWORD_CHANGE_WINDOW)
    await _check_password(session, user, body.current_password)
    new_hash = await in_hash_thread(hash_password, body.new_password)
    # Only over the password checked above: the owner may have reset it during the slow hashes.
    changed = await session.scalar(
        update(User)
        .where(User.id == user.id, User.password_hash == user.password_hash)
        .values(password_hash=new_hash, tokens_valid_after=datetime.now(UTC))
        .returning(User.id)
    )
    if changed is None:
        raise _wrong_password()
    _tell_of_new_password(session, user)
    await session.commit()
    return _token_out(user)  # issued after tokens_valid_after, so it stays valid


@router.post("/auth/logout-all", status_code=204)
async def logout_all(
    user: User = Depends(get_current_user), session: AsyncSession = Depends(get_session)
) -> Response:
    """Signs out every device, this one included."""
    await session.execute(
        update(User).where(User.id == user.id).values(tokens_valid_after=datetime.now(UTC))
    )
    await session.commit()
    return Response(status_code=204)
