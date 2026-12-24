# EventHub web

The website where customers buy tickets, for the [EventHub](https://github.com/shoyo2312/EventHub)
backend. React, TypeScript, Vite, TanStack Query, Tailwind. The interface is in Vietnamese.

## Run it

The backend's containers must be up (`docker compose up -d` in its folder). Then, in two terminals:

```bash
npm install
npm run backend   # API on :8010 and its worker, with a database of their own
npm run dev       # http://localhost:3000
```

`npm run backend` looks for the backend in `../EventHub`. Set `BACKEND=/path` for another folder. It
uses made-up keys and a made-up bank account, never the backend's `.env`.

`npm run seed` adds five events with pictures. Emails are at http://localhost:8025. Accounts for
testing are made by registering on the site; the local admin is in `e2e/backend.sh`.

## Checks

| Command | What it does |
|---|---|
| `npm test` | Unit tests |
| `npm run build` | Type check, then the production files in `dist/` |
| `npm run e2e` | Browser tests in Chrome, desktop and phone, against `npm run backend` |

The browser tests buy real tickets on the local backend and play the bank by sending the webhook
SePay would send.

## Settings

Read when the site is built, so changing one means building again. They are public: never put a
secret here. See `.env.example`.

| Variable | Meaning |
|---|---|
| `VITE_API_URL` | Address of the backend, without `/api/v1` |
| `VITE_TERMS_VERSION` | Must equal the backend's `TERMS_VERSION`, or nobody can register |
| `VITE_TURNSTILE_SITE_KEY` | Cloudflare Turnstile. Empty: no bot check, for development only |

The backend must list this site's address in `CORS_ORIGINS` and `FRONTEND_URL`.

## When the API changes

Copy the backend's new `openapi.json` here and run `npm run api`. The type check then points at
every call that no longer fits.

## Where things are

| Path | What |
|---|---|
| `src/api/client.ts` | The API client, error codes and their Vietnamese messages |
| `src/pages/Buy.tsx` | Waiting room, seats, checkout |
| `src/pages/Order.tsx` | Payment and the order's state |
| `src/lib/` | Session, dates and money, seat map logic |
| `e2e/` | Browser tests, demo data, the local backend |
| `docs/decisions.md` | Choices made while building, to be reviewed |
