# EventHub web

The website where customers buy tickets, organizers sell them, gate staff scan them and admins look
after it all, in front of the API in this repository. React, TypeScript, Vite, TanStack Query,
Tailwind. The interface is in Vietnamese.

## Run it

The containers must be up (`docker compose up -d` at the root of the repository). Then, in this
folder and two terminals:

```bash
npm install
npm run backend   # API on :8010 and its worker, with a database of their own
npm run dev       # http://localhost:3000
```

`npm run backend` uses made-up keys and a made-up bank account (`e2e/app.env`), never your `.env`.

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
| `e2e/stack.sh && STACK=1 npm run e2e` | The same tests against the production stack: its images, nginx and database rights. CI runs these. `e2e/stack.sh down` removes it |

The browser tests buy real tickets on the local backend and play the bank by sending the webhook
SePay would send. They run against the built site, or against `npm run dev` if that is running
already: quicker while writing a test, but without the content policy. They also open every page on
both screen sizes and let axe look for mistakes, buy a ticket with the keyboard alone, and fail when
a page breaks without being asked to.

## Settings

None at build time: one build runs anywhere. The pages call the API at their own address
(`/api/v1`), so the server that hosts them passes that path on to the backend. What staging and
production have different, the terms in force and the key of the bot check, the pages ask the
backend for (`GET /api/v1/config`).

The Turnstile widget must list the site's host name in Cloudflare, or nobody can register (error
110200). The backend must have this site's address in `FRONTEND_URL`, for the links in its emails.

The pages run under a strict Content-Security-Policy. The one the browser tests use is in
`vite.config.ts`: whatever a page starts to load from elsewhere has to be allowed there, and on the
server.

## When a page breaks

It tells the server (`POST /api/v1/page-errors`), which writes it to its log and to Sentry. The place
is in the built files. On the commit that was deployed, this turns it into a line of the source:

```bash
npm run trace -- "at /assets/index-BuvohU8m.js:12:51494"
```

## What the server puts into the first page

nginx adds the preview tags of an event, and asks the browser to load the first answer of the API
early (`ops/nginx/nginx.conf`, `app/site.py`). The addresses there must be the ones the pages use, or
the same thing is loaded twice: `e2e/outside.spec.ts` notices.

## The admin pages

They are at `/admin`, in the same build. Once hosted, they work only on the admin host name,
`https://admin.<domain>/admin`, behind Cloudflare Access: everywhere else the server hides the admin
API, and the pages say so.

## When the API changes

Run `npm run openapi && npm run api`. The type check then points at every call that no longer fits,
and CI fails while `src/api/schema.d.ts` is not the one this API describes.

## Where things are

| Path | What |
|---|---|
| `src/api/client.ts` | The API client, error codes and their Vietnamese messages |
| `src/pages/Buy.tsx` | Buying: `WaitingRoom.tsx`, then `SeatPicker.tsx`, then `Checkout.tsx` |
| `src/pages/Order.tsx` | Payment and the order's state |
| `src/pages/organizer/` | Events, shows, seats, guests, gate staff, sales |
| `src/pages/Gate.tsx` | Scanning tickets at the gate |
| `src/pages/admin/` | Reviewing events, orders and refunds, stray transfers, venues, roles, failed emails |
| `src/components/SeatGrid.tsx` | The rows of seats, for customers and organizers, with the arrow keys |
| `src/lib/` | Session, dates and money, seat map logic, reading QR codes, making pictures small, reporting errors |
| `e2e/` | Browser tests, demo data, the local backend |
| `docs/decisions.md` | Choices made while building, to be reviewed |
