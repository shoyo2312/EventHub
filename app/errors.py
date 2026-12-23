"""One error body for the whole API (docs/api.md section 1.1)."""

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from redis.exceptions import RedisError
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from starlette.exceptions import HTTPException

log = logging.getLogger("eventhub")

_HTTP_CODES = {
    401: "UNAUTHENTICATED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    503: "SERVICE_UNAVAILABLE",
}
# PostgreSQL is busy, not broken: lock wait too long, statement too long, out of connections.
# Or it is away: shutting down or starting (57P..), no connection to it (08...).
_BUSY_SQLSTATES = ("55P03", "57014", "53300", "57P", "08")


class AppError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ):
        super().__init__(message)
        self.status, self.code, self.message, self.details = status, code, message, details
        self.headers = headers


def not_found(what: str = "Resource") -> AppError:
    return AppError(404, "NOT_FOUND", f"{what} not found.")


def forbidden(message: str = "You are not allowed to do this.") -> AppError:
    return AppError(403, "FORBIDDEN", message)


def invalid_state(message: str) -> AppError:
    return AppError(409, "INVALID_STATE", message)


def show_cancelled() -> AppError:
    return AppError(409, "SHOW_CANCELLED", "This show has been cancelled.")


def validation_error(message: str, fields: list[dict[str, Any]] | None = None) -> AppError:
    return AppError(422, "VALIDATION_ERROR", message, {"fields": fields or []})


def idempotency_key_reused() -> AppError:
    return validation_error(
        "This Idempotency-Key was already used for a different request.",
        [{"loc": ["header", "Idempotency-Key"], "message": "already used"}],
    )


def _body(code: str, message: str, details: dict[str, Any] | None = None) -> dict:
    error: dict[str, Any] = {"code": code, "message": message}
    if details is not None:
        error["details"] = details
    return {"error": error}


def install(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError) -> JSONResponse:
        body = _body(exc.code, exc.message, exc.details)
        return JSONResponse(body, status_code=exc.status, headers=exc.headers)

    @app.exception_handler(RedisError)
    async def _redis_down(_: Request, exc: RedisError) -> JSONResponse:
        # Only the waiting room needs Redis; caching and rate limits carry on without it.
        body = _body("SERVICE_UNAVAILABLE", "The waiting room is unavailable. Please try again.")
        return JSONResponse(body, status_code=503)

    @app.exception_handler(PoolTimeoutError)
    @app.exception_handler(TimeoutError)  # command_timeout in app/db.py
    @app.exception_handler(DBAPIError)
    async def _database(_: Request, exc: Exception) -> JSONResponse:
        sqlstate = getattr(getattr(exc, "orig", None), "sqlstate", None) or ""
        if sqlstate.startswith("22"):  # a value PostgreSQL cannot store, e.g. a NUL in text
            body = _body("VALIDATION_ERROR", "Request is invalid.", {"fields": []})
            return JSONResponse(body, status_code=422)
        if (
            isinstance(exc, PoolTimeoutError | TimeoutError)
            or exc.connection_invalidated  # lost since the last query
            or sqlstate.startswith(_BUSY_SQLSTATES)
        ):
            log.warning("PostgreSQL is busy or away: %r", getattr(exc, "orig", exc))
            body = _body("SERVICE_UNAVAILABLE", "We are busy right now. Please try again.")
            return JSONResponse(body, status_code=503, headers={"Retry-After": "2"})
        raise exc  # a real bug: a 500 with its traceback in the log

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        fields = [{"loc": [str(p) for p in e["loc"]], "message": e["msg"]} for e in exc.errors()]
        body = _body("VALIDATION_ERROR", "Request is invalid.", {"fields": fields})
        return JSONResponse(body, status_code=422)

    @app.exception_handler(HTTPException)
    async def _http(_: Request, exc: HTTPException) -> JSONResponse:
        code = _HTTP_CODES.get(exc.status_code, "ERROR")
        return JSONResponse(
            _body(code, str(exc.detail)), status_code=exc.status_code, headers=exc.headers
        )

    # Any other exception: observability.RequestMiddleware logs it and answers 500.
