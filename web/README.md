# EventHub web

The website where customers buy tickets, organizers sell them, gate staff scan them and admins look
after it all, for the [EventHub](https://github.com/shoyo2312/EventHub) backend. React, TypeScript, Vite, TanStack Query, Tailwind. The interface is in Vietnamese.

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
testing are made by registering on the site; the local admin is in `e2e/backend.sh`. An admin makes
an account an organizer at http://localhost:3000/admin/users.

Phones open the camera only on `https://` or `localhost`, so scanning on a real phone needs the site
to be hosted.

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
| `VITE_TURNSTILE_SITE_KEY` | Cloudflare Turnstile, in `.env.staging` and `.env.production`. Empty: no bot check, for development only |

`npm run build` makes the production site, `npm run build -- --mode staging` the staging one. The
Turnstile widget must list the site's host name in Cloudflare, or nobody can register (error 110200).

The backend must list this site's address in `CORS_ORIGINS` and `FRONTEND_URL`.

## The admin pages

They are at `/admin`, in the same build. Once hosted, they work only at the backend's own admin
address, `https://admin.<domain>/admin`: elsewhere the backend hides its admin API, and the pages say
so. There, nginx takes the pages from this website and serves them together with the API, all behind
Cloudflare Access. For that the server's `.env` needs `FRONTEND_URL`, the address of this website
(besides the one in `.env.app`), and then `docker compose up -d --no-deps nginx`.

On your own computer both http://localhost:3000/admin and http://admin.localhost:3000/admin work. The
second is like the hosted one: pages and API under one name, through the proxy in `vite.config.ts`.

## When the API changes

Copy the backend's new `openapi.json` here and run `npm run api`. The type check then points at
every call that no longer fits.

## Where things are

| Path | What |
|---|---|
| `src/api/client.ts` | The API client, error codes and their Vietnamese messages |
| `src/pages/Buy.tsx` | Waiting room, seats, checkout |
| `src/pages/Order.tsx` | Payment and the order's state |
| `src/pages/organizer/` | Events, shows, seats, guests, gate staff, sales |
| `src/pages/Gate.tsx` | Scanning tickets at the gate |
| `src/pages/admin/` | Reviewing events, orders and refunds, stray transfers, venues, roles, failed emails |
| `src/lib/` | Session, dates and money, seat map logic, reading QR codes |
| `e2e/` | Browser tests, demo data, the local backend |
| `docs/decisions.md` | Choices made while building, to be reviewed |
