"""US-20 checkout, US-21 webhook, US-22 wrong or late transfers, US-23 reconciliation,
US-24 tickets, US-25 my tickets, US-26 check-in."""

import asyncio
import hashlib
import hmac
import itertools
import json
import re
import socket
import time
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import func, select, update

from app import worker
from app.db import SessionLocal, redis_client
from app.mailer import when
from app.models import Hold, Order, Outbox, PaymentEvent, Show, ShowSeat, Ticket, User
from app.payments import router as payments
from app.ticketing import router as ticketing
from tests.test_booking import hold, seat_map, statuses
from tests.test_catalog import in_days, make_venue, publish

SECRET = "test-webhook-secret"
_transaction_ids = itertools.count(90_000)


async def webhook(
    client,
    amount,
    content,
    transaction_id=None,
    *,
    age=0,
    secret=SECRET,
    account="0123456789",
    sub_account=None,
    reference_code=None,
):
    transaction_id = transaction_id or next(_transaction_ids)
    body = json.dumps(
        {
            "id": transaction_id,
            "gateway": "MBBank",
            "transactionDate": "2026-12-20 19:08:33",
            "accountNumber": account,
            "subAccount": sub_account,
            "code": None,
            "content": content,
            "transferType": "in",
            "transferAmount": amount,
            "referenceCode": reference_code or f"FT{transaction_id}",
        }
    ).encode()
    ts = str(int(time.time()) - age)
    signature = hmac.new(secret.encode(), ts.encode() + b"." + body, hashlib.sha256).hexdigest()
    headers = {
        "Content-Type": "application/json",
        "X-SePay-Timestamp": ts,
        "X-SePay-Signature": f"sha256={signature}",
    }
    return await client.post("/payments/sepay/webhook", content=body, headers=headers)


async def checkout(client, headers, show_id, seat_ids, key=None) -> dict:
    r = await hold(client, headers, show_id, seat_ids)
    assert r.status_code == 201, r.text
    hold_id = r.json()["id"]
    r = await client.post(
        "/orders",
        json={"hold_id": hold_id},
        headers=headers | {"Idempotency-Key": key or str(uuid.uuid4())},
    )
    assert r.status_code == 201, r.text
    return r.json() | {"hold_id": hold_id}


async def pay(client, order) -> None:
    r = await webhook(client, order["total"], f"{order['payment']['reference']} chuyen tien")
    assert r.json() == {"success": True}


async def db(stmt):
    async with SessionLocal() as session:
        return await session.scalar(stmt)


async def overdue(hold_id, extensions=0) -> None:
    async with SessionLocal() as session:
        await session.execute(
            update(Hold)
            .where(Hold.id == hold_id)
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=1), extensions=extensions)
        )
        await session.commit()


async def start_show(show_id) -> None:
    async with SessionLocal() as session:
        await session.execute(
            update(Show)
            .where(Show.id == show_id)
            .values(starts_at=datetime.now(UTC) - timedelta(minutes=1), sale_starts_at=None)
        )
        await session.commit()


def sepay(transaction_id, amount, content, bank_reference=None) -> payments.Transfer:
    """A transfer as SePay's transactions API reports it."""
    ref = bank_reference or f"FT{transaction_id}"
    return payments.Transfer(str(transaction_id), amount, content, ref, {}, ours=True)


def no_transfers(monkeypatch) -> None:
    async def none(since):
        yield []

    monkeypatch.setattr(payments, "find_transfers", none)


def capture_emails(monkeypatch) -> list:
    sent = []
    monkeypatch.setattr(ticketing, "send_email", lambda *args, **kwargs: sent.append(args))
    return sent


async def test_checkout_then_webhook_replayed_20_times_pays_once(
    client, make_user, show, monkeypatch
):
    sent = capture_emails(monkeypatch)
    user, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]

    order = await checkout(client, h, show, seats[:2], key="pay-1")
    assert order["status"] == "PENDING"
    assert order["total"] == 2 * 2_500_000
    payment = order["payment"]
    assert re.fullmatch(r"EVH[A-HJ-NP-Z2-9]{7}", payment["reference"])
    assert payment["transfer_content"] == payment["reference"]
    assert payment["amount"] == 5_000_000
    assert payment["expires_at"].endswith("+07:00")
    assert await db(select(Hold.status).where(Hold.id == order["hold_id"])) == "PAYING"

    retry = {"hold_id": order["hold_id"]}
    r = await client.post("/orders", json=retry, headers=h | {"Idempotency-Key": "pay-1"})
    assert r.status_code == 201 and r.json()["id"] == order["id"]
    r = await client.post("/orders", json=retry, headers=h | {"Idempotency-Key": "other"})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "ORDER_ALREADY_EXISTS"
    assert r.json()["error"]["details"]["order_id"] == order["id"]

    content = f"{payment['reference'].lower()} chuyen tien"  # banks may change letter case
    results = await asyncio.gather(
        *(webhook(client, 5_000_000, content, transaction_id=777) for _ in range(20))
    )
    assert {r.status_code for r in results} == {200}
    assert await db(select(func.count()).select_from(PaymentEvent)) == 1
    assert await db(select(func.count()).select_from(Outbox)) == 1

    paid = (await client.get(f"/orders/{order['id']}", headers=h)).json()
    assert paid["status"] == "PAID" and paid["paid_at"] and paid["payment"] is None
    assert paid["tickets"] == []  # issued by the worker
    assert (await statuses(client, show))[:3] == ["SOLD", "SOLD", "AVAILABLE"]
    assert await db(select(Hold.status).where(Hold.id == order["hold_id"])) == "CONFIRMED"

    assert await ticketing.process_outbox() == 2  # OrderPaid, then TicketsIssued
    tickets = (await client.get(f"/orders/{order['id']}", headers=h)).json()["tickets"]
    assert [t["price"] for t in tickets] == [2_500_000, 2_500_000]
    assert len({t["code"] for t in tickets}) == 2
    [(to, mail, images)] = sent
    assert to == user.email and tickets[0]["code"] in mail.text
    assert [data[:8] for _, data in images] == [b"\x89PNG\r\n\x1a\n"] * 2

    mine = (await client.get("/me/tickets", headers=h)).json()
    assert {t["code"] for t in mine["items"]} == {t["code"] for t in tickets}
    assert mine["items"][0]["event_title"] == "Year-End Concert"
    orders = (await client.get("/me/orders", headers=h)).json()["items"]
    assert [o["id"] for o in orders] == [order["id"]]
    _, other_h = await make_user()
    assert (await client.get(f"/orders/{order['id']}", headers=other_h)).status_code == 404
    assert (await client.get("/me/tickets", headers=other_h)).json()["items"] == []


async def test_an_order_says_which_show_it_is_for(client, make_user, published):
    """The payment page has only the order's id after a reload."""
    show = published["show_id"]
    _, h = await make_user()
    order = await checkout(client, h, show, [(await seat_map(client, show))[0]["seat_id"]])
    event = (await client.get(f"/events/{order['event_id']}")).json()
    assert (order["show_id"], order["event_title"]) == (show, event["title"])
    assert order["venue_name"] == event["shows"][0]["venue"]["name"]
    assert (order["starts_at"], order["cancelled_at"]) == (event["shows"][0]["starts_at"], None)

    url = f"/orders/{order['id']}"
    del order["hold_id"]  # added by checkout(), not by the API
    assert (await client.get(url, headers=h)).json() == order
    [listed] = (await client.get("/me/orders", headers=h)).json()["items"]
    shared = listed.keys() & order.keys()
    assert {"show_id", "event_id", "event_title", "venue_name", "starts_at"} <= shared
    assert {k: listed[k] for k in shared} == {k: order[k] for k in shared}

    cancel = f"/admin/shows/{show}/cancel"
    await client.post(cancel, json={"reason": "Ca sĩ ốm"}, headers=published["admin"])
    cancelled = (await client.get(url, headers=h)).json()
    assert (cancelled["status"], cancelled["cancelled_at"] is None) == ("EXPIRED", False)


async def test_webhook_signature_is_checked(client, make_user, show):
    _, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    order = await checkout(client, h, show, seats[:1])
    reference = order["payment"]["reference"]

    for r in (
        await webhook(client, order["total"], reference, secret="wrong"),
        await webhook(client, order["total"], reference, age=301),  # replayed later
    ):
        assert r.status_code == 401
        assert r.json()["error"]["code"] == "INVALID_SIGNATURE"
    r = await client.post("/payments/sepay/webhook", json={"id": 1})
    assert r.status_code == 401
    assert await db(select(func.count()).select_from(PaymentEvent)) == 0
    assert (await client.get(f"/orders/{order['id']}", headers=h)).json()["status"] == "PENDING"


async def test_webhook_with_non_ascii_headers_is_a_401(client):
    now = str(int(time.time())).encode()
    # Read as latin-1: "é" breaks compare_digest on str, "²" passes isdigit() but not int().
    for timestamp, signature in [(now, b"sha256=\xe9"), (b"\xb2", b"sha256=00")]:
        headers = {"X-SePay-Timestamp": timestamp, "X-SePay-Signature": signature}
        r = await client.post("/payments/sepay/webhook", content=b"{}", headers=headers)
        assert r.status_code == 401


@pytest.mark.parametrize("digits", [400, 5_000])  # too big for a float, too long for int()
@pytest.mark.parametrize("path", ["/payments/sepay/webhook", "/webhooks/resend"])
async def test_a_webhook_timestamp_anyone_can_forge_is_a_401(client, monkeypatch, path, digits):
    monkeypatch.setattr(payments.settings, "resend_webhook_secret", "whsec_c2VjcmV0")
    headers = dict.fromkeys(("X-SePay-Timestamp", "svix-timestamp"), "9" * digits)
    r = await client.post(path, content=b"{}", headers=headers)
    assert (r.status_code, r.json()["error"]["code"]) == (401, "INVALID_SIGNATURE")


