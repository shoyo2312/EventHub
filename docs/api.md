# API

This document defines EventHub's HTTP API. It implements the [requirements](requirements.md), follows the state machines in [flows](flows.md) and reads and writes the tables in the [data model](data-model.md). Story IDs (US-xx) link each endpoint to its requirement.

FastAPI also generates an interactive OpenAPI page at `/docs`. This document is the design; `/docs` is the implementation and must match it.

---

## 1. Conventions

| Topic | Rule |
| --- | --- |
| Base path | `/api/v1`. All paths below are relative to it, except health checks and `/metrics` |
| Format | JSON request and response bodies, `snake_case` field names. File uploads use `multipart/form-data` |
| Authentication | `Authorization: Bearer <JWT access token>`. Endpoints marked **Public** need no token |
| IDs | UUID strings (UUIDv7) |
| Money | Integers in VND, never strings or decimals. `2500000` means 2,500,000 VND |
| Time | ISO 8601 with offset. Responses use Asia/Ho_Chi_Minh (`+07:00`). Requests accept any offset |
| Pagination | `?limit=20&cursor=<opaque>`. `limit` is 1–50, default 20. Responses return `{ "items": [...], "next_cursor": "..." }`, and `next_cursor` is `null` on the last page. The cursor is opaque: clients pass it back unchanged |
| Idempotency | `POST /holds` and `POST /orders` require an `Idempotency-Key` header (1–64 characters, a new UUID per user action). Repeating a request with the same key returns the original result and creates nothing new. The same key with a different request (another show or set of seats, another hold) is `422 VALIDATION_ERROR` pointing at the header |
| Waiting room | For shows with `queue_enabled`, `POST /holds` also requires an `Admission-Token` header (US-30, US-31) |
| Request ID | Every response carries `X-Request-ID`: the one nginx sent, or a new one. The app's log lines for the request carry it too, so quote it when reporting a problem. A browser client can read it on every answer, errors included. Responses are `Cache-Control: no-store` unless they say otherwise |

### 1.1 Errors

Every error uses the same body:

```json
{
  "error": {
    "code": "SEAT_UNAVAILABLE",
    "message": "Seat A-12-5 is no longer available.",
    "details": { "seat_ids": ["0193f2c1-8b7e-7c3a-9d41-5e2f8a6b1c90"] }
  }
}
```

- `code` is stable and meant for programs. Clients branch on it.
- `message` is for people and may change.
- `details` is optional and depends on the code.

| HTTP | `code` | When |
| --- | --- | --- |
| 401 | `UNAUTHENTICATED` | Missing, invalid or expired access token |
| 401 | `INVALID_CREDENTIALS` | Wrong email or password at login |
| 401 | `INVALID_SIGNATURE` | Webhook signature check failed |
| 403 | `FORBIDDEN` | Wrong role, or acting on another user's resource |
| 403 | `CAPTCHA_FAILED` | Registering or asking for a password reset without a `Captcha-Token` that Cloudflare accepts for that form. Solve a new one and retry |
| 403 | `EMAIL_NOT_VERIFIED` | Joining a waiting room or holding seats before verifying the email |
| 403 | `NOT_ADMITTED` | Show has the waiting room on and the admission token is missing or invalid |
| 404 | `NOT_FOUND` | Resource does not exist, or the caller may not see it |
| 405 | `METHOD_NOT_ALLOWED` | The path exists, but not with this method |
| 409 | `EMAIL_TAKEN` | Registering with, or changing to, an email that already has an account |
| 409 | `SEAT_UNAVAILABLE` | A requested seat is already held or sold, or the organizer took it off sale |
| 409 | `SEAT_NOT_BLOCKED` | Inviting a guest to a seat that is not blocked in this show |
| 409 | `ACTIVE_HOLD_EXISTS` | Customer already has a `HELD` or `PAYING` hold for this show |
| 409 | `HOLD_NOT_ACTIVE` | Hold is not in a state that allows this action, for example cancelling a `PAYING` hold or checking out a `RELEASED` one |
| 409 | `ORDER_ALREADY_EXISTS` | Hold already has an order created with a different idempotency key |
| 409 | `SHOW_EXISTS` | Adding a show, or moving one, to the venue and time of another show of the same event that is not cancelled |
| 409 | `SHOW_HAS_SALES` | Show has `PAID`, `PENDING` or `NEEDS_REVIEW` orders, or invited guests, and cannot be deleted |
| 409 | `SHOW_CANCELLED` | Joining the waiting room, holding seats, checking out, inviting a guest or editing a show an admin cancelled |
| 409 | `INVALID_STATE` | Transition not allowed by the state machine, for example approving a `DRAFT` event |
| 409 | `QUEUE_DISABLED` | Joining the waiting room of a show that does not use it |
| 410 | `HOLD_EXPIRED` | Hold passed its deadline |
| 413 | `FILE_TOO_LARGE` | The request body is too large. nginx answers this itself, in production only: 64 KB, 6 MB for a poster or a seat map picture, 1 MB on the admin host |
| 422 | `VALIDATION_ERROR` | Request body or parameters are invalid. `details.fields` lists each problem. A value the database cannot store, such as a NUL character, gets this too, with `details.fields` empty |
| 422 | `PURCHASE_LIMIT_EXCEEDED` | Over the limit of 8 tickets per customer per show |
| 422 | `UNSUPPORTED_FILE` | Poster or seat map picture is not JPEG, PNG or WebP |
| 422 | `FILE_TOO_LARGE` | Poster or seat map picture is over 5 MB |
| 422 | `INVALID_RESET_TOKEN` | Password reset token is wrong, expired or already used |
| 422 | `INVALID_VERIFICATION_TOKEN` | The token of a verification or change-email link is wrong, expired, or for an address the account no longer has |
| 422 | `WRONG_PASSWORD` | `POST /me/password` or `POST /me/email` with a wrong current password |
| 429 | `RATE_LIMITED` | Too many requests. The `Retry-After` header gives the seconds to wait. In production nginx answers this itself to an address that opens public pages (the show list, `/cities`, event pages, full seat maps) faster than 50 a second, after the first 200. The same goes for an address that sends more than 4 posters at the same time. An IPv6 /64 counts as one address |
| 500 | `INTERNAL_ERROR` | Unexpected server error. Safe to retry with the same `Idempotency-Key` |
| 503 | `CAPTCHA_UNAVAILABLE` | Cloudflare could not check the CAPTCHA. Retry in a moment with a new one |
| 503 | `SERVICE_UNAVAILABLE` | A dependency is down, or the server is shedding load. The waiting room returns it when Redis is down. When every database connection is busy for 3 seconds, a query or lock wait runs out of time, or the database cannot be reached, it comes with `Retry-After: 2`. From nginx, when no copy of the API answers in time, it comes with 6 to 14 seconds. Wait that long before trying again |

**403 or 404:** reading another user's private resource (an order, a hold, a ticket) returns 404, so the API does not confirm that it exists. Changing a resource the caller can see but does not own (for example another organizer's published event) returns 403.

---

## 2. Endpoints at a glance

