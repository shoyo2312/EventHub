import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from fastapi import Depends
from fastapi.concurrency import run_in_threadpool
from fastapi.security import OAuth2PasswordBearer
from pydantic import AfterValidator, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import get_session
from app.errors import AppError, forbidden
from app.models import User

# The passwords of 10 characters and more, in lower case, among the 100,000 most used in leaks
# (NCSC and Have I Been Pwned; the copy in SecLists, MIT). Digits only, as phone numbers are, is
# refused by a rule instead.
_COMMON = frozenset(Path(__file__).with_name("common_passwords.txt").read_text().split())


def check_new_password(password: str) -> str:
    """Only for a password being chosen: one chosen before this rule must still sign in."""
    if password.isdigit() or password.lower() in _COMMON:
        raise ValueError("this password is too easy to guess")
    return password


NewPassword = Annotated[
    str, Field(min_length=10, max_length=128), AfterValidator(check_new_password)
]

_hasher = PasswordHasher()
# Verified against when the email is unknown, so a wrong email takes as long as a wrong password.
DUMMY_HASH = _hasher.hash("timing-equalizer")

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/token", auto_error=False)


# Each hash takes 64 MiB, and the thread pool would run 40 at once: 2.5 GB in one process.
_hashing = asyncio.Semaphore(4)


async def in_hash_thread(function, *args):
    """Runs hash_password or verify_password off the event loop, a few at a time."""
    async with _hashing:
        return await run_in_threadpool(function, *args)


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def token_seconds(role: str) -> int:
    return (
        settings.jwt_expires_seconds if role == "customer" else settings.jwt_staff_expires_seconds
    )


def create_access_token(user_id: uuid.UUID, role: str, asked: datetime | None = None) -> str:
    """`asked`: when the password was given. Checking it takes a while, and a sign-out everywhere
    meanwhile must end this token too."""
    issued = asked or datetime.now(UTC)
    expires = issued + timedelta(seconds=token_seconds(role))
    # iat to the microsecond, not PyJWT's whole seconds: signing out everywhere must also end
    # a token issued earlier in that same second.
    claims = {"sub": str(user_id), "iat": issued.timestamp(), "exp": expires}
    return jwt.encode(claims, settings.jwt_secret, algorithm="HS256")


def _unauthenticated() -> AppError:
    return AppError(401, "UNAUTHENTICATED", "Missing, invalid or expired access token.")


def _claims(token: str | None) -> tuple[uuid.UUID, float] | None:
    """The user id and issue time of a validly signed, unexpired access token."""
    try:
        claims = jwt.decode(token or "", settings.jwt_secret, algorithms=["HS256"])
        return uuid.UUID(claims["sub"]), float(claims["iat"])
    except (jwt.PyJWTError, KeyError, ValueError, TypeError):
        return None


def token_claims(token: str | None = Depends(oauth2_scheme)) -> tuple[uuid.UUID, float]:
    """The caller's id and the token's issue time, for check_verified_customer."""
    if (claims := _claims(token)) is None:
        raise _unauthenticated()
    return claims


def token_user_id(claims: tuple[uuid.UUID, float] = Depends(token_claims)) -> uuid.UUID:
    """The caller's id from the token's signature alone. Reads nothing, so a sign-out or a role
    change applies only when the token expires: for the queue poll, not for anything it buys."""
    return claims[0]


def _still_valid(user: User | None, issued: float) -> User | None:
    if user is None or (user.tokens_valid_after and issued < user.tokens_valid_after.timestamp()):
        return None
    # exp was set for the role at sign-in. After a promotion, the shorter limit of staff applies.
    if datetime.now(UTC).timestamp() - issued > token_seconds(user.role):
        return None
    return user


async def get_optional_user(
    token: str | None = Depends(oauth2_scheme), session: AsyncSession = Depends(get_session)
) -> User | None:
    """The caller, or None when there is no usable token. Public endpoints treat a stale
    token as anonymous; get_current_user turns None into 401."""
    if (claims := _claims(token)) is None:
        return None
    user_id, issued = claims
    # Read from the database on every request, so a role change or a sign-out applies at once.
    return _still_valid(await session.get(User, user_id), issued)


async def get_current_user(user: User | None = Depends(get_optional_user)) -> User:
    if user is None:
        raise _unauthenticated()
    return user


def require_role(*roles: str):
    async def dependency(user: User = Depends(get_current_user)) -> User:
        if user.role not in roles:
            raise forbidden()
        return user

    return dependency


_customer = require_role("customer")


async def verified_customer(user: User = Depends(_customer)) -> User:
    """A customer whose email is verified: tickets go to that address (3.3)."""
    if user.email_verified_at is None:
        raise AppError(
            403, "EMAIL_NOT_VERIFIED", "Verify your email first, with the link we sent to it."
        )
    return user


async def check_verified_customer(user: User | None, issued: float) -> User:
    """verified_customer, for a user the caller has just read itself."""
    return await verified_customer(
        await _customer(await get_current_user(_still_valid(user, issued)))
    )