async def test_checkout_needs_an_active_hold(client, make_user, show):
    _, h = await make_user()
    _, other_h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]

    async def order_for(hold_id, headers=h):
        return await client.post(
            "/orders", json={"hold_id": hold_id}, headers=headers | {"Idempotency-Key": "k"}
        )

    hold_id = (await hold(client, h, show, seats[:1])).json()["id"]
    assert (await order_for(hold_id, other_h)).status_code == 404
    await overdue(hold_id)
    r = await order_for(hold_id)
    assert r.status_code == 410
    assert r.json()["error"]["code"] == "HOLD_EXPIRED"

    hold_id = (await hold(client, h, show, seats[1:2])).json()["id"]
    await client.delete(f"/holds/{hold_id}", headers=h)
    assert (await order_for(hold_id)).json()["error"]["code"] == "HOLD_NOT_ACTIVE"


async def test_short_transfer_is_flagged_when_the_order_expires(
    client, make_user, published, monkeypatch
):
    no_transfers(monkeypatch)
    show, admin_h = published["show_id"], published["admin"]
    _, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    order = await checkout(client, h, show, seats[:1])

    await webhook(client, 1_000, order["payment"]["reference"])
    r = (await client.get(f"/orders/{order['id']}", headers=h)).json()
    assert (r["status"], r["amount_received"]) == ("PENDING", 1_000)
    due = order["total"] - 1_000  # only the rest is asked for, in the QR code too
    assert r["payment"]["amount"] == due
    assert (await statuses(client, show))[0] == "HELD"

    await overdue(order["hold_id"], extensions=3)  # never topped up
    await payments.reconcile_payments()
    r = await client.get(f"/orders/{order['id']}", headers=h)
    assert r.json()["status"] == "NEEDS_REVIEW"
    assert await db(select(Hold.status).where(Hold.id == order["hold_id"])) == "EXPIRED"
    assert (await statuses(client, show))[0] == "AVAILABLE"

    flagged = (await client.get("/admin/orders", headers=admin_h)).json()["items"]
    assert [o["id"] for o in flagged] == [order["id"]]
    assert flagged[0]["amount_received"] == 1_000  # what the refund returns, not the total
    assert (await client.get("/admin/orders", headers=h)).status_code == 403
    url = f"/admin/orders/{order['id']}/refund"
    r = await client.post(url, json={"note": "Returned 1,000 VND"}, headers=admin_h)
    assert r.json()["status"] == "REFUNDED"
    assert r.json()["amount_received"] == 1_000
    assert r.json()["resolution_note"] == "Returned 1,000 VND"
    r = await client.post(url, json={"note": "again"}, headers=admin_h)
    assert r.json()["error"]["code"] == "INVALID_STATE"
    assert (await client.get("/admin/orders", headers=admin_h)).json()["items"] == []


async def test_short_transfer_can_be_topped_up(client, make_user, show):
    _, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    order = await checkout(client, h, show, seats[:1])
    reference = order["payment"]["reference"]

    await webhook(client, 1_000, reference)
    await webhook(client, order["total"] - 1_000, reference)
    r = (await client.get(f"/orders/{order['id']}", headers=h)).json()
    assert (r["status"], r["amount_received"]) == ("PAID", order["total"])
    assert (await statuses(client, show))[0] == "SOLD"
    outcomes = await db(select(func.array_agg(PaymentEvent.outcome)))
    assert sorted(outcomes) == ["CONFIRMED", "UNDERPAID"]


async def test_reference_split_by_spaces_or_dashes_still_matches(client, make_user, show):
    _, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    order = await checkout(client, h, show, seats[:1])
    ref = order["payment"]["reference"].lower()

    await webhook(client, order["total"], f"MBVCB.123 {ref[:3]} {ref[3:6]}-{ref[6:]} chuyen tien")
    r = (await client.get(f"/orders/{order['id']}", headers=h)).json()
    assert r["status"] == "PAID"


async def test_only_transfers_into_our_account_count(client, make_user, show):
    _, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    order = await checkout(client, h, show, seats[:1])
    reference = order["payment"]["reference"]

    # A webhook set to "all accounts" also reports money that has nothing to do with us.
    for content in ("tien nha thang 12", "EVHZZZZZZZ"):  # the second names no order there is
        r = await webhook(client, order["total"], content, account="9999999999")
        assert r.json() == {"success": True}
    assert await db(select(func.count()).select_from(PaymentEvent)) == 0

    # BIDV: the money lands in our virtual account, under another main account number.
    await webhook(client, order["total"], reference, account="9999999999", sub_account="0123456789")
    assert (await client.get(f"/orders/{order['id']}", headers=h)).json()["status"] == "PAID"


def errors(caplog) -> list[str]:
    """What Sentry would report."""
    return [r.getMessage() for r in caplog.records if r.levelname == "ERROR"]


async def test_an_orders_money_in_another_account_is_kept_and_reported(
    client, make_user, published, monkeypatch, caplog
):
    """BANK_ACCOUNT_NUMBER with a mistake in it: customers pay, no order is ever confirmed, and
    nothing said so (it happened on staging, roadmap 4.4)."""
    show, admin_h = published["show_id"], published["admin"]
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    (_, a), (_, b) = [await make_user() for _ in range(2)]
    orders = [
        await checkout(client, h, show, [seat]) for h, seat in zip((a, b), seats[:2], strict=True)
    ]
    amount, refs = orders[0]["total"], [o["payment"]["reference"] for o in orders]

    # The first one's webhook comes twice. The second one's is lost, so only the API has it.
    for _ in range(2):
        r = await webhook(client, amount, refs[0], reference_code="FT1", account="9999999999")
        assert r.json() == {"success": True}
    rows = [
        api_row(ref, amount, f"FT{n}") | {"id": f"api-{n}", "account_number": "9999999999"}
        for n, ref in enumerate(refs, 1)
    ]
    sepay_answers(monkeypatch, {"data": rows})
    assert await payments.sweep_transfers() == 1
    assert await payments.sweep_transfers() == 0
    assert ["BANK_ACCOUNT_NUMBER" in e for e in errors(caplog)] == [True, True]  # one each

    async def flagged():
        r = await client.get("/admin/payments", headers=admin_h)
        return r.json()["items"]

    kept = await flagged()
    assert [(p["transfer_content"], p["outcome"]) for p in kept] == [
        (ref, "UNMATCHED") for ref in refs
    ]
    assert all("BANK_ACCOUNT_NUMBER" in p["resolution_note"] for p in kept)
    r = (await client.get(f"/orders/{orders[0]['id']}", headers=a)).json()
    assert (r["status"], r["amount_received"]) == ("PENDING", 0)

    # An admin returns the second one's money, and the setting is put right. The next sweep finds
    # both transfers in our account: the first one counts now, the second one is over.
    url = f"/admin/payments/{kept[1]['id']}/resolve"
    await client.post(url, json={"note": "Returned"}, headers=admin_h)
    monkeypatch.setattr(payments.settings, "bank_account_number", "9999999999")
    assert await payments.sweep_transfers() == 1
    assert await payments.sweep_transfers() == 0
    # Had it been the other way round, it would be one transfer all the same.
    await webhook(client, amount, refs[0], reference_code="FT1", account="0123456789")
    for order, h, status in zip(orders, (a, b), ("PAID", "PENDING"), strict=True):
        assert (await client.get(f"/orders/{order['id']}", headers=h)).json()["status"] == status
    assert await flagged() == []
    assert await db(select(func.count()).select_from(PaymentEvent)) == 2
    assert await db(select(PaymentEvent.resolution_note).order_by(PaymentEvent.id).limit(1)) is None
    assert len(errors(caplog)) == 2


async def test_surplus_sells_the_seats_and_flags_only_the_surplus(client, make_user, published):
    show, admin_h = published["show_id"], published["admin"]
    _, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    order = await checkout(client, h, show, seats[:1])
    reference = order["payment"]["reference"]

    await webhook(client, 1_000, reference)
    await webhook(client, order["total"], reference)  # the full price again: 1,000 too much
    r = (await client.get(f"/orders/{order['id']}", headers=h)).json()
    assert (r["status"], r["amount_received"]) == ("PAID", order["total"] + 1_000)
    assert (await statuses(client, show))[0] == "SOLD"

    [flagged] = (await client.get("/admin/payments", headers=admin_h)).json()["items"]
    assert (flagged["outcome"], flagged["amount"]) == ("OVERPAID", order["total"])
    assert flagged["refund_amount"] == 1_000
    url = f"/admin/payments/{flagged['id']}/resolve"
    r = await client.post(url, json={"note": "Returned 1,000 VND"}, headers=admin_h)
    assert (r.json()["refund_amount"], r.json()["resolution_note"]) == (1_000, "Returned 1,000 VND")
    assert (await client.get("/admin/orders", headers=admin_h)).json()["items"] == []


async def test_reconciliation_extends_then_expires(client, make_user, show, monkeypatch):
    no_transfers(monkeypatch)
    _, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    order = await checkout(client, h, show, seats[:1])

    await overdue(order["hold_id"])
    assert await payments.reconcile_payments() == 1
    extended = await db(select(Hold).where(Hold.id == order["hold_id"]))
    assert (extended.status, extended.extensions) == ("PAYING", 1)
    assert extended.expires_at > datetime.now(UTC)
    assert await payments.reconcile_payments() == 0  # not due again yet
    # More time for money on its way. The customer's own time to pay stays over.
    shown = (await client.get(f"/orders/{order['id']}", headers=h)).json()["payment"]["expires_at"]
    assert datetime.fromisoformat(shown) < datetime.now(UTC)

    await overdue(order["hold_id"], extensions=3)
    await payments.reconcile_payments()
    assert (await client.get(f"/orders/{order['id']}", headers=h)).json()["status"] == "EXPIRED"
    assert (await statuses(client, show))[0] == "AVAILABLE"


