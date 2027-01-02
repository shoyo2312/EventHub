# Flows

This document describes how the main entities change state and how the core flows run step by step. It is derived from the [requirements](requirements.md). Story IDs (US-xx) link each transition back to its requirement.

Rules that apply to every state machine below:

- Only the transitions listed in each table are allowed. Code must reject any other transition.
- No transition overwrites a concurrent one. Most are a conditional `UPDATE ... WHERE status = '<from>'`: if 0 rows change, another request got there first, and the caller returns a conflict. The rest, such as `confirm_payment` and an admin cancelling an order, lock the row first and then check its status.
- Confirming a payment always goes through one function, `confirm_payment`, whether it is called by the webhook (US-21), reconciliation (US-23) or a late transfer (US-22). There is only one code path that can sell a seat.

---

## 1. Seat

```mermaid
stateDiagram-v2
    [*] --> AVAILABLE
    AVAILABLE --> HELD: customer holds
    HELD --> AVAILABLE: hold released or expired
    HELD --> SOLD: payment confirmed
    AVAILABLE --> SOLD: late transfer, seat still free
    SOLD --> AVAILABLE: admin cancels the order
    AVAILABLE --> BLOCKED: organizer blocks
    BLOCKED --> AVAILABLE: organizer unblocks
    BLOCKED --> INVITED: organizer gives an invitation
    SOLD --> [*]
    INVITED --> BLOCKED: organizer withdraws the invitation
    INVITED --> [*]
```

| From | To | Triggered by | Story |
| --- | --- | --- | --- |
| `AVAILABLE` | `HELD` | Customer holds seats | US-10 |
| `HELD` | `AVAILABLE` | Customer releases the hold or cancels an unpaid order, cleanup job, someone else asks for a seat of an overdue hold, reconciliation finds the order still not paid in full after 3 extensions, or an admin cancels the show | US-12, US-13, US-22, US-23, 3.12 |
| `HELD` | `SOLD` | `confirm_payment` | US-21, US-23 |
| `AVAILABLE` | `SOLD` | `confirm_payment` for a late transfer while the seat is still free. The seats to sell come from `hold_seats`, because `show_seats.hold_id` was cleared when the hold expired | US-22 |
| `SOLD` | `AVAILABLE` | An admin cancels the paid order with `POST /admin/orders/{id}/cancel`. Its tickets are deleted, because a seat has one ticket and may be sold again | US-22 |
| `AVAILABLE` | `BLOCKED` | Organizer takes the seat off sale: behind a pillar, for a camera, for a sponsor. All the seats asked for, or `409` and none: a seat someone holds is never taken from them | 3.15 |
| `BLOCKED` | `AVAILABLE` | Organizer puts it back on sale | 3.15 |
| `BLOCKED` | `INVITED` | Organizer issues an invitation: a ticket at price 0 with no order, emailed to the guest | 3.15 |
| `INVITED` | `BLOCKED` | Organizer withdraws the invitation of a guest who has not come in: the ticket is deleted and the guest emailed | 3.15 |

A `SOLD` seat returns to sale only when an admin cancels its order. A customer cannot cancel a paid order, and a cancelled show keeps its `SOLD` seats, since it sells nothing more. An `INVITED` seat is not `BLOCKED`, so unblocking cannot sell it a second time: its invitation must be withdrawn first.

---

## 2. Hold

```mermaid
stateDiagram-v2
    [*] --> HELD: customer holds seats
    HELD --> PAYING: checkout
    HELD --> RELEASED: customer cancels
    HELD --> EXPIRED: 10 minutes pass
    PAYING --> PAYING: not paid in full yet, deadline plus 2 minutes
    PAYING --> CONFIRMED: transfers reach the total
    PAYING --> EXPIRED: not paid in full after 3 extensions, the buyer cancels the order, or the show is cancelled
    HELD --> EXPIRED: the show is cancelled
    EXPIRED --> CONFIRMED: late transfer before the show, seats free, within limit
    CONFIRMED --> RELEASED: admin cancels the paid order
    CONFIRMED --> [*]
    RELEASED --> [*]
    EXPIRED --> [*]
```

