import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from fastapi import Depends
from fastapi.concurrency import run_in_threadpool
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import get_session
from app.errors import AppError, forbidden
from app.models import User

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


def create_access_token(user_id: uuid.UUID, role: str) -> str:
    now = datetime.now(UTC)
    expires = now + timedelta(seconds=token_seconds(role))
    # iat to the microsecond, not PyJWT's whole seconds: signing out everywhere must also end
    # a token issued earlier in that same second.
    claims = {"sub": str(user_id), "iat": now.timestamp(), "exp": expires}
    return jwt.encode(claims, settings.jwt_secret, algorithm="HS256")


def _unauthenticated() -> AppError:
    return AppError(401, "UNAUTHENTICATED", "Missing, invalid or expired access token.")


async def get_optional_user(
    token: str | None = Depends(oauth2_scheme), session: AsyncSession = Depends(get_session)
) -> User | None:
    """The caller, or None when there is no usable token. Public endpoints treat a stale
    token as anonymous; get_current_user turns None into 401."""
    if token is None:
        return None
    try:
        claims = jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
        user_id, issued = uuid.UUID(claims["sub"]), float(claims["iat"])
    except (jwt.PyJWTError, KeyError, ValueError, TypeError):
        return None
    # Read from the database on every request, so a role change or a sign-out applies at once.
    user = await session.get(User, user_id)
    if user is None or (user.tokens_valid_after and issued < user.tokens_valid_after.timestamp()):
        return None
    return user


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