@pytest.mark.parametrize("extensions", [0, 2])
async def test_two_workers_extend_an_order_once(client, make_user, show, monkeypatch, extensions):
    """The slower one must not count the time just given as over, and put the seats on sale."""
    both = asyncio.Barrier(2)

    async def none(since):
        await both.wait()  # by now each has found the order overdue
        yield []

    monkeypatch.setattr(payments, "find_transfers", none)
    _, h = await make_user()
    order = await checkout(client, h, show, [(await seat_map(client, show))[0]["seat_id"]])
    await overdue(order["hold_id"], extensions=extensions)
    await asyncio.gather(payments.reconcile_payments(), payments.reconcile_payments())
    hold = await db(select(Hold).where(Hold.id == order["hold_id"]))
    assert (hold.status, hold.extensions) == ("PAYING", extensions + 1)
    assert (await client.get(f"/orders/{order['id']}", headers=h)).json()["status"] == "PENDING"


async def test_reconciliation_expires_holds_while_sepay_is_down(
    client, make_user, show, monkeypatch
):
    async def down(since):
        raise httpx.ConnectError("SePay unreachable")
        yield  # what makes it a generator, as the real one is

    monkeypatch.setattr(payments, "find_transfers", down)
    _, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    order = await checkout(client, h, show, seats[:1])

    await overdue(order["hold_id"])
    assert await payments.reconcile_payments() == 1
    assert await db(select(Hold.extensions).where(Hold.id == order["hold_id"])) == 1

    await overdue(order["hold_id"], extensions=3)
    await payments.reconcile_payments()
    assert (await client.get(f"/orders/{order['id']}", headers=h)).json()["status"] == "EXPIRED"
    assert (await statuses(client, show))[0] == "AVAILABLE"


def sepay_api(monkeypatch, handler) -> None:
    """`handler` answers instead of SePay's transactions API."""
    real, mock = httpx.AsyncClient, httpx.MockTransport(handler)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(**kw | {"transport": mock}))
    monkeypatch.setattr(payments.settings, "sepay_api_token", "test-token")


def sepay_answers(monkeypatch, answer) -> None:
    """SePay's transactions API returns this, whatever page is asked for."""
    sepay_api(monkeypatch, lambda request: httpx.Response(200, json=answer))


def api_row(content, amount, reference) -> dict:
    return {
        "id": "0b6a0f9e",
        "account_number": "0123456789",
        "amount_in": amount,
        "transaction_content": content,
        "reference_number": reference,
    }


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param({"data": [], "meta": None}, id="meta-null"),
        pytest.param([], id="not-an-object"),
        pytest.param({"data": [None]}, id="transaction-null"),
        pytest.param({"data": [api_row("\x00", 1_000, None)]}, id="postgres-cannot-store-it"),
        pytest.param({"data": [], "meta": {"pagination": {"has_more": True}}}, id="never-ends"),
    ],
)
async def test_no_answer_of_sepay_keeps_seats_off_sale(
    client, make_user, show, monkeypatch, answer
):
    _, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    order = await checkout(client, h, show, seats[:1])
    await overdue(order["hold_id"], extensions=3)
    sepay_answers(monkeypatch, answer)
    monkeypatch.setattr(payments, "SEPAY_PAGE_PAUSE", 0)
    monkeypatch.setattr(payments, "SEPAY_PATIENCE", 0.2)

    await asyncio.wait_for(payments.reconcile_payments(), 5)
    assert (await client.get(f"/orders/{order['id']}", headers=h)).json()["status"] == "EXPIRED"
    assert (await statuses(client, show))[0] == "AVAILABLE"


async def test_a_transfer_with_the_bank_reference_of_another_orders_is_kept_for_an_admin(
    client, make_user, published, monkeypatch, caplog
):
    """A bank gave two transfers of one amount the same reference (roadmap 7.1 finds out whether
    any does). The second one's money is real too, so it must not be lost as a repeat."""
    show, admin_h = published["show_id"], published["admin"]
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    (_, a), (_, b), (_, c) = [await make_user() for _ in range(3)]
    orders = [
        await checkout(client, h, show, [seat])
        for h, seat in zip((a, b, c), seats[:3], strict=True)
    ]
    amount, refs = orders[0]["total"], [o["payment"]["reference"] for o in orders]

    # Delivered twice, then seen again under another ID, as the API shows it: one transfer.
    for transaction_id in (9_001, 9_001, 9_002):
        await webhook(client, amount, refs[0], transaction_id, reference_code="FT77")
    assert await db(select(func.count()).select_from(PaymentEvent)) == 1
    assert errors(caplog) == []

    # Two other customers' transfers. The third one's webhook is lost, so only the API has it.
    for transaction_id in (9_003, 9_003, 9_004):
        await webhook(client, amount, refs[1], transaction_id, reference_code="FT77")
    in_api = [sepay(f"api-{n}", amount, ref, "FT77") for n, ref in enumerate(refs)]

    async def found(since):
        yield in_api

    monkeypatch.setattr(payments, "find_transfers", found)
    assert await payments.sweep_transfers() == 1
    assert await payments.sweep_transfers() == 0
    assert ["another order" in e for e in errors(caplog)] == [True, True]  # one each

    kept = (await client.get("/admin/payments", headers=admin_h)).json()["items"]
    assert [(p["transfer_content"], p["outcome"], p["amount"]) for p in kept] == [
        (refs[1], "UNMATCHED", amount),
        (refs[2], "UNMATCHED", amount),
    ]
    assert all("another order" in p["resolution_note"] for p in kept)
    assert (await client.get(f"/orders/{orders[1]['id']}", headers=b)).json()["status"] == "PENDING"
    url = f"/admin/payments/{kept[0]['id']}/apply"
    body = {"order_id": orders[1]["id"], "note": "in the bank statement"}
    r = await client.post(url, json=body, headers=admin_h)
    assert (r.status_code, r.json()["outcome"]) == (200, "CONFIRMED")
    assert (await client.get(f"/orders/{orders[1]['id']}", headers=b)).json()["status"] == "PAID"


async def test_transfers_that_name_no_order_are_told_apart_by_their_text(
    client, make_user, published, monkeypatch, caplog
):
    """A bank gave them one reference, as above, and no customer wrote an order's code. The second
    one was taken for a repeat of the first: not stored, not logged, its money seen by nobody."""
    show, admin_h = published["show_id"], published["admin"]
    _, h = await make_user()
    order = await checkout(client, h, show, [(await seat_map(client, show))[0]["seat_id"]])
    amount, texts = order["total"], ["Hà mua vé", "Hồ mua vé", "Lan mua vé"]

    async def flagged() -> list[dict]:
        return (await client.get("/admin/payments", headers=admin_h)).json()["items"]

    for transaction_id, sent in [(9_001, texts[0]), (9_002, texts[1])] * 2:  # each delivered twice
        await webhook(client, amount, sent, transaction_id, reference_code="FT77")
    kept = await flagged()
    assert [(p["transfer_content"], p["outcome"]) for p in kept] == [
        (texts[0], "UNMATCHED"),
        (texts[1], "UNMATCHED"),
    ]
    body = {"order_id": order["id"], "note": "the customer sent a receipt"}
    r = await client.post(f"/admin/payments/{kept[0]['id']}/apply", json=body, headers=admin_h)
    assert r.json()["outcome"] == "CONFIRMED"

    # The API has all three, under other IDs and spaced otherwise. The third one's webhook is lost.
    in_api = [sepay(f"api-{s}", amount, s.replace(" ", "  "), "FT77") for s in texts]

    async def found(since):
        yield in_api

    monkeypatch.setattr(payments, "find_transfers", found)
    assert await payments.sweep_transfers() == 1
    assert await payments.sweep_transfers() == 0
    assert [p["transfer_content"].split() for p in await flagged()] == [
        s.split() for s in texts[1:]
    ]
    assert ["Same amount and bank reference" in e for e in errors(caplog)] == [True, True]


async def test_a_transfer_an_admin_applied_is_not_kept_again_when_it_is_seen_again(
    client, make_user, published, monkeypatch, caplog
):
    show, admin_h = published["show_id"], published["admin"]
    _, h = await make_user()
    order = await checkout(client, h, show, [(await seat_map(client, show))[0]["seat_id"]])
    await webhook(client, order["total"], "tien ve", 9_001, reference_code="FT78")
    [kept] = (await client.get("/admin/payments", headers=admin_h)).json()["items"]
    body = {"order_id": order["id"], "note": "the customer sent a receipt"}
    await client.post(f"/admin/payments/{kept['id']}/apply", json=body, headers=admin_h)

    async def found(since):
        yield [sepay("api-1", order["total"], "tien ve", "FT78")]

    monkeypatch.setattr(payments, "find_transfers", found)
    assert await payments.sweep_transfers() == 0
    await webhook(client, order["total"], "tien ve", 9_001, reference_code="FT78")
    assert await db(select(func.count()).select_from(PaymentEvent)) == 1
    assert errors(caplog) == []


