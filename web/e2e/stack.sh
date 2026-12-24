#!/usr/bin/env bash
# The production stack with the website, on http://localhost:18080 and, for admins, on
# http://admin.localhost:18080. For the browser tests:
#   e2e/stack.sh && STACK=1 npm run e2e
# `e2e/stack.sh down` removes it with its data; any other argument goes to `docker compose`.
set -euo pipefail
cd "$(dirname "$0")/../.."
export IMAGE_OWNER=local TAG=e2e TUNNEL_TOKEN=none REDIS_PASSWORD=e2e MEDIA_BASE_URL=http://localhost:29000
export MIGRATE_DATABASE_URL=postgresql+asyncpg://eventhub:e2e@postgres:5432/eventhub
stack() {
  docker compose -p eventhub-e2e --project-directory . -f compose.prod.yml -f web/e2e/compose.yml "$@"
}
if [[ "${1:-}" == down ]]; then stack --profile ops down -v; exit; fi
if [[ $# -gt 0 ]]; then stack "$@"; exit; fi

stack --profile ops down -v
stack build --quiet api_a web_a postgres
stack up -d --wait postgres redis mailpit minio
stack run --rm minio-init
# As on a server: the app connects as a role that owns nothing, migrations run as the owner.
stack exec -T postgres psql -q -U eventhub -v password=e2e < ops/postgres/app-role.sql
stack run --rm --no-deps migrate
stack up -d --wait api_a api_b api_c api_d worker web_a web_b nginx
stack exec -T api_a python - <<'PY'
import asyncio
from app.seed import create_admin
asyncio.run(create_admin("web-admin@example.com", "local admin for tests", "Admin"))
PY