| From | To | Triggered by | Story |
| --- | --- | --- | --- |
| (new) | `HELD` | Customer holds seats. Expires in 10 minutes | US-10 |
| `HELD` | `PAYING` | Checkout. Deadline set to now plus 5 minutes | US-20 |
| `HELD` | `RELEASED` | Customer cancels | US-12 |
| `HELD` | `EXPIRED` | Cleanup job, after the 10-minute deadline, or before it runs, a hold request for one of its seats or by the same customer | US-13 |
| `PAYING` | `PAYING` | Reconciliation finds no transfer yet, or only part of the total. Deadline plus 2 minutes, at most 3 times | US-22, US-23 |
| `PAYING` | `CONFIRMED` | `confirm_payment` from the webhook or reconciliation, once the transfers reach the total | US-21, US-23 |
| `PAYING` | `EXPIRED` | Not paid in full after 3 extensions | US-22, US-23 |
| `PAYING` | `EXPIRED` | The buyer cancels the unpaid order with `POST /orders/{id}/cancel`. The seats go back on sale at once | |
| `HELD`, `PAYING` | `EXPIRED` | An admin cancels the show. Held seats go back to `AVAILABLE`, for a show that sells nothing | 3.12 |
| `EXPIRED` | `CONFIRMED` | Late transfer, or an admin accepting a short order, before the show starts, the seats are still free and the 8-ticket limit still holds | US-22 |
| `CONFIRMED` | `RELEASED` | An admin cancels the paid order. Its seats no longer count towards the 8-ticket limit | US-22 |

Notes:

- `HELD` and `PAYING` are the active states. The partial unique index on `holds (user_id, show_id) WHERE status IN ('HELD', 'PAYING')` guarantees at most one active hold per customer per show.
- The cleanup job only touches `HELD`. A `PAYING` hold that runs out of time is expired by reconciliation alone, because the customer may already have paid. The buyer cancelling the order and an admin cancelling the show also expire it.
- Seats of an overdue `HELD` hold do not wait for the cleanup job: `GET /shows/{id}/seats` and `/seats/status` show them as `AVAILABLE`, and `POST /holds` expires the overdue holds on the seats it asks for before taking them. So a worker that is down costs no sale.
- The 8-ticket limit counts `HELD`, `PAYING` and `CONFIRMED` holds.
- `EXPIRED` and `RELEASED` holds of the last hour decide whether the customer has to wait before the next one (US-32). Each counts from `created_at` to the earlier of `updated_at` and `expires_at`, 10 minutes at most. From 30 minutes on, `POST /holds` answers 429 until 15 minutes after the last one ended.

---

## 3. Order

```mermaid
stateDiagram-v2
    [*] --> PENDING: checkout
    PENDING --> PAID: transfers reach the total
    PENDING --> NEEDS_REVIEW: part paid, 3 extensions pass or the buyer cancels
    PENDING --> EXPIRED: no transfer after 3 extensions, or the buyer cancels
    EXPIRED --> PAID: late transfer before the show, seats free, within limit
    EXPIRED --> NEEDS_REFUND: late transfer, show started, seats gone or over limit
    EXPIRED --> NEEDS_REVIEW: late transfer, short of the total
    NEEDS_REVIEW --> PAID: admin accepts, show not started, seats free, within limit
    NEEDS_REVIEW --> REFUNDED: admin refunds
    NEEDS_REVIEW --> RESOLVED: admin closes without refund
    NEEDS_REFUND --> REFUNDED: admin refunds
    PAID --> NEEDS_REFUND: the show is cancelled, or an admin cancels the order
    PENDING --> NEEDS_REFUND: the show is cancelled, part paid
    PAID --> [*]
    REFUNDED --> [*]
    RESOLVED --> [*]
```