async def test_a_transfer_is_recorded_however_odd_the_answer_around_it(
    client, make_user, show, monkeypatch
):
    _, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    order = await checkout(client, h, show, seats[:1])
    await overdue(order["hold_id"], extensions=3)
    transfer = api_row(order["payment"]["reference"], order["total"], "FT1")
    sepay_answers(monkeypatch, {"data": [None, transfer], "meta": None})

    await payments.reconcile_payments()
    assert (await client.get(f"/orders/{order['id']}", headers=h)).json()["status"] == "PAID"


async def test_late_transfer_sells_seats_only_if_still_free(client, make_user, show, monkeypatch):
    no_transfers(monkeypatch)
    _, a_h = await make_user()
    _, b_h = await make_user()
    _, c_h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    on_time = await checkout(client, a_h, show, seats[:1])
    too_late = await checkout(client, b_h, show, seats[1:2])
    for order in (on_time, too_late):
        await overdue(order["hold_id"], extensions=3)
    await payments.reconcile_payments()
    assert (await statuses(client, show))[:2] == ["AVAILABLE", "AVAILABLE"]

    # Seat 1 is taken by someone else before B's money arrives.
    assert (await hold(client, c_h, show, seats[1:2])).status_code == 201

    await pay(client, on_time)
    await pay(client, too_late)
    assert (await client.get(f"/orders/{on_time['id']}", headers=a_h)).json()["status"] == "PAID"
    r = await client.get(f"/orders/{too_late['id']}", headers=b_h)
    assert r.json()["status"] == "NEEDS_REFUND"
    assert (await statuses(client, show))[:2] == ["SOLD", "HELD"]
    outcomes = await db(select(func.array_agg(PaymentEvent.outcome)))
    assert sorted(outcomes) == ["LATE_CONFIRMED", "NEEDS_REFUND"]


@pytest.mark.parametrize("own", [False, True], ids=["of_another_customer", "of_their_own"])
async def test_an_overdue_hold_does_not_stop_a_late_transfer(
    client, make_user, show, monkeypatch, own
):
    """The worker has not released it yet, or is down. Its seats show as free, and anyone could
    hold them (#31), but the money went back."""
    no_transfers(monkeypatch)
    (_, h), (_, other_h) = await make_user(), await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    late = await checkout(client, h, show, seats[:4])
    await overdue(late["hold_id"], extensions=3)
    await payments.reconcile_payments()
    # On the order's own seats, or on the 5 others: with these 4, more than the limit of 8.
    r = await hold(client, *((h, show, seats[4:]) if own else (other_h, show, seats[:4])))
    assert r.status_code == 201, r.text
    await overdue(r.json()["id"])
    assert await statuses(client, show) == ["AVAILABLE"] * 9

    await pay(client, late)
    assert (await client.get(f"/orders/{late['id']}", headers=h)).json()["status"] == "PAID"
    assert await statuses(client, show) == ["SOLD"] * 4 + ["AVAILABLE"] * 5


async def test_a_show_that_has_started_sells_nothing(client, make_user, show, monkeypatch):
    no_transfers(monkeypatch)
    _, a_h = await make_user()
    _, b_h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    late = await checkout(client, a_h, show, seats[:1])
    await overdue(late["hold_id"], extensions=3)
    await payments.reconcile_payments()
    r = await hold(client, b_h, show, seats[1:2])
    assert r.status_code == 201, r.text
    await start_show(show)

    # Seats held at 19:55 cannot be checked out at 20:03 for a show at 20:00 (#93).
    headers = b_h | {"Idempotency-Key": str(uuid.uuid4())}
    r = await client.post("/orders", json={"hold_id": r.json()["id"]}, headers=headers)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "INVALID_STATE")

    # Money for an expired order arrives once the show has started: refunded, not sold (#120).
    await pay(client, late)
    r = await client.get(f"/orders/{late['id']}", headers=a_h)
    assert r.json()["status"] == "NEEDS_REFUND"
    seat = select(ShowSeat.status).where(ShowSeat.show_id == show, ShowSeat.seat_id == seats[0])
    assert await db(seat) == "AVAILABLE"


async def test_late_transfer_respects_ticket_limit(client, make_user, show, monkeypatch):
    no_transfers(monkeypatch)
    _, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    late = await checkout(client, h, show, seats[:2])
    await overdue(late["hold_id"], extensions=3)
    await payments.reconcile_payments()
    # Meanwhile the customer bought 7 more tickets: 7 + 2 would exceed 8.
    await pay(client, await checkout(client, h, show, seats[2:9]))
    await pay(client, late)
    r = await client.get(f"/orders/{late['id']}", headers=h)
    assert r.json()["status"] == "NEEDS_REFUND"


async def test_unmatched_and_duplicate_payments_are_flagged(client, make_user, published):
    show, admin_h = published["show_id"], published["admin"]
    _, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    order = await checkout(client, h, show, seats[:1])

    await webhook(client, 50_000, "chuyen tien khong co ma")
    await pay(client, order)
    await pay(client, order)  # a second, separate transfer for the same order
    assert (await client.get(f"/orders/{order['id']}", headers=h)).json()["status"] == "PAID"

    flagged = (await client.get("/admin/payments", headers=admin_h)).json()["items"]
    assert [p["outcome"] for p in flagged] == ["UNMATCHED", "DUPLICATE_PAYMENT"]
    url = f"/admin/payments/{flagged[0]['id']}/resolve"
    r = await client.post(url, json={"note": "Refunded to sender"}, headers=admin_h)
    assert r.json()["resolved_at"] is not None
    assert (await client.post(url, json={"note": "x"}, headers=admin_h)).status_code == 409
    remaining = (await client.get("/admin/payments", headers=admin_h)).json()["items"]
    assert [p["outcome"] for p in remaining] == ["DUPLICATE_PAYMENT"]
    everything = await client.get("/admin/payments", params={"flagged": False}, headers=admin_h)
    assert len(everything.json()["items"]) == 3


async def test_admin_applies_a_mistyped_transfer_to_its_order(client, make_user, published):
    show, admin_h = published["show_id"], published["admin"]
    _, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    order = await checkout(client, h, show, seats[:1])
    typo = order["payment"]["reference"][:-1] + "0"  # 0 is never in a reference
    await webhook(client, order["total"], f"{typo} chuyen tien")
    [flagged] = (await client.get("/admin/payments", headers=admin_h)).json()["items"]
    assert flagged["outcome"] == "UNMATCHED"

    url = f"/admin/payments/{flagged['id']}/apply"
    body = {"order_id": order["id"], "note": "Customer typed 0 for the last character"}
    r = await client.post(url, json=body, headers=admin_h)
    assert r.status_code == 200, r.text
    assert (r.json()["outcome"], r.json()["order_id"]) == ("CONFIRMED", order["id"])
    assert (await client.get(f"/orders/{order['id']}", headers=h)).json()["status"] == "PAID"
    paid = select(func.count()).select_from(Outbox).where(Outbox.event_type == "OrderPaid")
    assert await db(paid) == 1  # the ticket is issued as for any other payment
    assert (await client.get("/admin/payments", headers=admin_h)).json()["items"] == []
    assert (await client.post(url, json=body, headers=admin_h)).status_code == 409


async def test_confirm_payment_reads_the_order_it_locks(client, make_user, show):
    """A caller that already loaded the order must not act on a stale PENDING after another
    transfer paid it: that would sell the order twice and issue its tickets twice."""
    _, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    order = await checkout(client, h, show, seats[:1])
    async with SessionLocal() as session:
        loaded = await session.get(Order, uuid.UUID(order["id"]))
        assert loaded.status == "PENDING"
        await pay(client, order)  # meanwhile the customer's own transfer pays it
        assert await payments.confirm_payment(session, loaded.id) == "DUPLICATE_PAYMENT"
        await session.rollback()


async def test_two_transfers_for_one_order_at_once_do_not_deadlock(
    client, make_user, show, monkeypatch
):
    """Both transfers are stored before either locks the order. Storing one takes a foreign
    key lock on the order, so a plain FOR UPDATE afterwards would make them wait for each other."""
    _, h = await make_user()
    order = await checkout(client, h, show, [(await seat_map(client, show))[0]["seat_id"]])
    reference, half = order["payment"]["reference"], order["total"] // 2
    real, arrived, both_stored = payments.confirm_payment, [], asyncio.Event()

    async def after_both_are_stored(session, order_id):
        arrived.append(order_id)
        if len(arrived) == 2:
            both_stored.set()
        try:  # fixed code: the second transfer waits at the lookup and does not get here yet
            await asyncio.wait_for(both_stored.wait(), 1)
        except TimeoutError:
            pass
        return await real(session, order_id)

    monkeypatch.setattr(payments, "confirm_payment", after_both_are_stored)

    async def transfer(transaction_id):
        async with SessionLocal() as session:
            outcome = await payments.record_payment(session, sepay(transaction_id, half, reference))
            await session.commit()
            return outcome

    outcomes = await asyncio.gather(transfer("t1"), transfer("t2"), return_exceptions=True)
    assert sorted(map(str, outcomes)) == ["CONFIRMED", "UNDERPAID"], outcomes
    r = (await client.get(f"/orders/{order['id']}", headers=h)).json()
    assert (r["status"], r["amount_received"]) == ("PAID", order["total"])


