from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import errors, health, observability, site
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


observability.configure()
app = FastAPI(title="EventHub", lifespan=lifespan)
# "*" on purpose: the API takes bearer tokens, never cookies, so a foreign page without the
# customer's token gets only what curl gets. Switching to cookie auth must revisit this.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "Idempotency-Key",
        "Admission-Token",
        "Captcha-Token",
    ],
    expose_headers=["Retry-After", "X-Request-ID"],
    max_age=7200,
)
app.add_middleware(observability.RequestMiddleware)  # outermost: every response has its ID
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
    site.router,
):
    api.include_router(r)
app.include_router(api)
app.include_router(health.router)
app.include_router(site.head_router)
app.add_api_route("/metrics", observability.metrics, include_in_schema=False)