| From | To | Triggered by | Story |
| --- | --- | --- | --- |
| (new) | `PENDING` | Checkout, with a unique payment reference and an idempotency key | US-20 |
| `PENDING` | `PAID` | `confirm_payment`, once the transfers for the order reach its total. A surplus is flagged as `OVERPAID` on the transfer that crossed it. An admin applying an `UNMATCHED` transfer to the order goes through the same function | US-21, US-22, US-23 |
| `PENDING` | `NEEDS_REVIEW` | Reconciliation expires the order after 3 extensions with only part of the total received | US-22, US-23 |
| `PENDING` | `EXPIRED` | Reconciliation finds no transfer after 3 extensions | US-23 |
| `PENDING` | `EXPIRED` | The buyer cancels with `POST /orders/{id}/cancel` before any transfer arrived. The seats go back on sale at once. A transfer that comes after takes the late-transfer path below | |
| `PENDING` | `NEEDS_REVIEW` | The buyer cancels after part of the total arrived. That part is refunded by hand (`MoneyToReturn`, reason `CANCELLED_SHORT`) | |
| `EXPIRED` | `PAID` | Late transfer before the show starts, the seats are still free and the 8-ticket limit still holds | US-22 |
| `EXPIRED` | `NEEDS_REFUND` | Late transfer, but the show has started, the seats are sold or the limit would be exceeded | US-22 |
| `EXPIRED` | `NEEDS_REVIEW` | Late transfer short of the order total | US-22 |
| `NEEDS_REVIEW` | `PAID` | Admin accepts an order paid a little short with `POST /admin/orders/{id}/accept`. The seats are sold by the same rules as a late transfer; if they cannot be, `409` and nothing changes | US-22 |
| `NEEDS_REVIEW` | `REFUNDED` | Admin marks the money as returned | US-22 |
| `NEEDS_REVIEW` | `RESOLVED` | Admin closes the case without a refund | US-22 |
| `NEEDS_REFUND` | `REFUNDED` | Admin marks the money as returned | US-22 |
| `PAID` | `NEEDS_REFUND` | An admin cancels the show with `POST /admin/shows/{id}/cancel`. The customer is emailed (`MoneyToReturn`, reason `SHOW_CANCELLED`) the amount they paid for it. A surplus or a second transfer was already announced on its own, as `OVERPAID` or `DUPLICATE_PAYMENT` | 3.12 |
| `PENDING` | `NEEDS_REFUND` or `EXPIRED` | The same cancel of the show: `NEEDS_REFUND` with that email if part of the total arrived, otherwise `EXPIRED` | 3.12 |
| `PENDING`, `EXPIRED` | `NEEDS_REFUND` | A transfer for an order of a cancelled show, whatever its amount | 3.12 |
| `PAID` | `NEEDS_REFUND` | An admin cancels this one order with `POST /admin/orders/{id}/cancel`: bought twice, or for the wrong day. `409` once one of its tickets was scanned. The customer is emailed (`MoneyToReturn`, reason `ORDER_CANCELLED`) the amount they paid for it, by the same rule as for a cancelled show | US-22 |

Cancelling a show and a transfer for one of its orders never interleave. The cancel updates the show row first; a transfer takes `FOR SHARE` on that row before it locks the order. So either the transfer waits and then finds the show cancelled, or the cancel waits and then finds the order `PAID`. Neither leaves a `PAID` order on a cancelled show. A checkout takes the same lock: either the cancel waits and then expires its order, or the checkout waits and gets `409 SHOW_CANCELLED`. So no order stays `PENDING` on a cancelled show either.

The hold and the order always change together, in the same transaction:

| Hold | Order |
| --- | --- |
| `PAYING` | `PENDING` |
| `CONFIRMED` | `PAID`. After an admin cancelled the show: `NEEDS_REFUND`, then `REFUNDED` |
| `EXPIRED` | `EXPIRED`, `NEEDS_REVIEW` or `NEEDS_REFUND`, then `REFUNDED` or `RESOLVED` once an admin closes it |
| `RELEASED` | `NEEDS_REFUND`, then `REFUNDED`, after an admin cancelled the paid order |
| `EXPIRED` or `RELEASED` before checkout | No order |

Two kinds of transfer change no order and are flagged in `payment_events` for an admin instead:

- **Unmatched:** the payment reference matches no order, the money went into another account than `BANK_ACCOUNT_NUMBER`, or the transfer has the bank reference and amount of one for another order or with other text.
- **Duplicate payment:** a separate transfer for an order that is neither `PENDING` nor `EXPIRED`: already paid, for example by a customer who pays twice, or already flagged, refunded or closed. The order keeps its status. The extra money is refunded manually.