async def test_reconciliation_recovers_50_dropped_webhooks(client, make_user, monkeypatch):
    """50 checkouts whose webhooks never arrive are all paid by reconciliation."""
    _, admin_h = await make_user("admin")
    _, org_h = await make_user("organizer")
    rows = {"section": "A", "rows": [{"row_label": "1", "seats": 50}]}
    venue = await make_venue(client, admin_h, sections=[rows])
    event_id = (await client.post("/events", json={"title": "Big"}, headers=org_h)).json()["id"]
    body = {
        "venue_id": venue["id"],
        "starts_at": in_days(5),
        "categories": [{"name": "GA", "price": 300_000, "sections": ["A"]}],
        "queue_enabled": False,
    }
    r = await client.post(f"/events/{event_id}/shows", json=body, headers=org_h)
    show = r.json()["id"]
    await publish(client, event_id, org_h, admin_h)

    orders = []
    for seat in await seat_map(client, show):
        _, h = await make_user()
        orders.append((h, await checkout(client, h, show, [seat["seat_id"]])))
        await overdue(orders[-1][1]["hold_id"])

    async def sepay_list(since):
        yield [
            sepay(50_000 + i, 300_000, f"{o['payment']['reference']} thanh toan")
            for i, (_, o) in enumerate(orders)
        ]

    monkeypatch.setattr(payments, "find_transfers", sepay_list)
    assert await payments.reconcile_payments() == 50
    for h, order in orders:
        assert (await client.get(f"/orders/{order['id']}", headers=h)).json()["status"] == "PAID"
    assert set(await statuses(client, show)) == {"SOLD"}
    assert await payments.reconcile_payments() == 0


async def test_ticket_issue_survives_a_worker_crash(client, make_user, show, monkeypatch):
    capture_emails(monkeypatch)
    _, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    order = await checkout(client, h, show, seats[:3])
    await pay(client, order)

    # The worker inserted the tickets, then died before marking OrderPaid processed.
    async with SessionLocal() as session:
        paid = await session.scalar(select(Outbox).where(Outbox.event_type == "OrderPaid"))
        await ticketing._issue_tickets(session, paid)
        await session.commit()
    await ticketing.process_outbox()
    assert await db(select(func.count()).select_from(Ticket)) == 3
    unprocessed = select(func.count()).select_from(Outbox).where(Outbox.processed_at.is_(None))
    assert await db(unprocessed) == 0


async def test_ticket_email_is_retried(client, make_user, show, monkeypatch):
    sent = []

    def flaky(*args, **kwargs):
        if not sent:
            sent.append("failed")
            raise OSError("SMTP down")
        sent.append(args)

    monkeypatch.setattr(ticketing, "send_email", flaky)
    _, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    await pay(client, await checkout(client, h, show, seats[:1]))

    await ticketing.process_outbox()
    email = await db(select(Outbox).where(Outbox.event_type == "TicketsIssued"))
    assert (email.attempts, email.processed_at) == (1, None)
    assert "SMTP down" in email.last_error
    assert email.next_attempt_at > datetime.now(UTC)

    async with SessionLocal() as session:
        await session.execute(update(Outbox).values(next_attempt_at=func.now()))
        await session.commit()
    assert await ticketing.process_outbox() == 1
    assert len(sent) == 2
    assert await db(select(Outbox.processed_at).where(Outbox.id == email.id)) is not None


async def test_check_in(client, make_user, published, monkeypatch):
    capture_emails(monkeypatch)
    show, org_h = published["show_id"], published["organizer"]
    _, h = await make_user()
    _, other_org_h = await make_user("organizer")
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    order = await checkout(client, h, show, seats[:2])
    await pay(client, order)
    await ticketing.process_outbox()
    first, second = (await client.get(f"/orders/{order['id']}", headers=h)).json()["tickets"]
    await start_show(show)

    async def scan(code, headers=org_h, show_id=show):
        body = {"code": code, "show_id": show_id}
        return await client.post("/check-ins", json=body, headers=headers)

    # Another show's gate refuses the ticket without using it up.
    wrong = (await scan(first["code"], show_id=str(uuid.uuid4()))).json()
    assert wrong == {"valid": False, "reason": "WRONG_SHOW"}

    r = (await scan(first["code"])).json()
    assert r["valid"] is True
    assert r["seat"] == first["seat"] and r["category"] == "VIP"
    again = (await scan(first["code"])).json()
    assert again == {
        "valid": False,
        "reason": "ALREADY_CHECKED_IN",
        "checked_in_at": r["checked_in_at"],
    }

    both_gates = await asyncio.gather(scan(second["code"]), scan(second["code"]))
    assert sorted(g.json()["valid"] for g in both_gates) == [False, True]

    assert (await scan("no-such-code")).status_code == 404
    assert (await scan(first["code"], other_org_h)).status_code == 403
    assert (await scan(first["code"], h)).status_code == 403


async def test_reconciliation_records_every_transfer(client, make_user, show, monkeypatch):
    _, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    order = await checkout(client, h, show, seats[:1])
    await overdue(order["hold_id"])

    async def paid_twice(since):
        content = f"{order['payment']['reference']} ck"
        yield [sepay("t1", order["total"], content), sepay("t2", order["total"], content)]

    monkeypatch.setattr(payments, "find_transfers", paid_twice)
    await payments.reconcile_payments()
    assert (await client.get(f"/orders/{order['id']}", headers=h)).json()["status"] == "PAID"
    outcomes = await db(select(func.array_agg(PaymentEvent.outcome)))
    assert sorted(outcomes) == ["CONFIRMED", "DUPLICATE_PAYMENT"]


async def test_one_transfer_seen_by_webhook_and_api_counts_once(
    client, make_user, show, monkeypatch
):
    """The webhook and the transactions API give one transfer different IDs; the bank's
    reference code is what they share."""
    _, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    order = await checkout(client, h, show, seats[:1])
    half, content = order["total"] // 2, f"{order['payment']['reference']} ck"
    await webhook(client, half, content, transaction_id=92704, reference_code="FT26354ABC")
    await overdue(order["hold_id"])

    async def same_transfer(since):
        uuid_id = "a1b2c3d4-e5f6-7890-abcd-ef1234567890"
        yield [payments.Transfer(uuid_id, half, content, "FT26354ABC", {}, ours=True)]

    monkeypatch.setattr(payments, "find_transfers", same_transfer)
    await payments.reconcile_payments()
    r = (await client.get(f"/orders/{order['id']}", headers=h)).json()
    assert (r["status"], r["amount_received"]) == ("PENDING", half)


async def test_reconciliation_still_expires_a_short_order(client, make_user, show, monkeypatch):
    _, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    order = await checkout(client, h, show, seats[:1])

    async def short(since):
        content = f"{order['payment']['reference']} ck"
        yield [sepay("t1", 1_000, content)]

    monkeypatch.setattr(payments, "find_transfers", short)
    await overdue(order["hold_id"])
    await payments.reconcile_payments()  # found, but short: extended like any unpaid order
    assert await db(select(Hold.extensions).where(Hold.id == order["hold_id"])) == 1
    await overdue(order["hold_id"], extensions=3)
    await payments.reconcile_payments()
    r = (await client.get(f"/orders/{order['id']}", headers=h)).json()
    assert (r["status"], r["amount_received"]) == ("NEEDS_REVIEW", 1_000)
    assert (await statuses(client, show))[0] == "AVAILABLE"


async def test_one_broken_transfer_does_not_stop_reconciliation(
    client, make_user, show, monkeypatch
):
    """Three overdue orders out of extensions. The first one's transfer cannot be stored
    (PostgreSQL cannot store NUL), the second's pays it, the third was never paid."""
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    orders = []
    for seat in seats[:3]:
        _, h = await make_user()
        orders.append(await checkout(client, h, show, [seat]))
        await overdue(orders[-1]["hold_id"], extensions=3)
    first, second, _ = orders

    async def transfers(since):
        yield [
            sepay("t1", first["total"], first["payment"]["reference"] + " \x00"),
            sepay("t2", second["total"], second["payment"]["reference"]),
        ]

    monkeypatch.setattr(payments, "find_transfers", transfers)
    await payments.reconcile_payments()
    assert (await statuses(client, show))[:3] == ["AVAILABLE", "SOLD", "AVAILABLE"]
    async with SessionLocal() as session:
        status = {
            str(o.id): o.status
            for o in await session.scalars(
                select(Order).where(Order.id.in_([uuid.UUID(o["id"]) for o in orders]))
            )
        }
    assert [status[o["id"]] for o in orders] == ["EXPIRED", "PAID", "EXPIRED"]


async def test_find_transfers_reads_every_page_of_sepay_v2(monkeypatch):
    """SePay's v2 transactions API (developer.sepay.vn/vi/sepay-api/v2/giao-dich/danh-sach)
    returns one page per call; `meta.pagination.has_more` says whether another follows."""

    def row(n, **fields):
        return {
            "id": f"0b6a0f9e-5c1d-4e7a-9f00-00000000000{n}",
            "transaction_date": "2026-12-20 19:08:33",
            "account_number": "0123456789",
            "va": None,
            "transfer_type": "in",
            "amount_in": 300000,
            "amount_out": 0,
            "accumulated": 1500000,
            "transaction_content": f"EVHABCDEF{n} chuyen tien",
            "reference_number": f"FT2635400000{n}",
            "code": None,
            "bank_brand_name": "BIDV",
            "bank_account_id": "5f8a1c2e-0d3b-4c6e-8a9f-1b2c3d4e5f60",
            "va_id": None,
            "webhook_success": 1,
        } | fields

    no_amount = row(3)
    del no_amount["amount_in"]
    pages = {
        "1": [
            row(1),
            row(2, account_number="9999999999"),
            row(5, account_number="9999999999", transaction_content="tien nha"),
            no_amount,
        ],
        # BIDV personal accounts receive through a virtual account
        "2": [row(4, account_number="19028745631", va="0123456789")],
    }
    seen = []

    def answer(request):
        seen.append(request)
        page = request.url.params["page"]
        pagination = {"total": 4, "per_page": 3, "current_page": int(page), "last_page": 2}
        meta = {"pagination": pagination | {"has_more": page == "1"}}
        return httpx.Response(200, json={"status": "success", "data": pages[page], "meta": meta})

    sepay_api(monkeypatch, answer)
    since = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
    found = [page async for page in payments.find_transfers(since)]
    assert [
        [(t.transaction_id[-1], t.amount, t.bank_reference, t.ours) for t in page] for page in found
    ] == [
        # The second is not in our account, but it may name an order. The fifth names none.
        [("1", 300_000, "FT26354000001", True), ("2", 300_000, "FT26354000002", False)],
        [("4", 300_000, "FT26354000004", True)],
    ]
    assert [r.url.params["page"] for r in seen] == ["1", "2"]
    first = seen[0]
    assert str(first.url).startswith("https://userapi.sepay.vn/v2/transactions?")
    assert first.headers["authorization"] == "Bearer test-token"
    assert dict(first.url.params) == {
        "transfer_type": "in",
        "transaction_date_from": "2026-12-20 19:00:00",  # Vietnam time
        "transaction_date_sort": "asc",
        "per_page": "100",
        "page": "1",
    }


