#!/usr/bin/env bash
# Runs the backend for this website: API on port 8010, its worker, a database of its own.
# Needs `docker compose up -d` at the repository's root.
set -euo pipefail
cd "$(dirname "$0")/../.."

set -a
# shellcheck source=/dev/null
source web/e2e/app.env
set +a
export DATABASE_URL=postgresql+asyncpg://eventhub:eventhub@localhost:5432/eventhub_web
export REDIS_URL=redis://localhost:6379/5
export FRONTEND_URL=http://localhost:3000
export SMTP_HOST=localhost
export S3_ENDPOINT_URL=http://localhost:9000
export MEDIA_BASE_URL=http://localhost:9000/eventhub-media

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
