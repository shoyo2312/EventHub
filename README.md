# EventHub

[![ci](https://github.com/shoyo2312/EventHub/actions/workflows/ci.yml/badge.svg?branch=dev)](https://github.com/shoyo2312/EventHub/actions/workflows/ci.yml)

Backend API for selling concert tickets under flash-sale traffic.

> **Status:** the backend is built and tested: seat holds, checkout, payments by bank transfer with reconciliation, the waiting room, QR tickets, gate scanning, emails and admin tools. It is not deployed yet. The steps to production are in the [roadmap](docs/roadmap.md) (in Vietnamese).

## Try it in 2 minutes

Needs Docker and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/shoyo2312/EventHub.git && cd EventHub
cp .env.example .env
echo "JWT_SECRET=$(openssl rand -hex 32)" >> .env
docker compose up -d        # PostgreSQL, Redis, MinIO (posters), Mailpit (emails)
uv sync
uv run alembic upgrade head
uv run python -m app.seed admin admin@example.com   # asks for a password, 10+ characters
uv run fastapi dev          # http://localhost:8000/docs
```

Background jobs (ticket issuing, emails, releasing expired holds, payment reconciliation) run in a second process: `uv run python -m app.worker`. Emails land in Mailpit at http://localhost:8025.

Tests run against the same Docker services: `uv run pytest -q`.

## Scope

### Core features (built in depth)

Each core feature ships with a test or script in this repo that proves it works.

1. **Concurrent seat booking with no double-selling.** Time-limited seat holds, PostgreSQL row-level locking and unique constraints, a limit of 8 tickets per user per show.
2. **Exactly-once payment processing.** Idempotency keys, a webhook event log, the transactional outbox pattern and a reconciliation job.
3. **Handling flash-sale traffic.** A Redis-backed virtual waiting room, per-user rate limiting and caching, measured with k6 load tests.
4. **Production readiness.** CI/CD with GitHub Actions, Docker Compose deployment behind Nginx with SSL, error monitoring and tested daily backups.

### Basic features (working, not optimized)

- Event, ticket category and seat management with pagination and filters
- Registration and login with JWT, three roles: customer, organizer, admin
- QR tickets and gate scanning (each ticket scans once)
- Event poster upload
- Ticket emails and password reset
- Admin event approval and revenue report

### Out of scope

Social login, 2FA, session management, discount codes, ticket transfer, CSV export, organizer payouts, CAPTCHA, full-text search with Elasticsearch, real-time seat maps over WebSocket, feature flags, chaos engineering, sale phases and legal compliance. The [reference design](docs/reference-design-cticket.md) covers how these would work at scale.

## Evidence

| Core feature | Proof | Result |
| --- | --- | --- |
| Concurrent seat booking | `test_only_one_of_100_concurrent_holds_wins` in [tests/test_booking.py](tests/test_booking.py) | 100 customers try to hold the same seat at once, 50 rounds. Every round, exactly one wins and the other 99 get `SEAT_UNAVAILABLE` |
| Exactly-once payment | `test_checkout_then_webhook_replayed_20_times_pays_once` and `test_reconciliation_recovers_50_dropped_webhooks` in [tests/test_payments.py](tests/test_payments.py) | The same webhook sent 20 times at once records one payment and issues tickets once. 50 orders whose webhooks never arrived are all paid by reconciliation |
| Flash-sale traffic | _k6 script coming ([roadmap 6.1](docs/roadmap.md#61-kịch-bản-mở-bán-bằng-k6))_ | _to be measured_ |
| Production readiness | [CI workflow](.github/workflows/ci.yml) | Every push runs lint, the tests with at least 90% coverage, a full migration downgrade and upgrade, a dependency audit, and starts the Docker image |

## Architecture

```mermaid
flowchart LR
    client["Frontend (separate repo)"] --> api[FastAPI]
    sepay[SePay] -->|webhook| api
    api --> pg[(PostgreSQL)]
    api -->|"waiting room, rate limits, cache"| redis[(Redis)]
    api -->|posters| s3[("S3: MinIO in dev, Cloudflare R2 in production")]
    worker[Worker] --> pg
    worker -->|reconciliation| sepay
    worker -->|emails| smtp[SMTP]
```

The API and the worker are the same codebase. Seats are reserved and paid inside PostgreSQL transactions; Redis only speeds things up, and tickets still sell while it is down. Work that must survive a crash, like issuing tickets and sending emails, goes through an outbox table the worker drains.

## Tech stack

Python 3.13, FastAPI, Pydantic, SQLAlchemy (async), Alembic, PostgreSQL 18, Redis 8, S3-compatible object storage, Pytest, Docker, GitHub Actions. Payments are Vietnamese QR bank transfers through SePay: a webhook records each transfer, and a reconciliation job asks SePay's API for any the webhook missed.

## Known limitations

EventHub runs on a single VPS, so it has no high availability. Data is protected by daily backups instead.

| | EventHub | At CTicket scale |
| --- | --- | --- |
| Database failure handling | Manual restore from the latest backup | Synchronous standby in another availability zone, automatic failover |
| RPO (data that can be lost) | Up to 24 hours | 0 |
| RTO (time to recover) | _to be measured_ | About 30 seconds |

## Documentation

- [Roadmap to production](docs/roadmap.md) (Tiếng Việt)
- [Requirements](docs/requirements.md)
- [API](docs/api.md), [flows](docs/flows.md), [data model](docs/data-model.md)
- [Failure scenarios](docs/scenarios.md), [scaling](docs/scaling.md)
- [Reference design at CTicket scale](docs/reference-design-cticket.md) ([Tiếng Việt](docs/reference-design-cticket.vi.md))