| Method | Path | Who | Story |
| --- | --- | --- | --- |
| GET | `/health/live` | Public | |
| GET | `/health/ready` | Public | |
| GET | `/metrics` | Inside the cluster only | 5.4 |
| POST | `/auth/register` | Public | US-06 |
| POST | `/auth/token` | Public | US-06 |
| POST | `/auth/password-reset/request` | Public | US-07 |
| POST | `/auth/password-reset/confirm` | Public | US-07 |
| POST | `/auth/verify-email` | Public | |
| POST | `/auth/verify-email/resend` | Any user | |
| POST | `/auth/change-email/confirm` | Public | |
| POST | `/auth/logout-all` | Any user | |
| GET | `/me` | Any user | US-06 |
| PATCH | `/me` | Any user | |
| POST | `/me/email` | Any user | |
| POST | `/me/password` | Any user | |
| POST | `/me/terms` | Any user | |
| GET | `/config` | Public | |
| POST | `/page-errors` | Public | |
| GET | `/cities` | Public | |
| GET | `/shows` | Public | US-01 |
| GET | `/events/{event_id}` | Public, or the owning organizer | US-02 |
| GET | `/shows/{show_id}/seats` | Public | US-02 |
| GET | `/shows/{show_id}/seats/status` | Public | US-02 |
| GET | `/venues` | Organizer, admin | US-03 |
| POST | `/events` | Organizer | US-03 |
| GET | `/me/events` | Organizer | US-03 |
| PATCH | `/events/{event_id}` | Owning organizer | US-03, US-04 |
| POST | `/events/{event_id}/poster` | Owning organizer | US-05 |
| POST | `/events/{event_id}/seat-map` | Owning organizer | US-05 |
| POST | `/events/{event_id}/submit` | Owning organizer | US-04 |
| POST | `/events/{event_id}/shows` | Owning organizer | US-03 |
| PATCH | `/shows/{show_id}` | Owning organizer | US-03 |
| DELETE | `/shows/{show_id}` | Owning organizer | US-03 |
| PATCH | `/ticket-categories/{category_id}` | Owning organizer | US-03 |
| GET | `/shows/{show_id}/revenue` | Owning organizer, admin | US-08 |
| GET | `/shows/{show_id}/funnel` | Owning organizer, admin | 5.6 |
| POST | `/shows/{show_id}/seats/block`, `/shows/{show_id}/seats/unblock` | Owning organizer | 3.15 |
| POST | `/shows/{show_id}/invitations` | Owning organizer | 3.15 |
| GET | `/shows/{show_id}/invitations` | Owning organizer, admin | 3.15 |
| POST | `/shows/{show_id}/invitations/{invitation_id}/resend` | Owning organizer | 3.15 |
| DELETE | `/shows/{show_id}/invitations/{invitation_id}` | Owning organizer | 3.15 |
| GET, POST | `/events/{event_id}/staff` | Owning organizer | US-26 |
| DELETE | `/events/{event_id}/staff/{user_id}` | Owning organizer | US-26 |
| GET | `/me/gate-shows` | Any user | US-26 |
| GET | `/shows/{show_id}/check-ins/summary` | Owning organizer, gate staff | US-26 |
| POST | `/check-ins` | Owning organizer, gate staff | US-26 |
| POST | `/check-ins/undo` | Owning organizer | US-26 |
| POST | `/shows/{show_id}/queue` | Customer | US-30 |
| GET | `/queue/{queue_token}` | Customer | US-30, US-31 |
| POST | `/holds` | Customer | US-10, US-11 |
| GET | `/holds/{hold_id}` | Owning customer | US-10 |
| DELETE | `/holds/{hold_id}` | Owning customer | US-12 |
| POST | `/orders` | Customer | US-20 |
| GET | `/orders/{order_id}` | The buyer, whatever their role now | US-20, US-21 |
| POST | `/orders/{order_id}/cancel` | The buyer | |
| POST | `/orders/{order_id}/resend-tickets` | The buyer | US-24 |
| GET | `/me/orders` | Any user, their own | US-25 |
| GET | `/me/tickets` | Any user, their own | US-25 |
| POST | `/payments/sepay/webhook` | SePay (signed) | US-21, US-22 |
| POST | `/webhooks/resend` | Resend (signed) | — |
| GET | `/admin/events` | Admin | US-04 |
| POST | `/admin/events/{event_id}/approve` | Admin | US-04 |
| POST | `/admin/events/{event_id}/reject` | Admin | US-04 |
| PATCH | `/admin/events/{event_id}` | Admin | US-04 |
| PATCH | `/admin/ticket-categories/{category_id}` | Admin | US-03 |
| GET | `/admin/orders` | Admin | US-22 |
| GET | `/admin/orders/{order_id}` | Admin | US-22 |
| POST | `/admin/orders/{order_id}/resend-tickets` | Admin | US-24 |
| POST | `/admin/orders/{order_id}/accept` | Admin | US-22 |
| POST | `/admin/orders/{order_id}/cancel` | Admin | US-22 |
| POST | `/admin/shows/{show_id}/cancel` | Admin | 3.12 |
| PATCH | `/admin/shows/{show_id}` | Admin | 3.12 |
| POST | `/admin/orders/{order_id}/refund` | Admin | US-22 |
| POST | `/admin/orders/{order_id}/resolve` | Admin | US-22 |
| GET | `/admin/payments` | Admin | US-22 |
| POST | `/admin/payments/{payment_id}/resolve` | Admin | US-22 |
| POST | `/admin/payments/{payment_id}/apply` | Admin | US-22 |
| POST | `/admin/venues` | Admin | US-03 |
| DELETE | `/admin/venues/{venue_id}` | Admin | US-03 |
| GET | `/admin/users` | Admin | US-06 |
| GET | `/admin/users/{user_id}` | Admin | US-06 |
| PATCH | `/admin/users/{user_id}` | Admin | US-06 |
| GET | `/admin/outbox` | Admin | US-24 |
| POST | `/admin/outbox/{event_id}/retry` | Admin | US-24 |
| GET | `/admin/actions` | Admin | US-22 |

---

## 3. Health

Health checks live outside `/api/v1` so load balancers and Docker can call them without versioning.

| Endpoint | Checks | Response |
| --- | --- | --- |
| `GET /health/live` | The process is running. Touches no dependency | `200 { "status": "ok", "release": "<commit>" }`. `release` is the commit the image was built from, `dev` outside an image |
| `GET /metrics` | Nothing: Prometheus series for Alloy, inside the cluster only. nginx answers it `404` from outside, like `/docs` | Prometheus text format. The worker serves the same on port 9100 |
| `GET /health/ready` | PostgreSQL answers within 1 second | `200` with each check and `"status": "ok"`, or `"degraded"` when Redis does not answer: only the waiting room stops. Shows without one keep selling, and customers already admitted can still buy. `503` with `"status": "error"` when PostgreSQL does not answer |

```json
{ "status": "ok", "checks": { "database": "ok", "redis": "ok" } }
```

---

## 4. Auth and users

### `POST /auth/register` (US-06)

Creates a customer account. Organizer and admin roles are granted by an admin, never self-assigned. The first admin is created by a seed command when the database is set up.

```json
{ "email": "lan@example.com", "password": "correct horse battery", "full_name": "Nguyễn Thị Lan", "terms_version": "2026-12" }
```

- Password: at least 10 characters, not digits only, and not one of the 100,000 most used passwords. Otherwise `422 VALIDATION_ERROR`, with `password` in `details.fields`. The same goes for `new_password` below; a password chosen before this rule still signs in.
- `terms_version`: the version of the terms and privacy policy the form showed. Send it only once the customer has ticked the box, which must start unticked. If it is missing or is not the server's `TERMS_VERSION`: `422 VALIDATION_ERROR`, with `terms_version` in `details.fields`, and the page should reload the terms. The version and the time are stored as proof of consent. Checked before the CAPTCHA, whose token therefore stays usable.
- Header `Captcha-Token`: the token of a Cloudflare Turnstile widget with action `register`, on a page of `FRONTEND_URL`'s host. Without it: `403 CAPTCHA_FAILED`. When Cloudflare cannot be asked: `503 CAPTCHA_UNAVAILABLE`, and nobody can register until it answers. Not checked while `TURNSTILE_SECRET_KEY` is empty, which only development allows.
- `201` with the user (without any password field). `409 EMAIL_TAKEN` if the email exists, compared case-insensitively.
- In the same transaction, an `EmailVerificationRequested` outbox event: the worker emails a link `{FRONTEND_URL}/verify-email#token=...`, valid for 24 hours. Until it is opened, `POST /shows/{id}/queue` and `POST /holds` return `403 EMAIL_NOT_VERIFIED`.
- `429 RATE_LIMITED` after 30 registrations per hour from one IP, whatever the outcome.

