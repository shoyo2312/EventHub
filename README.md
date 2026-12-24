<div align="center">

# 🎫 EventHub

**Selling concert tickets under flash-sale traffic: the API and the website.**

No double-sold seats · Exactly-once payments · A waiting room for the rush

[![CI](https://github.com/shoyo2312/EventHub/actions/workflows/ci.yml/badge.svg?branch=dev)](https://github.com/shoyo2312/EventHub/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-async-009688?logo=fastapi&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-18-4169E1?logo=postgresql&logoColor=white)
![Redis](https://img.shields.io/badge/Redis-8-DC382D?logo=redis&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)
![Coverage](https://img.shields.io/badge/coverage-%E2%89%A590%25-brightgreen)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

[Quick start](#-quick-start) ·
[Features](#-features) ·
[Evidence](#-evidence) ·
[Architecture](#%EF%B8%8F-architecture) ·
[Docs](#-documentation)

</div>

---

> [!NOTE]
> **Status: built, tested and running on a staging server. Not in production yet.**
> Seat holds, checkout, bank-transfer payments with reconciliation, the waiting room, QR tickets, gate scanning, emails and admin tools all work, in the API and on the website, and are covered by tests.
> The steps to production are in the [roadmap](docs/roadmap.md) (in Vietnamese).

## ✨ Highlights

| | |
| --- | --- |
| 🪑 **No double-selling** | Time-limited seat holds on top of PostgreSQL row locks and unique constraints. 100 buyers race for one seat and exactly one wins. |
| 💳 **Exactly-once payments** | Idempotency keys, a webhook event log, a transactional outbox and a reconciliation job that catches missed webhooks. |
| 🚦 **Built for the rush** | A Redis-backed virtual waiting room, per-user rate limits and caching. If Redis goes down, shows without a waiting room keep selling. |
| 🎟️ **End to end** | From poster upload and event approval to QR tickets and one-scan-only gate checks. |

## 🚀 Quick start

**Prerequisites:** [Docker](https://docs.docker.com/get-docker/) and [uv](https://docs.astral.sh/uv/). Takes about 2 minutes.

```bash
# 1. Clone and configure
git clone https://github.com/shoyo2312/EventHub.git && cd EventHub
cp .env.example .env
echo "JWT_SECRET=$(openssl rand -hex 32)" >> .env

# 2. Start PostgreSQL, Redis, MinIO (posters) and Mailpit (emails)
docker compose up -d

# 3. Install, migrate and create an admin
uv sync
uv run alembic upgrade head
uv run python -m app.seed admin admin@example.com   # asks for a password, 10+ characters

# 4. Run the API
uv run fastapi dev
```

Background jobs (ticket issuing, emails, releasing expired holds, payment reconciliation) run in a second terminal:

```bash
uv run python -m app.worker
```

The website has a backend of its own for trying things out, with a made-up bank account. It needs [Node.js](https://nodejs.org/) 26 and, in the `web` folder, two more terminals ([more](web/README.md)):

```bash
npm install && npm run backend   # an API on :8010 and its worker
npm run dev                      # the website
```

Once everything is up:

| Service | URL |
| --- | --- |
| 🎫 Website | http://localhost:3000 |
| 📖 API docs (Swagger) | http://localhost:8000/docs |
| 📬 Mailpit (captured emails) | http://localhost:8025 |
| 🪣 MinIO console (posters) | http://localhost:9001 |

### Running the tests

The tests run against the same Docker services:

```bash
uv run pytest -q
```

The browser tests run against the production stack, built and started here with made-up keys:

```bash
cd web && e2e/stack.sh && STACK=1 npm run e2e
```

## 🧩 Features

### Core features, built in depth

Each one ships with a test or script in this repo that proves it works.

1. **Concurrent seat booking with no double-selling.** Time-limited seat holds, PostgreSQL row-level locking and unique constraints, a limit of 8 tickets per user per show.
2. **Exactly-once payment processing.** Idempotency keys, a webhook event log, the transactional outbox pattern and a reconciliation job.
3. **Handling flash-sale traffic.** A Redis-backed virtual waiting room, per-user rate limiting and caching, measured with k6 load tests.
4. **Production readiness.** CI/CD with GitHub Actions, Docker Compose deployment behind Nginx and Cloudflare, which handles HTTPS, error monitoring and tested daily backups.

### Basic features, working but not optimized

- 🗓️ Event, ticket category and seat management with pagination and filters
- 🔐 Registration and login with JWT, three roles: customer, organizer, admin
- 📱 QR tickets and gate scanning (each ticket scans once)
- 🖼️ Event poster upload
- ✉️ Ticket emails and password reset
- 🛡️ Admin event approval and revenue report

<details>
<summary><b>Out of scope</b></summary>

<br>

Social login, 2FA, session management, discount codes, ticket transfer, CSV export, organizer payouts, full-text search with Elasticsearch, real-time seat maps over WebSocket, feature flags, chaos engineering, sale phases and legal compliance.

The [reference design](docs/reference-design-cticket.md) covers how these would work at scale.

</details>

## 🔬 Evidence

Every claim above is backed by something you can run.

| Core feature | Proof | Result |
| --- | --- | --- |
| ✅ Concurrent seat booking | `test_only_one_of_100_concurrent_holds_wins` in [tests/test_booking.py](tests/test_booking.py) | 100 customers try to hold the same seat at once, 50 rounds. Every round, exactly one wins and the other 99 get `SEAT_UNAVAILABLE`. |
| ✅ Exactly-once payment | `test_checkout_then_webhook_replayed_20_times_pays_once` and `test_reconciliation_recovers_50_dropped_webhooks` in [tests/test_payments.py](tests/test_payments.py) | The same webhook sent 20 times at once records one payment and issues tickets once. 50 orders whose webhooks never arrived are all paid by reconciliation. |
| ✅ Flash-sale traffic | k6 on-sale script in [ops/load/](ops/load/), run against staging in [roadmap 6.2](docs/roadmap.md#62-đo-mốc-1000-khách-trên-staging) | 10,000 customers arrive within 5 seconds, queue, pick seats and pay. All 10,000 get tickets, with no failed request. Worst of three runs: p95 122 ms to hold seats, 66 ms to order, 73 ms for the payment webhook. Commit `305b7a4`.<br><br>50,000 people wait for one show while 2,000 others buy tickets for another. All 50,000 get into the queue and all 2,000 get tickets, with no failed request. Worst of two runs: p95 403 ms to hold seats. One target is missed: for the first 30 seconds of the sale, p95 to check a place in the queue is 490 ms, not under 200 ms. Commit `851ec43`.<br><br>Both measured on 24 December 2026, with four API containers on 8 CPU threads of an Intel i5-13400F with 32 GB of RAM, and k6 on the same machine. 100,000 people waiting is still too many: see the roadmap.<br><br>Public pages come from Cloudflare's cache: 716 views of one event page in 8 seconds sent 5 requests to the server ([roadmap 4.5](docs/roadmap.md#45-cache-dữ-liệu-công-khai-ở-cdn)). |
| ✅ Production readiness | [CI workflow](.github/workflows/ci.yml) | Every push runs lint, the tests with at least 90% coverage, a full migration downgrade and upgrade, and a dependency audit. It then starts the production stack and, in Chrome, buys, sells and scans tickets on the website. |

## 🏗️ Architecture

```mermaid
flowchart LR
    client["Website (React)"] --> api[FastAPI]
    sepay[SePay] -->|webhook| api
    api --> pg[(PostgreSQL)]
    api -->|"waiting room, rate limits, cache"| redis[(Redis)]
    api -->|posters| s3[("S3: MinIO in dev, Cloudflare R2 in production")]
    worker[Worker] --> pg
    worker -->|reconciliation| sepay
    worker -->|emails| smtp[SMTP]
```

**Design principles**

- **PostgreSQL is the source of truth.** Seats are reserved and paid inside PostgreSQL transactions.
- **Redis only speeds things up.** If it is down, shows without a waiting room keep selling. A show with one lets nobody new in until Redis is back.
- **A crash loses nothing that matters.** Issuing tickets and sending emails go through an outbox table that the worker drains.
- **One codebase, two processes.** The API and the worker share the same code.

<details>
<summary><b>Project layout</b></summary>

```text
app/
├── auth/         # registration, login, JWT, roles
├── catalog/      # events, shows, ticket categories, seats, posters
├── booking/      # seat holds and checkout
├── payments/     # SePay webhook, idempotency, reconciliation
├── queue/        # virtual waiting room
├── ticketing/    # QR tickets, gate scanning and the outbox
├── admin/        # event review, venues, roles, flagged payments
├── storage.py    # S3-compatible poster storage
├── mailer.py     # SMTP emails
├── captcha.py    # Cloudflare Turnstile
├── site.py       # settings and link previews for the website
├── observability.py  # logs, Sentry, Prometheus metrics
├── worker.py     # runs the background jobs
└── main.py       # FastAPI app
web/              # the website: customers, organizers, gate staff and admins
migrations/       # Alembic migrations
tests/            # pytest suite, runs against real services
ops/              # nginx, PostgreSQL backups, monitoring, load tests, deploy script
docs/             # requirements, API, flows, data model, roadmap
```

</details>

## 🛠️ Tech stack

| Layer | Tools |
| --- | --- |
| Language & API | Python 3.13, FastAPI, Pydantic |
| Data | PostgreSQL 18, SQLAlchemy (async), Alembic |
| Cache & waiting room | Redis 8 |
| Website | React 19, TypeScript, Vite, TanStack Query, Tailwind CSS |
| Storage | S3-compatible object storage (MinIO in dev, Cloudflare R2 in production) |
| Payments | Vietnamese QR bank transfers through SePay |
| Quality | Pytest, Playwright, Vitest, Ruff, GitHub Actions |
| Delivery | Docker, Docker Compose |

Payments work in two layers: a webhook records each transfer as it arrives, and a reconciliation job asks SePay's API for any the webhook missed.

## ⚠️ Known limitations

EventHub runs on a single VPS, so it has no high availability. Data is protected by nightly backups and continuous WAL archiving to Cloudflare R2 instead.

| | EventHub | At CTicket scale |
| --- | --- | --- |
| Database failure handling | Manual restore to any moment since the oldest backup | Synchronous standby in another availability zone, automatic failover |
| RPO (data that can be lost) | About 1 minute | 0 |
| RTO (time to recover) | 86 seconds in a [restore drill on staging](docs/roadmap.md#48-sao-lưu-và-khôi-phục) with a 220 MB database, once someone starts the restore | About 30 seconds |

## 📚 Documentation

| Document | What's inside |
| --- | --- |
| [Roadmap to production](docs/roadmap.md) | Every step from today to a live deployment (Tiếng Việt) |
| [Requirements](docs/requirements.md) | Actors and user stories, phase by phase |
| [API](docs/api.md) | Conventions, error format and every endpoint |
| [Flows](docs/flows.md) | Lifecycles of seats, holds, orders and events |
| [Data model](docs/data-model.md) | Tables, relationships and constraints |
| [Failure scenarios](docs/scenarios.md) | Success and failure cases for each endpoint (Tiếng Việt) |
| [Scaling](docs/scaling.md) | Growing from 1,000 to 10,000–30,000 concurrent users (Tiếng Việt) |
| [Reference design](docs/reference-design-cticket.md) | The same system at CTicket scale ([Tiếng Việt](docs/reference-design-cticket.vi.md)) |

## 📄 License

Released under the [MIT License](LICENSE).
