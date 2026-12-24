#!/usr/bin/env bash
# Runs the backend for this website: API on port 8010, its worker, a database of its own.
#   BACKEND=/path/to/EventHub npm run backend
# Needs the backend's `docker compose up -d`. Every setting that could reach a real service is set
# here, so nothing in the backend's own .env (real keys, the real bank account) is used.
set -euo pipefail
cd "${BACKEND:-$(dirname "$0")/../../EventHub}"

export APP_ENV=development
export JWT_SECRET=for-local-browser-tests-only-never-deploy-this
export DATABASE_URL=postgresql+asyncpg://eventhub:eventhub@localhost:5432/eventhub_web
export REDIS_URL=redis://localhost:6379/5
export FRONTEND_URL=http://localhost:3000 TERMS_VERSION=dev TURNSTILE_SECRET_KEY=
export SMTP_HOST=localhost SMTP_PORT=1025 SMTP_USER= SMTP_PASSWORD= RESEND_WEBHOOK_SECRET=
export MAIL_FROM="EventHub <no-reply@eventhub.local>"
export S3_ENDPOINT_URL=http://localhost:9000 S3_BUCKET=eventhub-media
export S3_ACCESS_KEY_ID=eventhub S3_SECRET_ACCESS_KEY=eventhub-dev-secret
export MEDIA_BASE_URL=http://localhost:9000/eventhub-media
export SEPAY_WEBHOOK_SECRET=test-webhook-secret SEPAY_API_TOKEN= SENTRY_DSN=
export BANK_CODE=MBBank BANK_BIN=970422 BANK_ACCOUNT_NUMBER=0123456789 BANK_ACCOUNT_NAME="EVENTHUB TEST"
export QUEUE_ADMIT_PER_SECOND=20 CACHE_TTL_SECONDS=2

uv run python - <<'PY'
import asyncio
import asyncpg
from app.db import redis_client

async def main():
    db = await asyncpg.connect("postgresql://eventhub:eventhub@localhost:5432/postgres")
    if not await db.fetchval("SELECT 1 FROM pg_database WHERE datname = 'eventhub_web'"):
        await db.execute("CREATE DATABASE eventhub_web")
    await db.close()
    await redis_client.flushdb()  # rate limits of earlier runs; only this script uses number 5
    await redis_client.aclose()

asyncio.run(main())
PY
uv run alembic upgrade head
uv run python - <<'PY'
import asyncio
from sqlalchemy.exc import IntegrityError
from app.seed import create_admin
try:
    asyncio.run(create_admin("web-admin@example.com", "local admin for tests", "Admin"))
except IntegrityError:
    pass  # made by an earlier run
PY

trap 'kill 0' EXIT
uv run python -m app.worker &
uv run uvicorn app.main:app --port 8010