---

## 4. Event

```mermaid
stateDiagram-v2
    [*] --> DRAFT: organizer creates
    DRAFT --> PENDING_REVIEW: organizer submits
    PENDING_REVIEW --> PUBLISHED: admin approves
    PENDING_REVIEW --> REJECTED: admin rejects
    REJECTED --> DRAFT: organizer edits
    PUBLISHED --> [*]
```

| From | To | Triggered by | Story |
| --- | --- | --- | --- |
| (new) | `DRAFT` | Organizer creates the event | US-03 |
| `DRAFT` | `PENDING_REVIEW` | Organizer submits | US-04 |
| `PENDING_REVIEW` | `PUBLISHED` | Admin approves | US-04 |
| `PENDING_REVIEW` | `REJECTED` | Admin rejects with a reason | US-04 |
| `REJECTED` | `DRAFT` | Organizer edits the event or its shows | US-04 |

Only `PUBLISHED` events are visible to customers. A show with any `PAID` order or invited guest cannot be deleted (409 `SHOW_HAS_SALES`). Only an admin can cancel it (3.12).

---

## 5. Successful purchase

```mermaid
sequenceDiagram
    autonumber
    actor C as Customer
    participant API as EventHub API
    participant DB as PostgreSQL
    participant S as SePay
    participant W as Worker
    participant E as Email

    C->>API: POST /api/v1/holds with Idempotency-Key
    API->>DB: Lock user and show, check limit, insert hold HELD and hold_seats
    API->>DB: UPDATE seats to HELD WHERE status = AVAILABLE
    API-->>C: 201 hold_id, expires_at

    C->>API: POST /api/v1/orders with Idempotency-Key
    API->>DB: Insert order PENDING, hold to PAYING, deadline plus 5 min
    API-->>C: 201 order_id, payment QR, payment reference

    C->>S: Bank transfer by scanning the QR
    S->>API: POST /api/v1/payments/sepay/webhook, HMAC signed
    API->>API: Verify signature
    API->>DB: Insert payment_events, unique on SePay transaction ID

    alt First delivery of this transaction
        API->>DB: confirm_payment: hold CONFIRMED, seats SOLD, order PAID, outbox OrderPaid
        API-->>S: 200
    else Duplicate delivery
        API-->>S: 200, nothing changes
    end

    W->>DB: Take OrderPaid from outbox FOR UPDATE SKIP LOCKED
    W->>DB: Insert one ticket per seat the order still has (even if the show was cancelled since), add TicketsIssued to outbox, mark OrderPaid processed
    W->>DB: Take TicketsIssued from outbox FOR UPDATE SKIP LOCKED, read what to send, put it off 5 minutes, commit
    W->>E: Send the ticket email, if the order is still PAID
    W->>DB: Mark TicketsIssued processed
```

Steps 2 and 3 run in one database transaction, so a hold never exists without its seats.

Steps 11 and 12 also run in one transaction. If the API crashes between them, nothing is saved, and SePay delivers the webhook again.

Issuing tickets and sending the email are two separate outbox events:

- Steps 15 and 16 are one transaction. If the worker dies before it commits, `OrderPaid` is picked up again, and `UNIQUE (show_id, seat_id)` on `tickets` stops any duplicate. The transaction locks the order, as an admin cancelling it does: either the cancel comes after and deletes the tickets, or it came before and none are issued.
- Steps 17–19 handle the email. No transaction is open while it is sent: a mail server that is slow or hangs would keep VACUUM from cleaning up and make migrations that build an index wait. Step 17 puts the event off for 5 minutes instead, so no other sender takes it meanwhile. If the worker dies after sending but before step 19, the email is sent again after those 5 minutes, with the same `Resend-Idempotency-Key: outbox-<event id>`, so Resend drops the copy if it comes within 24 hours. A duplicate email is acceptable, a missing one is not. Emails with a link that carries a token (password reset, verifying an address, changing it) are the exception: each attempt holds a new token, so the key is `outbox-<event id>-<attempt>`. The password reset token is saved before its email goes out.

