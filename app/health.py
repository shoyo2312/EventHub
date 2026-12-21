import asyncio

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.config import settings
from app.db import engine, redis_client

router = APIRouter(tags=["health"])


@router.get("/health/live")
async def live() -> dict:
    return {"status": "ok", "release": settings.release}


async def _database() -> None:
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))


async def _check(probe) -> str:
    try:
        async with asyncio.timeout(1):
            await probe()
        return "ok"
    except Exception:
        return "error"


@router.get("/health/ready")
async def ready() -> JSONResponse:
    db, cache = await asyncio.gather(_check(_database), _check(redis_client.ping))
    checks = {"database": db, "redis": cache}
    # Only PostgreSQL takes an instance out of rotation: without Redis, tickets still sell
    # (only the waiting room stops), and every instance shares the same Redis anyway.
    if db != "ok":
        return JSONResponse({"status": "error", "checks": checks}, status_code=503)
    return JSONResponse({"status": "ok" if cache == "ok" else "degraded", "checks": checks})