### `POST /auth/token` (US-06)

Logs in. Uses the OAuth2 password form (`application/x-www-form-urlencoded`, fields `username` and `password`, where `username` is the email), so the **Authorize** button in `/docs` works out of the box.

```json
{ "access_token": "eyJhbGciOi...", "token_type": "bearer", "expires_in": 604800 }
```

A customer token lasts 7 days (`JWT_EXPIRES_SECONDS`), an organizer or admin token 12 hours (`JWT_STAFF_EXPIRES_SECONDS`). The limit follows the role the caller has now: a customer made organizer or admin signs in again once their last sign-in is 12 hours old. Every token is refused at once after a password change, a password reset or `POST /auth/logout-all`, except by the queue poll below, which checks only the signature.

`401 INVALID_CREDENTIALS` for a wrong email or password, with the same message for both.

`429 RATE_LIMITED` with `Retry-After` after too many failed logins in 15 minutes, even if the password is now right. Successful logins are not counted.

| Failed logins counted per | Limit |
| --- | --- |
| Account and IP | 10 |
| IP, all accounts | 100 |
| Account, all IPs | 50 |

An IPv6 client is counted by its /64. Behind a proxy, set uvicorn's `FORWARDED_ALLOW_IPS` to the proxy's address, otherwise all customers count as one IP.

### `POST /auth/password-reset/request` (US-07)

```json
{ "email": "lan@example.com" }
```

`202` whether the email exists or not. If it exists, a `PasswordResetRequested` outbox event is saved, and the worker emails a link `{FRONTEND_URL}/reset-password#token=...` with a one-time token valid for 30 minutes. A mail server error is retried by the outbox; each attempt makes a new token, so the token is never stored in the outbox.

Needs a `Captcha-Token` as `POST /auth/register` does, with action `password-reset`. A refused token does not count against the email's limit.

`429 RATE_LIMITED` after 3 requests per hour for one email, or 30 per hour from one IP. Requests for unknown emails count too, so the limit does not reveal accounts.

### `POST /auth/password-reset/confirm` (US-07)

```json
{ "token": "x9F2...", "new_password": "a new long password" }
```

`204` on success, and every device is signed out. The account's address is told that the password changed, unless it was never verified or emails to it bounce. `422 INVALID_RESET_TOKEN` if the token is wrong, expired or used, or if the password was changed or every device signed out since the link was sent.

### `POST /auth/verify-email`

```json
{ "token": "eyJhbGciOi..." }
```

`204`, also when the email was already verified. Access tokens issued before keep working. `422 INVALID_VERIFICATION_TOKEN` if the token is wrong, expired, or for an address the account no longer has.

### `POST /auth/verify-email/resend`

`202`. Emails a new link if the email is not verified yet. `429 RATE_LIMITED` after 3 in an hour.

### `POST /auth/logout-all`

`204`. Signs out every device, this one included: every token issued until now gets `401`.

### `GET /me`

The current user: `id`, `email`, `full_name`, `role`, `email_undeliverable`, `email_verified`, `terms_outdated`. `email_undeliverable` is `true` once Resend reported a hard bounce, a spam complaint or a suppressed address for this email: the frontend should ask for another address and point to the tickets in the app, since emails will not arrive.

### `PATCH /me`

```json
{ "full_name": "Nguyễn Thị Lan" }
```

`200` with the user, as `GET /me` returns it. Only the name can be changed here; the email has its own steps, below. A name, here, at registration and on an invitation, is one line of up to 200 characters: spaces and line breaks in a row become one space, and a link or a control character is `422 VALIDATION_ERROR`.

### `POST /me/email`

```json
{ "email": "lan.new@example.com", "current_password": "correct horse battery" }
```

`202`. Emails a link to the **new** address, `{FRONTEND_URL}/change-email#token=...`, valid for 24 hours. Nothing changes until it is opened, so a mistyped address costs nothing: ask again. It works for an account whose first email was never verified, or bounces.

`422 WRONG_PASSWORD`. `409 EMAIL_TAKEN` if another account has the address, `422 VALIDATION_ERROR` if it is the current one. `429 RATE_LIMITED` after 5 in an hour, wrong passwords included.

### `POST /auth/change-email/confirm`

`{ "token": "..." }`, from the link. No sign-in needed. `204`, also when the link is opened again. The account now signs in with the new address, which counts as verified, and `email_undeliverable` is cleared. Access tokens keep working; tickets and orders belong to the account, not the address. The old address is told, unless it bounces or was never verified, and password reset links sent to it stop working.

`422 INVALID_VERIFICATION_TOKEN` if the token is wrong or expired, if the email changed since, or if the password was changed or every device signed out after the change was asked for. `409 EMAIL_TAKEN` if someone registered the address meanwhile.

### `POST /me/terms`

```json
{ "terms_version": "2026-12" }
```

`200` with the user. Call it when `GET /me` says `terms_outdated`: the customer has not accepted the current terms, because they changed, or because an admin or an older version of the app created the account. Nothing else is blocked meanwhile. `422 VALIDATION_ERROR` if this is not the current version. Accepting the same version again keeps the first time.

### `POST /me/password`

```json
{ "current_password": "the old password", "new_password": "a new long password" }
```

`200` with a new token, as `POST /auth/token` returns. Every other device is signed out; this one keeps working with the new token. The account's address is told, as after a reset. `422 WRONG_PASSWORD` if `current_password` is wrong. `429 RATE_LIMITED` after 10 attempts in 15 minutes.

### `PATCH /admin/users/{user_id}` (Admin)

```json
{ "role": "organizer" }
```

Only a user who verified their email can become organizer or admin, otherwise `409 INVALID_STATE`: whoever registered an address first may not be its owner. Going back to `customer` asks nothing. Every admin role given is logged as an error, so that Sentry sends an alert.

An admin cannot remove their own admin role (`409 INVALID_STATE`), so only another admin can, and there is always one left. Of two admins removing each other's role at once, one succeeds and the other gets `403 FORBIDDEN`.

---

## 5. Catalog (public)

### `GET /config`

What the website cannot know when it is built, because staging and production differ. Nothing in it is secret.

```json
{ "terms_version": "2026-12", "turnstile_site_key": "0x4AAA...", "support_email": "hotro@example.com" }
```

`terms_version` is the version `POST /auth/register` and `POST /me/terms` accept. `turnstile_site_key` is the CAPTCHA widget's public key, `null` when this server has none. `support_email` is where customers write to, and where their replies to our emails go. Sent with `Cache-Control: public, max-age=60`.

### `POST /page-errors`

The website sends this when a page breaks in someone's browser. Nobody else would tell us: the error goes to the log, and from there to Sentry.

```json
{ "message": "x is undefined", "page": "/events/0190...", "where": "at Buy (index-BwMam7GY.js:1:2)" }
```

`204`. `page` is a path without its query, because the links in our emails carry a token there; with a query it is `422`. `message` and `where` hold at most 300 characters. At most 10 an hour from one address and 50 a day in all, then `429 RATE_LIMITED`: anyone can send these, and Sentry takes 5,000 errors a month.