If both happened in one step, a crash right after marking the event processed but before sending would lose the email for good.

Every email is in Vietnamese, as HTML with a plain-text copy, from the templates in `app/templates/email/` (autoescaped, because event titles come from organizers). The ticket email shows each seat's QR code in the body and also attaches it as a PNG, because some mail apps block images in the body.

---

## 6. Two customers hold the same seat at the same time

```mermaid
sequenceDiagram
    actor A as Customer A
    actor B as Customer B
    participant API as EventHub API
    participant DB as PostgreSQL

    par Same moment
        A->>API: POST /api/v1/holds seat A12
    and
        B->>API: POST /api/v1/holds seat A12
    end
    API->>DB: A: UPDATE seat A12 to HELD WHERE status = AVAILABLE
    API->>DB: B: same UPDATE, waits for A's row lock
    DB-->>API: A: 1 row updated, COMMIT
    API-->>A: 201 hold created
    DB-->>API: B: re-checks the row, status is now HELD, 0 rows updated
    API->>DB: B: ROLLBACK
    API-->>B: 409 SEAT_UNAVAILABLE
```

This is the scenario the core test for US-10 repeats: 100 concurrent requests on one seat, run 50 times, with exactly 1 success each time.

---

## 7. Missing webhook (reconciliation)

```mermaid
sequenceDiagram
    participant J as Reconciliation job
    participant DB as PostgreSQL
    participant S as SePay API

    loop Every minute
        J->>DB: Read holds PAYING with deadline passed, then commit
        J->>S: Incoming transfers since the oldest of those orders, every page
        loop Each transfer not stored yet, in its own transaction
            J->>DB: record_payment, same as the webhook (confirm_payment if it matches an order)
        end
        loop Each overdue order, in its own transaction
            alt Paid by a transfer above
                J->>DB: Nothing: the hold is no longer PAYING
            else Unpaid, fewer than 3 extensions
                J->>DB: Deadline plus 2 minutes WHERE status = PAYING AND deadline passed AND extensions < 3
            else Unpaid after 3 extensions
                J->>DB: Hold EXPIRED, order EXPIRED (NEEDS_REVIEW if part was paid), seats AVAILABLE
            end
        end
    end
```

The job never keeps a transaction or a row lock open while it waits for SePay. Holding a lock during an external call would block the webhook for the same order until SePay answered. Instead, every write in the `alt` block is a conditional `UPDATE ... WHERE status = 'PAYING'`. If the webhook confirmed the order in the meantime, the update changes 0 rows and the job moves on. The same goes for an order that a second worker has just given more time: its deadline is no longer past.

The job reads SePay's v2 transactions API (`GET {SEPAY_API_URL}/transactions`), 100 transfers a page, until `meta.pagination.has_more` is `false`, pausing 0.4 seconds after each because v2 allows 3 requests a second. It applies only incoming money into `BANK_ACCOUNT_NUMBER`, either as `account_number` or as the virtual account `va`, the same rule as the webhook. Money into another account is stored for an admin if it names an order, and ignored otherwise. A row it cannot read is logged and skipped. Each page is recorded before the next one is asked for, so a failure on the way does not lose what came before it. Transfers already applied to an order are skipped with one query a page. Each remaining transfer, and then each order, is handled in its own transaction, so one that fails is logged and the others carry on.

If the SePay API fails, the job treats the run as "no transfer found". Holds keep using up their extensions and expire, instead of blocking seats for as long as SePay is down. An answer the job cannot read, or one that has not ended after 120 seconds, counts as a failure too. A `meta` or a row sent as `null` does not stop the other transfers of the answer from being recorded.

If a transfer arrives after this job expired the order, the webhook still reaches `confirm_payment`, which follows the late-transfer rules in US-22. If that webhook is lost too, `sweep_transfers` catches it: every 10 minutes the worker records the transfers that are not stored yet, whatever state their order is in, going back to 2 hours before its last sweep that finished. The first sweep after an outage of SePay therefore covers all of it, however long it was. A transfer that could not be saved, because its order stayed locked for example, is tried again by the next sweep. A worker that has just started looks back 48 hours; to look further back, run `sweep_transfers(hours=...)` by hand.