async def test_a_slow_name_server_does_not_fail_a_call_to_sepay(monkeypatch):
    """Seen on staging: the answer with the IPv4 address came too late, so the only address was an
    IPv6 one, which containers cannot reach. The next question gets both."""

    async def sepay(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 11\r\n\r\n" + b'{"data":[]}')
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(sepay, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    real, asked = socket.getaddrinfo, []

    def getaddrinfo(host, *args, **kwargs):
        if host not in ("sepay.test", b"sepay.test"):
            return real(host, *args, **kwargs)
        asked.append(host)
        if len(asked) == 1:
            return [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::1", port, 0, 0))]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(payments.settings, "sepay_api_token", "test-token")
    monkeypatch.setattr(payments.settings, "sepay_api_url", f"http://sepay.test:{port}")
    async with server:
        found = [page async for page in payments.find_transfers(datetime.now(UTC))]
    assert found == [[]]
    assert len(asked) == 2


async def test_reused_idempotency_key_is_never_a_500(client, make_user, published):
    """The same key sent at the same moment for two shows races on the unique constraint."""
    from tests.test_catalog import make_event, make_venue

    _, h = await make_user()
    org_h, admin_h = published["organizer"], published["admin"]
    venue = await make_venue(client, admin_h, name="Second Hall")
    event_id, [other] = await make_event(client, org_h, venue["id"])
    await publish(client, event_id, org_h, admin_h)
    shows = [published["show_id"], other["id"]]
    seats = [(await seat_map(client, s))[0]["seat_id"] for s in shows]

    for round_ in range(5):
        key = f"same-{round_}"
        results = await asyncio.gather(
            *(hold(client, h, s, [seat], key=key) for s, seat in zip(shows, seats, strict=True))
        )
        codes = sorted(r.status_code for r in results)
        assert codes in ([201, 201], [201, 422]), codes  # 201 twice: the replay won the race
        for r in results:
            if r.status_code == 201:
                await client.delete(f"/holds/{r.json()['id']}", headers=h)


async def test_sweep_records_a_late_transfer_whose_webhook_was_lost(
    client, make_user, show, monkeypatch
):
    """The order expired, then the money came and its webhook never did."""
    _, h = await make_user()
    order = await checkout(client, h, show, [(await seat_map(client, show))[0]["seat_id"]])
    no_transfers(monkeypatch)
    await overdue(order["hold_id"], extensions=3)
    await payments.reconcile_payments()
    assert (await client.get(f"/orders/{order['id']}", headers=h)).json()["status"] == "EXPIRED"

    async def late(since):
        content = f"{order['payment']['reference']} ck"
        yield [  # PostgreSQL cannot store NUL, so the first one fails to save
            sepay("broken", order["total"], content + " \x00"),
            sepay("92801", order["total"], content),
        ]

    monkeypatch.setattr(payments, "find_transfers", late)
    assert await payments.sweep_transfers() == 1
    assert await payments.sweep_transfers() == 0  # already recorded
    r = (await client.get(f"/orders/{order['id']}", headers=h)).json()
    assert (r["status"], r["amount_received"]) == ("PAID", order["total"])
    assert await db(select(PaymentEvent.outcome)) == "LATE_CONFIRMED"


async def test_a_sweep_looks_back_to_the_last_one_that_finished(monkeypatch):
    """However long SePay was down, or the worker before it started, what came in meanwhile is
    still found: no person has to notice and sweep by hand."""
    looked_back, down = [], False

    async def api(since):
        looked_back.append(round((datetime.now(UTC) - since) / timedelta(hours=1)))
        if down:
            raise httpx.ConnectError("SePay unreachable")
        yield []

    monkeypatch.setattr(payments, "find_transfers", api)
    monkeypatch.setattr(payments, "_last_sweep", None)  # the worker has just started
    await payments.sweep_transfers()
    await payments.sweep_transfers()
    payments._last_sweep -= timedelta(hours=5)
    down = True
    for _ in range(2):
        with pytest.raises(httpx.ConnectError):  # the worker logs it, and the job counts as late
            await payments.sweep_transfers()
    down = False
    await payments.sweep_transfers(hours=1)  # by hand: the next one still has to look back
    await payments.sweep_transfers()
    await payments.sweep_transfers()
    assert looked_back == [48, 2, 7, 7, 1, 7, 2]


async def test_a_transfer_that_could_not_be_saved_is_tried_again_however_old(
    client, make_user, show, monkeypatch
):
    """The sweep after a long outage meets transfers hours old. One it could not save, because
    its order was busy, would be out of reach of the next sweep, which looks back two hours."""
    _, h = await make_user()
    order = await checkout(client, h, show, [(await seat_map(client, show))[0]["seat_id"]])
    now = datetime.now(UTC)

    async def api(since):
        if since < now - timedelta(hours=5):  # both are five hours old
            yield [sepay("t1", order["total"], order["payment"]["reference"])]
            yield [sepay("t2", 1_000, "\x00")]  # PostgreSQL never stores it: no use in trying again

    record_payment = payments.record_payment

    async def busy(session, transfer):
        if transfer.transaction_id == "t1":
            raise TimeoutError("the order stayed locked")
        return await record_payment(session, transfer)

    monkeypatch.setattr(payments, "find_transfers", api)
    monkeypatch.setattr(payments, "_last_sweep", now - timedelta(hours=6))
    with monkeypatch.context() as m:
        m.setattr(payments, "record_payment", busy)
        assert await payments.sweep_transfers() == 0
    assert await payments.sweep_transfers() == 1
    assert (await client.get(f"/orders/{order['id']}", headers=h)).json()["status"] == "PAID"
    assert payments._last_sweep >= now


async def test_transfers_loaded_before_sepay_fails_are_recorded(
    client, make_user, show, monkeypatch
):
    _, h = await make_user()
    order = await checkout(client, h, show, [(await seat_map(client, show))[0]["seat_id"]])
    await overdue(order["hold_id"], extensions=3)
    transfer = api_row(order["payment"]["reference"], order["total"], "FT1")

    def answer(request):
        if request.url.params["page"] == "1":
            more = {"pagination": {"has_more": True}}
            return httpx.Response(200, json={"data": [transfer], "meta": more})
        return httpx.Response(500)

    sepay_api(monkeypatch, answer)
    await payments.reconcile_payments()
    assert (await client.get(f"/orders/{order['id']}", headers=h)).json()["status"] == "PAID"


async def test_reconciliation_and_the_sweep_share_sepays_rate_limit(monkeypatch):
    """SePay refuses a fourth request within a second, whichever job sends it."""
    asked = []

    def answer(request):
        asked.append(time.monotonic())
        more = {"pagination": {"has_more": request.url.params["page"] != "3"}}
        return httpx.Response(200, json={"data": [], "meta": more})

    async def job():
        assert [page async for page in payments.find_transfers(datetime.now(UTC))] == [[]] * 3

    sepay_api(monkeypatch, answer)
    monkeypatch.setattr(payments, "SEPAY_PAGE_PAUSE", 0.05)
    await asyncio.gather(job(), job())
    assert len(asked) == 6
    assert min(b - a for a, b in itertools.pairwise(asked)) > 0.045


async def seat_status(show_id, seat_id) -> str:
    return await db(
        select(ShowSeat.status).where(ShowSeat.show_id == show_id, ShowSeat.seat_id == seat_id)
    )


async def test_cancelled_order_gives_the_seats_back_at_once(client, make_user, show):
    _, h = await make_user()
    _, stranger_h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    order = await checkout(client, h, show, seats[:2])

    # Someone else's order: as if it did not exist.
    r = await client.post(f"/orders/{order['id']}/cancel", headers=stranger_h)
    assert r.status_code == 404
    r = await client.post(f"/orders/{order['id']}/cancel", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "EXPIRED"
    assert [await seat_status(show, s) for s in seats[:2]] == ["AVAILABLE"] * 2
    # No waiting for the hold to expire before choosing other seats.
    assert (await hold(client, h, show, seats[2:4])).status_code == 201

    r = await client.post(f"/orders/{order['id']}/cancel", headers=h)
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "INVALID_STATE"


async def test_cancelling_a_partly_paid_order_asks_for_a_refund(client, make_user, show):
    _, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    order = await checkout(client, h, show, seats[:1])
    await webhook(client, order["total"] // 2, f"{order['payment']['reference']} chuyen tien")

    r = await client.post(f"/orders/{order['id']}/cancel", headers=h)
    assert r.json()["status"] == "NEEDS_REVIEW"
    payload = await db(select(Outbox.payload).where(Outbox.event_type == "MoneyToReturn"))
    assert payload["amount"] == order["total"] // 2
    assert payload["reason"] == "CANCELLED_SHORT"


async def test_cancel_and_payment_at_the_same_moment(client, make_user, show):
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    for seat in seats[:5]:
        _, h = await make_user()
        order = await checkout(client, h, show, [seat])
        content = f"{order['payment']['reference']} chuyen tien"
        await asyncio.gather(
            client.post(f"/orders/{order['id']}/cancel", headers=h),
            webhook(client, order["total"], content),
        )
        # Whichever came first, the seat was still free, so the money buys it.
        assert await db(select(Order.status).where(Order.id == order["id"])) == "PAID"
        assert await seat_status(show, seat) == "SOLD"


async def test_an_order_read_while_its_payment_is_saved_does_not_ask_for_nothing(
    client, make_user, published, monkeypatch
):
    """The order is read first, its transfers second. A payment saved in between gave PENDING with 0
    VND to pay, or less than 0, and a QR for it."""
    show, read = published["show_id"], payments._received
    _, h = await make_user()
    order = await checkout(client, h, show, [(await seat_map(client, show))[0]["seat_id"]])

    async def paid_just_before(session, order_id):
        monkeypatch.setattr(payments, "_received", read)
        await pay(client, order)
        return await read(session, order_id)

    monkeypatch.setattr(payments, "_received", paid_just_before)
    seen = (await client.get(f"/orders/{order['id']}", headers=h)).json()
    assert (seen["status"], seen["payment"]) == ("PAID", None)


# ---------- our own transfer QR (roadmap 3.13) ----------


def test_vietqr_text_matches_a_published_sample_and_another_generator():
    # NAPAS's own sample: the checksum covers everything before it.
    sample = (
        "00020101021238570010A00000072701270006970403011300110123456780208QRIBFTTA"
        "530370454061800005802VN62340107NPS68690819thanh toan don hang63042E2E"
    )
    assert payments._with_crc(sample[:-4]) == sample
    # Read from the image vietqr.app draws for this same transfer.
    assert payments.vietqr("970422", "0123456789", 5_000_000, "EVHABCDEFG") == (
        "00020101021238540010A00000072701240006970422011001234567890208QRIBFTTA"
        "5303704540750000005802VN62140810EVHABCDEFG63045738"
    )


async def test_order_carries_the_qr_for_exactly_what_is_still_due(
    client, make_user, show, monkeypatch
):
    monkeypatch.setattr(payments.settings, "bank_bin", "970422")
    _, h = await make_user()
    order = await checkout(client, h, show, [(await seat_map(client, show))[0]["seat_id"]])
    reference = order["payment"]["reference"]

    def qr(amount):
        return payments.vietqr("970422", "0123456789", amount, reference)

    assert order["payment"]["qr_content"] == qr(2_500_000)
    await webhook(client, 1_000_000, reference)
    order = (await client.get(f"/orders/{order['id']}", headers=h)).json()
    assert order["payment"]["qr_content"] == qr(1_500_000)

    # Without the bank's number there is no QR, rather than one that pays some other bank.
    monkeypatch.setattr(payments.settings, "bank_bin", "")
    order = (await client.get(f"/orders/{order['id']}", headers=h)).json()
    assert order["payment"]["qr_content"] is None


# ---------- cancelling and rescheduling a show (roadmap 3.12) ----------


async def test_cancelling_a_show_sends_each_order_where_it_belongs(
    client, make_user, published, monkeypatch
):
    sent = capture_emails(monkeypatch)
    show, admin_h = published["show_id"], published["admin"]
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    (paid_u, paid_h), (part_u, part_h), (_, unpaid_h), (_, late_h), (_, held_h) = [
        await make_user() for _ in range(5)
    ]
    paid = await checkout(client, paid_h, show, [seats[0]])
    await pay(client, paid)
    await ticketing.process_outbox()
    [ticket] = (await client.get("/me/tickets", headers=paid_h)).json()["items"]
    part = await checkout(client, part_h, show, [seats[1]])
    await webhook(client, 1_000, part["payment"]["reference"])
    unpaid = await checkout(client, unpaid_h, show, [seats[2]])
    late = await checkout(client, late_h, show, [seats[3]])
    no_transfers(monkeypatch)
    await overdue(late["hold_id"], extensions=3)
    await payments.reconcile_payments()
    held = (await hold(client, held_h, show, [seats[4]])).json()
    sent.clear()

    url = f"/admin/shows/{show}/cancel"
    r = await client.post(url, json={"reason": "Ca sĩ ốm"}, headers=admin_h)
    assert r.status_code == 200, r.text
    assert (r.json()["orders_to_refund"], r.json()["orders_expired"]) == (2, 1)
    assert (await client.post(url, json={"reason": "again"}, headers=admin_h)).status_code == 409

    async def status(order, headers) -> str:
        return (await client.get(f"/orders/{order['id']}", headers=headers)).json()["status"]

    assert [
        await status(paid, paid_h),
        await status(part, part_h),
        await status(unpaid, unpaid_h),
        await status(late, late_h),
    ] == ["NEEDS_REFUND", "NEEDS_REFUND", "EXPIRED", "EXPIRED"]
    assert (await client.get(f"/holds/{held['id']}", headers=held_h)).json()["status"] == "EXPIRED"
    assert set(await statuses(client, show)) <= {"AVAILABLE", "SOLD"}

    # One email per order with money to return, for what it paid: never the surplus twice.
    await ticketing.process_outbox()
    assert sorted((to, mail.text.count("suất diễn đã bị huỷ")) for to, mail, *_ in sent) == sorted(
        [(paid_u.email, 1), (part_u.email, 1)]
    )
    amounts = await db(
        select(func.array_agg(Outbox.payload["amount"].as_integer())).where(
            Outbox.event_type == "MoneyToReturn"
        )
    )
    assert sorted(amounts) == [1_000, paid["total"]]

    # Nothing more is sold, scanned or paid for this show.
    assert show not in [s["show_id"] for s in (await client.get("/shows")).json()["items"]]
    _, new_h = await make_user()
    for r in (
        await hold(client, new_h, show, [seats[5]]),
        await client.post(f"/shows/{show}/queue", headers=new_h),
        await client.post(
            "/orders", json={"hold_id": held["id"]}, headers=held_h | {"Idempotency-Key": "k"}
        ),
    ):
        assert (r.status_code, r.json()["error"]["code"]) == (409, "SHOW_CANCELLED")
    scan = await client.post(
        "/check-ins", json={"code": ticket["code"], "show_id": show}, headers=published["organizer"]
    )
    assert scan.json() == {"valid": False, "reason": "SHOW_CANCELLED"}
    [mine] = (await client.get("/me/tickets", headers=paid_h)).json()["items"]
    assert mine["cancelled_at"] is not None
    await webhook(client, late["total"], late["payment"]["reference"])  # the late one pays now
    assert await status(late, late_h) == "NEEDS_REFUND"
    revenue = await client.get(f"/shows/{show}/revenue", headers=published["organizer"])
    assert revenue.json()["total_revenue"] == 0

    actions = (
        await client.get("/admin/actions", params={"target_id": show}, headers=admin_h)
    ).json()["items"]
    assert [(a["action"], a["details"]) for a in actions] == [
        ("cancel_show", {"reason": "Ca sĩ ốm", "orders_to_refund": 2, "orders_expired": 1})
    ]


async def test_an_order_paid_just_before_its_show_is_cancelled_still_gets_its_tickets(
    client, make_user, published, monkeypatch
):
    """Else its sold seats have no ticket, and check.sql raises the alarm every minute."""
    sent = capture_emails(monkeypatch)
    show = published["show_id"]
    _, h = await make_user()
    order = await checkout(client, h, show, [(await seat_map(client, show))[0]["seat_id"]])
    await pay(client, order)  # the worker has not issued its tickets yet
    url = f"/admin/shows/{show}/cancel"
    r = await client.post(url, json={"reason": "Ca sĩ ốm"}, headers=published["admin"])
    assert r.json()["orders_to_refund"] == 1
    await ticketing.process_outbox()

    [ticket] = (await client.get("/me/tickets", headers=h)).json()["items"]
    assert ticket["cancelled_at"] is not None
    # Told that the money goes back, never sent tickets for a show that will not happen.
    assert [mail.text.count("suất diễn đã bị huỷ") for _, mail, *_ in sent] == [1]
    async with SessionLocal() as session:
        assert {n for _, n in await session.execute(worker.CHECKS)} == {0}


async def test_transfers_arriving_while_a_show_is_cancelled_never_end_paid(
    client, make_user, published
):
    show, admin_h = published["show_id"], published["admin"]
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    orders = [await checkout(client, (await make_user())[1], show, [seat]) for seat in seats[:4]]
    cancel = client.post(f"/admin/shows/{show}/cancel", json={"reason": "x"}, headers=admin_h)
    await asyncio.gather(cancel, *(pay(client, o) for o in orders))
    ids = [uuid.UUID(o["id"]) for o in orders]
    assert await db(select(func.array_agg(Order.status.distinct())).where(Order.id.in_(ids))) == [
        "NEEDS_REFUND"
    ]
    told = select(func.count()).where(Outbox.event_type == "MoneyToReturn")
    assert await db(told) == len(orders)  # each customer hears once


async def test_only_an_admin_moves_a_sold_show_and_every_ticket_holder_hears(
    client, make_user, published, monkeypatch
):
    sent = capture_emails(monkeypatch)
    show, org_h, admin_h = published["show_id"], published["organizer"], published["admin"]
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    buyer, buyer_h = await make_user()
    await pay(client, await checkout(client, buyer_h, show, [seats[0]]))
    await client.post(f"/shows/{show}/seats/block", json={"seat_ids": [seats[1]]}, headers=org_h)
    guest = {"seat_id": seats[1], "email": "guest@example.com", "full_name": "Khách"}
    assert (await client.post(f"/shows/{show}/invitations", json=guest, headers=org_h)).is_success
    await ticketing.process_outbox()
    sent.clear()

    later = in_days(45)
    r = await client.patch(f"/shows/{show}", json={"starts_at": later}, headers=org_h)
    assert r.status_code == 409
    r = await client.patch(f"/shows/{show}", json={"queue_enabled": True}, headers=org_h)
    assert r.status_code == 200  # everything else stays theirs

    r = await client.patch(f"/admin/shows/{show}", json={"starts_at": in_days(-1)}, headers=admin_h)
    assert r.status_code == 422
    r = await client.patch(f"/admin/shows/{show}", json={"starts_at": later}, headers=admin_h)
    assert r.status_code == 200, r.text
    assert datetime.fromisoformat(r.json()["starts_at"]) == datetime.fromisoformat(later)

    await ticketing.process_outbox()
    assert sorted(to for to, *_ in sent) == sorted([buyer.email, "guest@example.com"])
    assert all("đổi giờ" in mail.text for _, mail, *_ in sent)
    assert all("Vé của bạn vẫn dùng được" in mail.text for _, mail, *_ in sent)

    sent.clear()  # pressed twice, or sent again after a timeout: it has not moved
    r = await client.patch(f"/admin/shows/{show}", json={"starts_at": later}, headers=admin_h)
    assert r.status_code == 200
    await ticketing.process_outbox()
    assert sent == []
    [action] = (
        await client.get("/admin/actions", params={"target_id": show}, headers=admin_h)
    ).json()["items"]
    assert action["action"] == "reschedule_show"


async def buyer_and_guest(client, make_user, published) -> tuple[User, dict, str]:
    """Two people with a ticket, and the emails about it sent: one bought it (the user and their
    order), one is invited (their address)."""
    show, org_h = published["show_id"], published["organizer"]
    seats = [s["seat_id"] for s in (await seat_map(client, show))[:2]]
    buyer, h = await make_user()
    order = await checkout(client, h, show, seats[:1])
    await pay(client, order)
    await client.post(f"/shows/{show}/seats/block", json={"seat_ids": seats[1:]}, headers=org_h)
    guest = {"seat_id": seats[1], "email": "guest@example.com", "full_name": "Khách"}
    assert (await client.post(f"/shows/{show}/invitations", json=guest, headers=org_h)).is_success
    await ticketing.process_outbox()
    return buyer, order, guest["email"]


@pytest.mark.parametrize("cancelled", ["show", "order"])
async def test_a_late_email_does_not_say_that_a_cancelled_ticket_still_works(
    client, make_user, published, monkeypatch, cancelled
):
    """An admin moves a show while emails wait, then cancels it, or one order for it."""
    sent = capture_emails(monkeypatch)
    buyer, order, guest = await buyer_and_guest(client, make_user, published)
    show, admin_h = published["show_id"], published["admin"]
    sent.clear()

    later = {"starts_at": in_days(45)}
    assert (await client.patch(f"/admin/shows/{show}", json=later, headers=admin_h)).is_success
    url = f"/admin/shows/{show}" if cancelled == "show" else f"/admin/orders/{order['id']}"
    body = {"reason": "Ca sĩ ốm", "note": "mua nhầm ngày"}
    assert (await client.post(f"{url}/cancel", json=body, headers=admin_h)).is_success
    await ticketing.process_outbox()

    still_works = [to for to, mail, *_ in sent if "vẫn dùng được" in mail.text]
    assert still_works == ([] if cancelled == "show" else [guest])
    subjects = [mail.subject for to, mail, *_ in sent if to == buyer.email]
    assert [s.split(":")[0] for s in subjects] == ["Tiền cần hoàn lại"]


async def test_each_email_about_a_show_moved_twice_has_its_own_time(
    client, make_user, published, monkeypatch
):
    """Both wait, and both used to say the time the show had once they were sent."""
    sent = capture_emails(monkeypatch)
    buyer, _, guest = await buyer_and_guest(client, make_user, published)
    show = published["show_id"]
    sent.clear()

    times = [in_days(45), in_days(46)]
    for starts_at in times:
        body = {"starts_at": starts_at}
        r = await client.patch(f"/admin/shows/{show}", json=body, headers=published["admin"])
        assert r.status_code == 200, r.text
    await ticketing.process_outbox()
    first, second = [when(datetime.fromisoformat(t)) for t in times]
    for email in (buyer.email, guest):
        told = [mail.text for to, mail, *_ in sent if to == email]
        assert len(told) == 2
        assert f" sang {first}." in told[0], told[0]
        assert f" từ {first} sang {second}." in told[1], told[1]


@pytest.mark.parametrize("status", ["PENDING", "NEEDS_REVIEW"])  # the second came short
async def test_customers_still_paying_hear_that_their_show_moves(
    client, make_user, published, monkeypatch, status
):
    sent = capture_emails(monkeypatch)
    no_transfers(monkeypatch)
    show = published["show_id"]
    user, h = await make_user()
    order = await checkout(client, h, show, [(await seat_map(client, show))[0]["seat_id"]])
    if status == "NEEDS_REVIEW":
        await webhook(client, 1_000, order["payment"]["reference"])
        await overdue(order["hold_id"], extensions=3)
        await payments.reconcile_payments()
    assert await db(select(Order.status).where(Order.id == order["id"])) == status
    await ticketing.process_outbox()
    sent.clear()

    later = {"starts_at": in_days(45)}
    r = await client.patch(f"/shows/{show}", json=later, headers=published["organizer"])
    assert (r.status_code, r.json()["error"]["code"]) == (409, "INVALID_STATE")
    r = await client.patch(f"/admin/shows/{show}", json=later, headers=published["admin"])
    assert r.status_code == 200, r.text

    await ticketing.process_outbox()
    [(to, mail, *_)] = sent
    assert to == user.email
    for body in (mail.text, mail.html):  # no ticket yet, so nothing that "still works"
        assert "chưa thanh toán xong" in body and "Vé của bạn" not in body


async def test_organizer_moves_a_show_nobody_is_paying_for(
    client, make_user, published, monkeypatch
):
    show = published["show_id"]
    seats = [s["seat_id"] for s in await seat_map(client, show)]

    async def move(days) -> int:
        body = {"starts_at": in_days(days)}
        r = await client.patch(f"/shows/{show}", json=body, headers=published["organizer"])
        return r.status_code

    _, h = await make_user()
    assert (await hold(client, h, show, seats[:1])).status_code == 201
    assert await move(45) == 200  # only a hold: checking out shows the new time
    _, h = await make_user()
    order = await checkout(client, h, show, seats[1:2])
    assert await move(46) == 409
    no_transfers(monkeypatch)
    await overdue(order["hold_id"], extensions=3)
    await payments.reconcile_payments()
    assert await move(46) == 200  # nobody paid in time


async def test_funnel_counts_each_step_of_a_sale(client, make_user, published):
    show = published["show_id"]
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    buyers = [(await make_user())[1] for _ in range(3)]
    await pay(client, await checkout(client, buyers[0], show, seats[0:2]))
    await checkout(client, buyers[1], show, seats[2:3])  # never pays
    assert (await hold(client, buyers[2], show, seats[3:4])).status_code == 201  # never checks out
    from tests.test_queue import _set_show

    await _set_show(show, queue_enabled=True, sale_starts_at=datetime.now(UTC) + timedelta(hours=1))
    for h in buyers[:2]:  # before on-sale time, so not numbered yet
        assert (await client.post(f"/shows/{show}/queue", headers=h)).json()["number"] is None
    r = await client.get(f"/shows/{show}/funnel", headers=published["organizer"])
    assert r.json()["queue_joined"] == 2
    await _set_show(show, sale_starts_at=None)
    # Numbers are drawn for the first two as the third joins: each is counted once.
    assert (await client.post(f"/shows/{show}/queue", headers=buyers[2])).json()["number"] == 3

    for headers in (published["organizer"], published["admin"]):
        r = await client.get(f"/shows/{show}/funnel", headers=headers)
        assert r.status_code == 200, r.text
        funnel = r.json()
        medians = [funnel.pop("median_choosing_seconds"), funnel.pop("median_paying_seconds")]
        assert funnel == {
            "show_id": show,
            "queue_joined": 3,
            "customers": 3,
            "holds": 3,
            "checkouts": 2,
            "paid": 1,
            "hold_to_checkout_pct": 66.7,
            "checkout_to_paid_pct": 50.0,
            "waiting_for_admin": 0,
        }
        assert all(m is not None and m >= 0 for m in medians), medians

    _, stranger = await make_user("organizer")
    assert (await client.get(f"/shows/{show}/funnel", headers=stranger)).status_code == 404
    assert (await client.get(f"/shows/{show}/funnel", headers=buyers[0])).status_code == 403


async def test_the_funnel_answers_without_redis(client, published, monkeypatch):
    """Only the waiting room stops without Redis: every other number comes from PostgreSQL."""

    async def down(*_, **__):
        raise RedisConnectionError("down")

    monkeypatch.setattr(redis_client, "execute_command", down)
    r = await client.get(f"/shows/{published['show_id']}/funnel", headers=published["organizer"])
    assert r.status_code == 200, r.text
    assert (r.json()["queue_joined"], r.json()["holds"]) == (None, 0)  # unknown, not nobody