### `GET /shows` (US-01)

Lists upcoming shows of `PUBLISHED` events, one item per show, ordered by `starts_at` then `id`.

| Query | Type | Notes |
| --- | --- | --- |
| `city` | string | The venue city, any case (`hanoi` finds `Hanoi`), up to 100 characters. `GET /cities` lists every city with a venue |
| `q` | string | Words in the event's title, all of them, in any order and any case, with or without accents: `nhac trinh` finds `Đêm nhạc Trịnh Công Sơn`. Up to 100 characters |
| `genre` | string | `MUSIC`, `FAN_MEETING`, `THEATER`, `SPORTS`, `COMMUNITY` or `OTHER` |
| `from`, `to` | datetime | `starts_at` range, to the minute: seconds are dropped. `from` defaults to now. Leave it out rather than send the current time: the CDN keeps one copy per URL, so a URL that changes on every visit always reaches the server |
| `limit`, `cursor` | | Pagination |

```json
{
  "items": [
    {
      "show_id": "0193f2c1-7a10-7c3a-9d41-5e2f8a6b1c90",
      "starts_at": "2026-12-20T20:00:00+07:00",
      "event": { "id": "0193f2b0-...", "title": "Year-End Concert", "genre": "MUSIC", "poster_url": "https://..." },
      "venue": { "id": "0193f2a0-...", "name": "My Dinh Stadium", "city": "Hanoi", "address": "..." },
      "min_price": 800000,
      "available_seats": 1240
    }
  ],
  "next_cursor": "eyJzIjoiMjAyNi0xMi0yMFQxMzowMDowMFoiLCJpIjoiMDE5M..."
}
```

Cached in Redis for `CACHE_TTL_SECONDS` (2 by default), and sent with `Cache-Control: public, max-age=2, stale-while-revalidate=30, stale-if-error=300`, so in production the CDN answers most requests. `available_seats` may lag by a few seconds, by about 30 on a page nobody opened for a while, and by 5 minutes while the server is down. It is counted once per show in that time, whichever pages are asked for, so a page no cache has costs little. `GET /events/{event_id}` is cached the same way, published events only. A copy from the cache costs no database query, signed in or not: the token is read only for an event that is not published.

`GET /shows/{show_id}/seats/status` is sent with `public, max-age=2` only: at most 2 seconds old from Redis, plus 2 from the CDN. `GET /shows/{show_id}/seats` is sent with `public, max-age=60`: a page loads it once, so the statuses and prices in it may be a minute old, and takes the statuses from `/seats/status`. Seat holds always re-check PostgreSQL.

### `GET /events/{event_id}` (US-02)

An event with its shows, and each show's ticket categories and `available_seats` (as in `GET /shows`: a few seconds old, and seats on hold are not counted). `seat_map_url` is the organizer's picture of the stage and its sections, or `null`. Returns `404` unless the event is `PUBLISHED`, except for its own organizer and admins.

### `GET /shows/{show_id}/seats` (US-02)

The seat map, grouped by section and row. Only `AVAILABLE` seats can be held; the others are `HELD`, `SOLD`, `BLOCKED` or `INVITED`.

`404` unless the event is `PUBLISHED`, except with the token of its own organizer or an admin, who see the current map, never cached. This is how an organizer finds the `seat_id`s to block before customers can take them.

```json
{
  "show_id": "0193f2c1-7a10-...",
  "categories": [
    { "id": "0193f2c2-...", "name": "VIP", "price": 2500000 },
    { "id": "0193f2c3-...", "name": "Standard", "price": 800000 }
  ],
  "sections": [
    {
      "section": "A",
      "rows": [
        {
          "row_label": "1",
          "seats": [
            { "seat_id": "0193f2d0-...", "number": 1, "category_id": "0193f2c2-...", "status": "AVAILABLE" },
            { "seat_id": "0193f2d1-...", "number": 2, "category_id": "0193f2c2-...", "status": "SOLD" }
          ]
        }
      ]
    }
  ],
  "as_of": "2026-12-20T19:55:03+07:00"
}
```

### `GET /shows/{show_id}/seats/status` (US-02)

Only the seat statuses, for refreshing the map while a customer picks seats: load `/seats` once, then poll this. 20 KB for 20,000 seats, against 2.7 MB for `/seats`.

```json
{ "status": "AAHSSAB...", "as_of": "2026-12-20T19:55:03+07:00" }
```

One letter per seat, in the order of the seats in `/seats` (section by section, row by row): the first letter of its status there, so `A` available, `H` held, `S` sold, `B` blocked, `I` invitation. At most a few seconds old. `404` unless the show's event is `PUBLISHED`.

Status may be a few seconds old (see `GET /shows`). `POST /holds` always re-checks the database.

---

## 6. Organizer

### `GET /venues`

Venues with their sections and seat counts, for choosing where a show takes place.

### `POST /events` (US-03)

```json
{ "title": "Year-End Concert", "description": "...", "genre": "MUSIC" }
```

`201` with the event in `DRAFT`. `genre` is one of those `GET /shows` filters by, `OTHER` if left out.

### `GET /me/events` (US-03)

The organizer's own events in any status, with pagination.

### `PATCH /events/{event_id}` (US-03, US-04)

Updates `title`, `description` or `genre`. Allowed only in `DRAFT` or `REJECTED`. Editing a `REJECTED` event moves it back to `DRAFT`. Other states return `409 INVALID_STATE`.

### `POST /events/{event_id}/poster` (US-05)

`multipart/form-data` with one field, `file`. JPEG, PNG or WebP up to 5 MB, checked by content, not by file name. Returns `{ "poster_url": "..." }`. Only while the event is `DRAFT` or `REJECTED`, otherwise `409 INVALID_STATE`, also when the event was submitted while the file uploaded. The caller is checked before the file is read. `503 SERVICE_UNAVAILABLE` when poster storage cannot be reached; the event is not changed.

### `POST /events/{event_id}/seat-map` (US-05)

A picture of the stage and its sections, which customers look at before picking seats. Same rules and errors as the poster. Returns `{ "seat_map_url": "..." }`.

### `POST /events/{event_id}/submit` (US-04)

`DRAFT → PENDING_REVIEW`. The event must have at least one show. Otherwise `409 INVALID_STATE`. A submit and an organizer adding or deleting a show of the same event run one after the other, so the event the admin reviews has exactly the shows it had when submitted.

### `POST /events/{event_id}/shows` (US-03)

Creates a show, its ticket categories and one `show_seats` row per seat of the venue. Each section is assigned to one category. `409 INVALID_STATE` unless the event is `DRAFT` or `REJECTED`; a `REJECTED` event goes back to `DRAFT`. `409 SHOW_EXISTS` if the event has a show at this venue and time already, for example because the same request was sent again after its answer was lost.

```json
{
  "venue_id": "0193f2a0-...",
  "starts_at": "2026-12-20T20:00:00+07:00",
  "queue_enabled": true,
  "sale_starts_at": "2026-12-01T10:00:00+07:00",
  "categories": [
    { "name": "VIP", "price": 2500000, "sections": ["A", "B"] },
    { "name": "Standard", "price": 800000, "sections": ["C", "D", "E"] }
  ]
}
```

Every section of the venue must be assigned to exactly one category, and `starts_at` must be in the future, within 5 years (`422 VALIDATION_ERROR` otherwise). `queue_enabled` is optional and defaults to `true`, so an organizer who forgets it still gets a waiting room; a small show's queue lets everyone straight in. `sale_starts_at` is optional (default `null`: on sale once published) and must be before `starts_at`. Before it, `POST /holds` returns `409 INVALID_STATE`.

