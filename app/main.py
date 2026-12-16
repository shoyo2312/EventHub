from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI

from app import errors, health
from app.admin.router import router as admin_router
from app.auth.router import router as auth_router
from app.booking.router import router as booking_router
from app.catalog.router import router as catalog_router
from app.db import engine, redis_client
from app.payments.router import router as payments_router
from app.queue.router import router as queue_router
from app.ticketing.router import router as ticketing_router


@asynccontextmanager
async def lifespan(_: FastAPI):
    yield
    await engine.dispose()
    await redis_client.aclose()


app = FastAPI(title="EventHub", lifespan=lifespan)
errors.install(app)

api = APIRouter(prefix="/api/v1")
for r in (
    auth_router,
    catalog_router,
    admin_router,
    booking_router,
    payments_router,
    ticketing_router,
    queue_router,
):
    api.include_router(r)
app.include_router(api)
app.include_router(health.router)