### `PATCH /shows/{show_id}` and `DELETE /shows/{show_id}` (US-03)

`PATCH` updates `starts_at`, `queue_enabled` or `sale_starts_at` (`null` clears it). Changing `starts_at` of a show with a `PAID`, `PENDING` or `NEEDS_REVIEW` order, or an invited guest, is `409 INVALID_STATE`: only an admin moves it, so they are told (#49). `409 SHOW_EXISTS` if the event has another show at this venue at the new `starts_at`, unless that one is cancelled. Changing `sale_starts_at` once the show is on sale (its event is `PUBLISHED` and the time is past or `null`) is `409 INVALID_STATE`: the waiting room has opened, and would keep letting customers in to holds refused until the new time. `409 SHOW_CANCELLED` for any change to a cancelled show. `DELETE` returns `204`, or `409 SHOW_HAS_SALES` if the show has a `PAID`, `PENDING` or `NEEDS_REVIEW` order or an invited guest, or `409 INVALID_STATE` unless the event is `DRAFT` or `REJECTED`. Changing or deleting a show of a `REJECTED` event moves the event back to `DRAFT`.

### `PATCH /ticket-categories/{category_id}` (US-03)

Updates `name` or `price`. The price can change only while the event is `DRAFT` or `REJECTED`, otherwise `409 INVALID_STATE`: after that an admin changes it. Tickets already sold keep the price they were bought at. Changing a category of a `REJECTED` event moves the event back to `DRAFT`.

### `GET /shows/{show_id}/revenue` (US-08)

Counts only `PAID` orders. Uses the price stored on each ticket. Invitations are counted apart and add nothing to revenue.

```json
{
  "show_id": "0193f2c1-...",
  "categories": [
    { "category_id": "0193f2c2-...", "name": "VIP", "tickets_sold": 120, "revenue": 300000000, "invitations": 4 }
  ],
  "total_tickets_sold": 120,
  "total_revenue": 300000000,
  "total_invitations": 4
}
```

### `GET /shows/{show_id}/funnel` (5.6)

How the show sells, from what the sale itself recorded (no tracking of what customers click). `queue_joined` comes from the waiting room and includes customers who joined before on-sale time; it is 0 without a waiting room, its count is gone a day after the show, and it is `null` while Redis is down. Percentages and medians are `null` until there is something to divide or measure.

```json
{
  "show_id": "0193f2c1-...",
  "queue_joined": 1800,
  "customers": 950,
  "holds": 1010,
  "checkouts": 900,
  "paid": 870,
  "hold_to_checkout_pct": 89.1,
  "checkout_to_paid_pct": 96.7,
  "median_choosing_seconds": 74.5,
  "median_paying_seconds": 132.0,
  "waiting_for_admin": 3
}
```

`customers` held seats at least once; `holds` counts every hold, so a customer whose hold expired and who held again counts twice. `median_choosing_seconds` runs from holding seats to checking out, `median_paying_seconds` from checking out to the transfer that paid the order. `waiting_for_admin` counts orders in `NEEDS_REVIEW` or `NEEDS_REFUND`.

### `POST /shows/{show_id}/seats/block` and `/unblock` (3.15)

`{ "seat_ids": [...] }`, 1 to 1000. Block moves seats from `AVAILABLE` to `BLOCKED`, which takes them off sale; unblock moves them back. All or nothing: `204`, or `409 SEAT_UNAVAILABLE` with `details.seat_ids`, the seats not in the state required (held, sold, already blocked, or invited), and nothing changes. `422` if a seat is not in this show. The public seat map shows the new status within `CACHE_TTL_SECONDS`.

### `POST /shows/{show_id}/invitations` (3.15)

`{ "seat_id": "...", "email": "guest@example.com", "full_name": "..." }`. Issues a free ticket for a `BLOCKED` seat, which becomes `INVITED`, and emails it to the guest with the same QR code as a sold ticket. The guest needs no account. `201` with `{ "id", "code", "seat_id", "seat", "category", "price": 0, "guest_email", "guest_name", "created_at", "checked_in_at" }`, where `seat` is `{ "section", "row_label", "number" }`. `409 SEAT_NOT_BLOCKED` unless the seat is blocked in this show: one invitation per seat. Seats can be blocked at any time, but guests are invited only once the event is `PUBLISHED` (`409 INVALID_STATE` before, and after the show has started) and not to a cancelled show (`409 SHOW_CANCELLED`), because the email cannot be taken back. `429 RATE_LIMITED` after 500 in an hour for one organizer, counting those sent again: tickets are emailed with the same quota.

### `GET /shows/{show_id}/invitations` (3.15)

The guest list, newest first, with pagination. Items are as the `POST` returns them; `checked_in_at` is when the guest came in. `404` for another organizer's show.

### `POST /shows/{show_id}/invitations/{invitation_id}/resend` (3.15)

`202`. Emails the same ticket again. `429 RATE_LIMITED` after 3 in an hour for one invitation. A wrong address cannot be changed: withdraw the invitation and send a new one.

### `DELETE /shows/{show_id}/invitations/{invitation_id}` (3.15)

`204`. Withdraws the invitation: its code opens no gate any more (`404` at the scan), the guest is emailed, and the seat goes back to `BLOCKED`. `409 INVALID_STATE` once the guest has come in. A sold ticket is not an invitation: `404`.

Both are `409 SHOW_CANCELLED` for a cancelled show, whose guests have been told.

### `/events/{event_id}/staff` (US-26)

Who may scan tickets for this event with their own account, so nobody shares the organizer's password. Staff see nothing else: no revenue, no customers, no editing.

- `POST` with `{ "email": "gate@example.com" }`: `201` with `{ "user_id": "...", "email": "..." }`, also when they are already listed. `422 VALIDATION_ERROR` unless an account with that email exists and its email is verified; the answer does not say which is missing.
- `GET`: the list.
- `DELETE /events/{event_id}/staff/{user_id}`: `204`. They can no longer scan, from that moment.

### `GET /me/gate-shows` (US-26)

The published shows whose gate the caller works, as organizer or staff, that start between 12 hours ago and 24 hours from now: `show_id`, `starts_at`, `event_title`, `venue_name`. Empty for everyone else.

### `GET /shows/{show_id}/check-ins/summary` (US-26)

```json
{ "show_id": "0b5c...", "tickets": 120, "checked_in": 45,
  "categories": [ { "category_id": "0193f2c2-...", "name": "VIP", "tickets": 120, "checked_in": 45 } ] }
```

`404` for anyone who does not work this show's gate.

### `POST /check-ins` (US-26)

```json
{ "code": "q3V9x...", "show_id": "0b5c..." }
```

`show_id` is the show this gate admits. Always `200` when the ticket belongs to an event whose gate the caller works, as its organizer or its staff, so the gate app reads one field:

```json
{ "valid": true, "checked_in_at": "2026-12-20T19:31:12+07:00",
  "seat": { "section": "A", "row_label": "1", "number": 5 }, "category": "VIP" }
```

```json
{ "valid": false, "reason": "ALREADY_CHECKED_IN", "checked_in_at": "2026-12-20T19:02:40+07:00" }
```

A ticket for another show, even of the same event, is refused and stays unused:

```json
{ "valid": false, "reason": "WRONG_SHOW" }
```

The same way, and also left unused:

| `reason` | When |
| --- | --- |
| `SHOW_CANCELLED` | The show was cancelled |
| `TOO_EARLY` | More than 6 hours before the show starts |
| `TOO_LATE` | More than 12 hours after the show started |

`404` if no ticket has this code. `403` if the caller does not work the gate of the ticket's event.

### `POST /check-ins/undo` (US-26)

For a ticket scanned by mistake. Body `{ "code": "q3V9x..." }`. `204`, and the ticket opens the gate again. Only the event's organizer may do this, not its gate staff: whoever can undo a scan can let two people in with one ticket. Who undid it, and whose scan it was, are recorded: admins read them with `GET /admin/actions?target_id=<ticket id>`.

`404` if no ticket has this code, `403` for anyone but the event's organizer, `409 INVALID_STATE` if the ticket has not been scanned.

---

## 7. Waiting room (phase F)

### `POST /shows/{show_id}/queue` (US-30)

Joins the queue. Calling it again returns the same number. Customers who join before `sale_starts_at` get `"number": null`: at on-sale time they are numbered in random order, ahead of everyone who joins later.

```json
{ "queue_token": "eyJhbGciOi...", "number": 15233 }
```

`409 QUEUE_DISABLED` if the show does not use the waiting room. `409 INVALID_STATE` once the show has started.

### `GET /queue/{queue_token}` (US-30, US-31)

```json
{ "status": "WAITING", "position": 4120, "poll_after_ms": 5000 }
```

Before on-sale time `position` is left out, since numbers are not drawn yet, and `poll_after_ms` is one minute, or in the last minute the time left. Early joiners then poll one after another in the order they joined, 1,500 a second, so for a crowd it is a little more: 7 seconds for the last of 10,000. Their numbers are drawn together at random, so polling a little later costs no place. After on-sale time `poll_after_ms` is about half the expected wait, between 1 second and 1 minute. A customer far back therefore sees `position` change only once a minute; a page can count down in between, by `QUEUE_ADMIT_PER_SECOND` at most.

```json
{ "status": "ADMITTED", "admission_token": "eyJhbGciOi...", "admission_expires_at": "2026-12-20T19:10:00+07:00" }
```

Clients must wait `poll_after_ms` before polling again. Customers are admitted in number order at `QUEUE_ADMIT_PER_SECOND` per show. Polls need no database: while PostgreSQL is too busy to answer, they go on with the show as last read. Admission moves when someone polls; after a gap with no polls, such as an outage, at most 15 seconds' worth of customers come in at once. The admission token is valid for 10 minutes from the first `ADMITTED` poll, and only for this show and user. After that, polling returns `{ "status": "EXPIRED" }` and joining again gives a new number at the back. Once the organizer turns the waiting room off and the show is on sale, everyone still waiting is `ADMITTED` at their next poll: newcomers go straight to the seats then.

```json
{ "status": "SOLD_OUT" }
```

Once the show is on sale and has no seat that is free or held, every poll says this, for those already admitted too. There is no `poll_after_ms`: stop polling. Nobody loses their place. If seats come back, because an order is cancelled or the organizer opens blocked ones, a new poll answers `WAITING` or `ADMITTED` again. While the only seats left are held by customers who have not paid, `WAITING` has `"only_held_left": true`: some of them may come back.

`404` if the token is not the caller's, or the queue was lost (join again).

Polling reads nothing from PostgreSQL, except that each API process reads the show, and whether seats are left, once every `CACHE_TTL_SECONDS`. It checks the access token's signature only, so a signed-out customer can keep polling until the token expires; `POST /holds` refuses them at once. A cancelled show keeps answering polls for up to `CACHE_TTL_SECONDS`, then returns `409 SHOW_CANCELLED`.

---

## 8. Booking and payment

### `POST /holds` (US-10, US-11, US-32)

Headers: `Idempotency-Key` (required), `Admission-Token` (when the show uses the waiting room).

```json
{ "show_id": "0193f2c1-7a10-...", "seat_ids": ["0193f2d0-...", "0193f2d4-..."] }
```

`201`:

```json
{
  "id": "0193f3a0-...",
  "status": "HELD",
  "show_id": "0193f2c1-7a10-...",
  "seats": [
    { "seat_id": "0193f2d0-...", "section": "A", "row_label": "1", "number": 1, "category": "VIP", "price": 2500000 },
    { "seat_id": "0193f2d4-...", "section": "A", "row_label": "1", "number": 5, "category": "VIP", "price": 2500000 }
  ],
  "estimated_total": 5000000,
  "expires_at": "2026-12-20T19:15:00+07:00"
}
```

| Case | Response |
| --- | --- |
| 1–8 seats, all from this show, no duplicates | Otherwise `422 VALIDATION_ERROR` |
| Any seat already held, sold or off sale | `409 SEAT_UNAVAILABLE`, `details.seat_ids` lists them. No seat is held |
| Customer already has an active hold for this show | `409 ACTIVE_HOLD_EXISTS`, `details.hold_id` gives it |
| Over 8 tickets including held, paying and bought | `422 PURCHASE_LIMIT_EXCEEDED`, `details.remaining` gives how many more are allowed |
| Waiting room on, no valid admission token | `403 NOT_ADMITTED` |
| Before the show's `sale_starts_at` | `409 INVALID_STATE` |
| Too many requests from this user (more than 10 per minute, any outcome) | `429 RATE_LIMITED` with `Retry-After` |
| Seats of this show kept as long as 3 full holds (30 minutes) within an hour and never paid for | `429 RATE_LIMITED` with `Retry-After`: 15 minutes from when the last of them ended. Each hold counts for as long as it was kept, 10 minutes at most even with a checkout, so releasing a hold to pick other seats costs next to nothing |
| Same `Idempotency-Key` as an earlier hold | The original `201` response if `show_id` and the set of seats match (in any order), otherwise `422 VALIDATION_ERROR` |

`estimated_total` uses current prices. The amount to pay is fixed at checkout.

### `GET /holds/{hold_id}` (US-10)

The hold with its current `status` and `expires_at`.

### `DELETE /holds/{hold_id}` (US-12)

`HELD → RELEASED`, seats return to sale, `204`. `409 HOLD_NOT_ACTIVE` if the hold is `PAYING` or already finished.

### `POST /orders` (US-20)

Header: `Idempotency-Key` (required).

```json
{ "hold_id": "0193f3a0-..." }
```

`201`:

```json
{
  "id": "0193f3b2-...",
  "status": "PENDING",
  "show_id": "0193f2c1-7a10-...",
  "event_id": "0193f2c0-...",
  "event_title": "Year-End Concert",
  "venue_name": "My Dinh Stadium",
  "starts_at": "2026-12-31T20:00:00+07:00",
  "cancelled_at": null,
  "total": 5000000,
  "amount_received": 0,
  "paid_at": null,
  "payment": {
    "reference": "EVH7K2P9QX",
    "amount": 5000000,
    "bank_name": "MBBank",
    "account_number": "0123456789",
    "account_name": "EVENTHUB",
    "transfer_content": "EVH7K2P9QX",
    "qr_content": "00020101021238540010A000000727...",
    "expires_at": "2026-12-20T19:12:00+07:00"
  },
  "tickets": []
}
```

| Case | Response |
| --- | --- |
| Hold is `HELD` and not expired | `201`, hold moves to `PAYING`, deadline now plus 5 minutes |
| Hold expired | `410 HOLD_EXPIRED` |
| Hold was released | `409 HOLD_NOT_ACTIVE` |
| Show has already started | `409 INVALID_STATE` |
| Hold already has an order, different `Idempotency-Key` | `409 ORDER_ALREADY_EXISTS`, `details.order_id` gives it |
| Same `Idempotency-Key` as an earlier checkout | The original `201` response if `hold_id` matches, otherwise `422 VALIDATION_ERROR` |

The customer transfers `amount` with exactly `transfer_content`. `qr_content` is the text of a VietQR code that fills both in: the frontend draws it as a QR image itself. It is `null` only where `BANK_BIN` is not set, which production does not allow. `expires_at` is when the customer's time to pay ends. It does not move when reconciliation waits longer for money on its way (US-23).

Transfers with the same reference add up. `amount` is what is still due: the total, or after a transfer that was too small, only the rest. Too little leaves the order `PENDING` until its usual deadline, so the customer can top up. Too much confirms the order and flags only the surplus for a refund (US-22).

### `GET /orders/{order_id}` (US-20, US-21)

The client polls this every few seconds after showing the QR code.

```json
{
  "id": "0193f3b2-...",
  "status": "PAID",
  "show_id": "0193f2c1-7a10-...",
  "event_id": "0193f2c0-...",
  "event_title": "Year-End Concert",
  "venue_name": "My Dinh Stadium",
  "starts_at": "2026-12-31T20:00:00+07:00",
  "cancelled_at": null,
  "total": 5000000,
  "amount_received": 5000000,
  "paid_at": "2026-12-20T19:08:41+07:00",
  "payment": null,
  "tickets": [
    { "id": "0193f3c0-...", "code": "q3V9x...", "seat": { "section": "A", "row_label": "1", "number": 1 }, "category": "VIP", "price": 2500000, "checked_in_at": null }
  ]
}
```

`payment` is there only while the order is `PENDING`. The show's fields are there so a payment page opened again, with nothing but the order's ID, can say what is being paid for. `cancelled_at` is set once an admin cancels the show.

Tickets are created by a background worker. For a few seconds after `PAID`, `tickets` can be empty. Clients keep polling until it is not.

### `POST /orders/{order_id}/cancel`

For a customer who checked out and wants other seats. Only a `PENDING` order can be cancelled. Its seats go back on sale at once, and the customer can hold others right away.

`200` with the order, as `GET /orders/{order_id}` returns it: `EXPIRED`, or `NEEDS_REVIEW` if part of the money already arrived (that part is refunded by hand, and the customer gets an email). A transfer that arrives later is handled as a late transfer: if the seats are still free, the order is sold after all. `404 NOT_FOUND` for someone else's order. `409 INVALID_STATE` once the order is no longer `PENDING`.

### `POST /orders/{order_id}/resend-tickets`

`202`. Emails the tickets again. `409 INVALID_STATE` unless the order is `PAID` and its tickets have been issued, which takes a few seconds after the payment. `429 RATE_LIMITED` after 3 in an hour for the same order. `404 NOT_FOUND` for someone else's order.

### `GET /me/orders` and `GET /me/tickets` (US-25)

Newest first, with pagination. `/me/orders` returns orders in every status: `id`, `status`, `total`, `created_at`, `paid_at`, and what they are for: `show_id`, `event_id`, `event_title`, `venue_name`, `starts_at` and `cancelled_at`. `/me/tickets` returns tickets of `PAID` orders, each with its show, seat and `code` for the QR code, and also the tickets of a cancelled show, whose orders wait for a refund. `cancelled_at` is the show's, `null` unless it was cancelled.

---

## 9. Webhooks

### `POST /payments/sepay/webhook` (US-21, US-22)

Called by SePay when money arrives in the linked bank account. Not called by clients.

**Verification.** The request is signed with HMAC-SHA256 using a secret from the environment. The signature is checked over the raw request bytes, before parsing JSON. Requests with a timestamp older than 5 minutes are rejected to stop replays. A failed check returns `401 INVALID_SIGNATURE` and changes nothing. Exact header and field names follow SePay's webhook documentation and are confirmed in their sandbox before going live.

**Fields used.** SePay's transaction ID (stored as `provider_transaction_id`), the bank's reference code `referenceCode` (stored as `bank_reference`, so a transfer that reconciliation also finds under another ID is counted once), the transfer direction (only incoming money is processed), the amount, the receiving account, and the transfer content (where the payment reference is found, even when split by spaces or dashes). Money into any account other than `BANK_ACCOUNT_NUMBER` is ignored with `200`, unless it names an order: the setting is then probably wrong, so the transfer is stored as `UNMATCHED` for an admin and logged as an error. Once the setting is corrected, reconciliation finds the transfer again and applies it. The number is compared with both `accountNumber` and `subAccount`, because BIDV personal accounts report transfers only through a virtual account, whose number SePay sends in `subAccount`.

**Processing**, in one transaction:

1. Insert into `payment_events`. A transfer already stored, by transaction ID or by bank reference and amount, does nothing. If the stored one names another order, or neither names one and their texts differ, a bank has given two transfers the same reference: this one is stored too, as `UNMATCHED`, and logged as an error.
2. Find the order by the payment reference in the transfer content.
3. Apply the rules from US-21 and US-22 through `confirm_payment`, and record the `outcome`: `CONFIRMED`, `LATE_CONFIRMED` (paid after the order expired, its seats still free), `UNDERPAID`, `OVERPAID`, `AMOUNT_MISMATCH`, `NEEDS_REFUND`, `DUPLICATE_PAYMENT` or `UNMATCHED`. The [data model](data-model.md#312-payment_events) explains the flagged ones.

**Response.** `200` with `{ "success": true }` whenever the event was stored, including duplicates, unmatched references and flagged payments. Returning an error for those would only make SePay retry something already handled. A `5xx` is returned only when processing itself fails, so SePay retries later.

### `POST /webhooks/resend`

Called by Resend about emails already sent. Not called by clients.

**Verification.** Resend signs the Svix way: HMAC-SHA256, keyed with the base64 part of `RESEND_WEBHOOK_SECRET` (after `whsec_`), over `{svix-id}.{svix-timestamp}.{raw body}`. `svix-signature` may hold several space-separated `v1,<base64>` signatures while a secret is being rotated; one match is enough. A timestamp more than 5 minutes away, a wrong signature, or an empty `RESEND_WEBHOOK_SECRET` returns `401 INVALID_SIGNATURE` and changes nothing.

**Processing.** `email.bounced` with `data.bounce.type` `Permanent`, `email.complained` and `email.suppressed` set `users.email_undeliverable_at` for every address in `data.to` (case-insensitive) that is not flagged yet. Other events, and `Temporary` bounces, change nothing. `204` either way, so Resend does not retry.

---

## 10. Admin

| Endpoint | Purpose |
| --- | --- |
| `GET /admin/events?status=PENDING_REVIEW` | Review queue, oldest first |
| `POST /admin/events/{event_id}/approve` | `PENDING_REVIEW → PUBLISHED`. `409 INVALID_STATE` when every show has already started or is cancelled |
| `POST /admin/events/{event_id}/reject` | `PENDING_REVIEW → REJECTED`. Body `{ "reason": "..." }`, required |
| `PATCH /admin/events/{event_id}` | Fixes the `title`, `description` or `genre` of an event that is in review or published, without another review. `409 INVALID_STATE` while the organizer can still edit it (`DRAFT`, `REJECTED`). The old and new text are kept in the audit log |
| `PATCH /admin/ticket-categories/{category_id}` | Changes the `name` or `price` of a category, at any time. Orders already placed keep their total; a customer who holds a seat pays the new price at checkout. The old and new values are kept in the audit log |
| `GET /admin/orders?status=NEEDS_REVIEW` | Flagged orders. `status` also accepts `NEEDS_REFUND`. With `reference` (the payment reference, case ignored) or `email` (the customer's, case ignored), the orders found in any status, oldest first, and `status` narrows them to any order status; without either, any other status is `422`. Each order carries `amount_received`, which is what a refund returns: the sum of its transfers, except what is flagged and refunded on its own: `DUPLICATE_PAYMENT` transfers, and the surplus of an `OVERPAID` one |
| `GET /admin/orders/{order_id}` | One order, to answer "I paid, where are my tickets?": the fields of the list, plus `pay_by` (the payment deadline with reconciliation's extensions, only while `PENDING`), `event_title`, `starts_at`, `customer`, `seats`, `tickets` (each with `checked_in_by`, the email of whoever scanned it), `payments` (every transfer recorded for it) and `events` (issuing the tickets and each email, with `attempts`, `last_error`, `processed_at`, `failed_at`; each is deleted 90 days after it was processed, so an old order may show none) |
| `POST /admin/orders/{order_id}/resend-tickets` | `202`. As `POST /orders/{order_id}/resend-tickets`, for any order and without the hourly limit |
| `POST /admin/shows/{show_id}/cancel` | Cancels a show (the singer is ill). Body `{ "reason": "..." }`. In one transaction: every `PAID` order, and every `PENDING` one with part of its total received, goes to `NEEDS_REFUND` and its customer is emailed how much comes back; other `PENDING` orders go to `EXPIRED`; active holds expire. Returns `{ "show_id", "cancelled_at", "orders_to_refund", "orders_expired" }`. `409 INVALID_STATE` if already cancelled. The show then disappears from `GET /shows`, shows `cancelled_at` in `GET /events/{id}`, and every later transfer for it is `NEEDS_REFUND`. Invited guests are emailed too |
| `PATCH /admin/shows/{show_id}` | Moves a show, which its organizer cannot do once it has sold tickets. Body `{ "starts_at": "..." }`, in the future, within 5 years, and after `sale_starts_at`. Every customer with a `PAID`, `PENDING` or `NEEDS_REVIEW` order and every invited guest is emailed the old and new time. Those who have not paid in full are asked not to pay if the new time does not suit them. Tickets scanned more than 12 hours before the new time open the gate again: the show moved to another day with its gates already open. The time the show already has changes nothing and emails nobody, so sending it twice is safe. `409 SHOW_CANCELLED` for a cancelled show, `409 SHOW_EXISTS` if its event has another show at this venue at the new time, unless that one is cancelled |
| `POST /admin/orders/{order_id}/accept` | `NEEDS_REVIEW → PAID`, for a customer who sent slightly too little. Body `{ "note": "..." }`. The same seats are sold and the tickets issued and emailed. `409 INVALID_STATE` if a seat is taken, the show has started or the customer would pass 8 tickets. The audit log keeps how much was `short`. Revenue counts the full ticket prices, so it is higher than the money received by that amount |
| `POST /admin/orders/{order_id}/cancel` | `PAID → NEEDS_REFUND`, for one order: bought twice, or for the wrong day. Body `{ "note": "..." }`. Its tickets are deleted, so their codes are `404` at the gate; its seats go back on sale and no longer count towards the customer's 8 tickets; the customer is emailed how much comes back. Send the money, then call `/refund`. `409 INVALID_STATE` for an order that is not `PAID`, or once one of its tickets was scanned: if that was a mistake, the organizer undoes the scan first |
| `POST /admin/orders/{order_id}/refund` | `NEEDS_REVIEW` or `NEEDS_REFUND → REFUNDED`. Body `{ "note": "..." }`. The customer is emailed the amount sent back (`OrderRefunded`) |
| `POST /admin/orders/{order_id}/resolve` | `NEEDS_REVIEW → RESOLVED`. Body `{ "note": "..." }` |
| `GET /admin/payments?flagged=true` | Unresolved `UNMATCHED`, `DUPLICATE_PAYMENT` and `OVERPAID` payments. Each carries `refund_amount`: the whole transfer, or for `OVERPAID` only the surplus over the order total. An `UNMATCHED` payment that does name an order, or has another one's bank reference, says in `resolution_note` why it was not applied. `?flagged=false` lists every payment; there `refund_amount` is `null` for a payment that is not flagged |
| `POST /admin/payments/{payment_id}/resolve` | Marks a flagged payment as handled. Body `{ "note": "..." }`, appended on a new line to the note an `apply` left |
| `POST /admin/payments/{payment_id}/apply` | Applies an unresolved `UNMATCHED` payment to the order the admin identified, for a customer who mistyped the reference. Body `{ "order_id": "...", "note": "..." }`. Processed exactly like a webhook for that order, and the new `outcome` is returned. `409 INVALID_STATE` if the payment is not an unresolved `UNMATCHED` one |
| `POST /admin/venues` | Creates a venue and its seat map. At most 100,000 seats in total, otherwise `422` |
| `DELETE /admin/venues/{venue_id}` | Deletes a venue and its seats. A venue entered wrong is fixed by deleting it and creating it again. `204`; `409 INVALID_STATE` while a show uses it |
| `GET /admin/users?email=` | The first 20 users whose email starts with this, case ignored. Each item has the same fields as `GET /me` |
| `GET /admin/users/{user_id}` | One user, the same fields: who an `organizer_id` or an `admin_id` is |
| `PATCH /admin/users/{user_id}` | Changes a user's role |
| `GET /admin/outbox` | Emails and ticket issues the worker gave up on after 15 attempts, oldest first, paginated, with `last_error`, in which `<address>` stands for the customer's email address. The payload is not shown |
| `POST /admin/outbox/{event_id}/retry` | Puts such an event back in the queue with `attempts` at 0, and returns it. `409 INVALID_STATE` if the worker has not given up on it |
| `GET /admin/actions?target_id=` | What admins did to one order, payment, user, event, show, venue, ticket category or outbox event, or which scans of a ticket its organizer undid, newest first, paginated: `admin_id`, `action`, `target_id`, `details`, `created_at`. `target_id` is required |

Any transition not allowed by the state machines returns `409 INVALID_STATE`.

Every `POST`, `PATCH` and `DELETE` under `/admin` records one row in `admin_actions`, in the same transaction as the change, so an action that fails leaves none.

Whenever money has to go back to a customer, the worker emails them the amount and asks them to reply with their bank account. Nothing they reply is stored. The `reason` is `EXPIRED_SHORT` (the order expired short of the total), `CANCELLED_SHORT` (the buyer cancelled it short of the total), `AMOUNT_MISMATCH` (a late transfer short of the total), `NEEDS_REFUND` (a late transfer in full that could not be sold), `DUPLICATE_PAYMENT` (a transfer for an order already paid or closed, including one an admin applies), `OVERPAID` (only the surplus), `SHOW_CANCELLED` (an admin cancelled the show, before or after the money arrived) or `ORDER_CANCELLED` (an admin cancelled this one paid order). An order that expires with nothing received gets no email.

`POST /admin/venues` body:

```json
{
  "name": "My Dinh Stadium",
  "city": "Hanoi",
  "address": "...",
  "sections": [
    { "section": "A", "rows": [ { "row_label": "1", "seats": 20 }, { "row_label": "2", "seats": 22 } ] }
  ]
}
```

---

## 11. Implementation notes for FastAPI

- One `APIRouter` per module (`auth`, `catalog`, `queue`, `booking`, `payments`, `ticketing`, `admin`), each mounted under `/api/v1`.
- Role checks are dependencies: `get_current_user`, then `require_role("organizer")`. Each router checks ownership itself (for example `_owned_event` in `app/catalog/router.py`), and decides between 403 and 404.
- The exception handlers in `app/errors.py` give every error the body in section 1.1: domain errors, FastAPI's own validation errors (`VALIDATION_ERROR`), unknown paths and methods, and a Redis or PostgreSQL that is busy or away (`SERVICE_UNAVAILABLE`). `RequestMiddleware` in `app/observability.py` logs anything else and answers `INTERNAL_ERROR`.
- The webhook route reads `await request.body()` for the signature check before parsing, because parsing and re-serializing JSON changes the bytes.