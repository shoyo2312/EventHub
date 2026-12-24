"""Admin gaps: refund amounts, resolution notes, venues, demoting admins, submit racing show
edits, searching orders and users, the audit log, and telling customers about money to return."""

import asyncio
import re
import uuid
from contextlib import asynccontextmanager

import pytest
from sqlalchemy import func, select, text, update

from app import worker
from app.db import SessionLocal, engine
from app.models import Event, Order, Outbox, PaymentEvent, Seat, Show, Ticket, User
from app.payments import router as payments
from app.ticketing import router as ticketing
from tests.test_booking import hold, seat_map
from tests.test_catalog import CATEGORIES, VENUE, in_days, make_event, make_venue, publish
from tests.test_payments import (
    capture_emails,
    checkout,
    db,
    no_transfers,
    overdue,
    pay,
    start_show,
    webhook,
)


@asynccontextmanager
async def stalled(sql: str):
    """Runs `sql` (a lock) in its own transaction and holds it until the block ends."""
    async with engine.connect() as conn:
        await conn.execute(text(sql))
        yield
        await conn.rollback()


async def blocked_or_done(task: asyncio.Future, waiters: int) -> None:
    """Waits until `task` finished or `waiters` queries of this database wait on a lock."""
    waiting = text(
        "SELECT count(*) FROM pg_stat_activity"
        " WHERE wait_event_type = 'Lock' AND datname = current_database()"
    )
    for _ in range(250):
        if task.done() or await db(waiting) >= waiters:
            return
        await asyncio.sleep(0.02)
    raise AssertionError(f"neither finished nor {waiters} queries waiting on a lock")


# ---------- payments ----------


async def test_only_flagged_payments_have_a_refund_amount(client, make_user, published):
    show, admin_h = published["show_id"], published["admin"]
    _, h = await make_user()
    order = await checkout(client, h, show, [(await seat_map(client, show))[0]["seat_id"]])
    await pay(client, order)

    r = await client.get("/admin/payments", params={"flagged": False}, headers=admin_h)
    [confirmed] = r.json()["items"]
    assert (confirmed["outcome"], confirmed["refund_amount"]) == ("CONFIRMED", None)


async def test_resolving_an_applied_transfer_keeps_the_apply_note(client, make_user, published):
    show, admin_h = published["show_id"], published["admin"]
    _, h = await make_user()
    order = await checkout(client, h, show, [(await seat_map(client, show))[0]["seat_id"]])
    typo = order["payment"]["reference"][:-1] + "0"  # 0 is never in a reference
    await webhook(client, order["total"] + 1_000, f"{typo} chuyen tien")
    [flagged] = (await client.get("/admin/payments", headers=admin_h)).json()["items"]
    url = f"/admin/payments/{flagged['id']}"

    body = {"order_id": order["id"], "note": "Customer typed 0 for the last character"}
    r = await client.post(f"{url}/apply", json=body, headers=admin_h)
    assert r.json()["outcome"] == "OVERPAID"
    r = await client.post(f"{url}/resolve", json={"note": "Returned 1,000 VND"}, headers=admin_h)
    assert r.json()["resolution_note"] == (
        "Customer typed 0 for the last character\nReturned 1,000 VND"
    )


async def test_applying_a_transfer_locks_its_order_first(client, make_user, published):
    """A webhook locks the order, then meets the transfer stored earlier. An admin who took the
    two the other way round could wait for it while it waits for them: one gets an error."""
    show, admin_h = published["show_id"], published["admin"]
    _, h = await make_user()
    order = await checkout(client, h, show, [(await seat_map(client, show))[0]["seat_id"]])
    ref = order["payment"]["reference"]
    await webhook(client, order["total"], ref, account="9999999999")  # kept for an admin
    [kept] = (await client.get("/admin/payments", headers=admin_h)).json()["items"]

    async with stalled(f"SELECT 1 FROM orders WHERE id = '{order['id']}' FOR UPDATE"):
        body = {"order_id": order["id"], "note": "The account is ours too"}
        url = f"/admin/payments/{kept['id']}/apply"
        applying = asyncio.create_task(client.post(url, json=body, headers=admin_h))
        await blocked_or_done(applying, 1)
        assert await db(select(PaymentEvent.id).with_for_update(nowait=True))  # not locked yet
    assert (await applying).json()["outcome"] == "CONFIRMED"


# ---------- venues ----------


async def test_venue_seat_total_is_capped(client, make_user):
    """Each level has its own limit, but 100 sections x 200 rows x 500 seats is 10 million
    seats, built in memory in one request."""
    _, admin_h = await make_user("admin")
    full = [{"row_label": str(r), "seats": 500} for r in range(200)]  # 100,000 seats
    sections = [
        {"section": "A", "rows": full},
        {"section": "B", "rows": [{"row_label": "1", "seats": 1}]},
    ]
    r = await client.post("/admin/venues", json=VENUE | {"sections": sections}, headers=admin_h)
    assert r.status_code == 422
    [field] = r.json()["error"]["details"]["fields"]
    assert "at most 100000 seats" in field["message"]


async def test_venue_is_deleted_only_while_no_show_uses_it(client, make_user):
    _, admin_h = await make_user("admin")
    venue = await make_venue(client, admin_h)
    url = f"/admin/venues/{venue['id']}"
    assert (await client.delete(url, headers=admin_h)).status_code == 204
    assert (await client.delete(url, headers=admin_h)).status_code == 404

    _, _, _, used = await _draft_with_one_show(client, make_user)
    r = await client.delete(f"/admin/venues/{used['id']}", headers=admin_h)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "INVALID_STATE")
    seats = select(func.count()).select_from(Seat).where(Seat.venue_id == uuid.UUID(used["id"]))
    assert await db(seats) == 9


# ---------- roles ----------


async def test_admin_cannot_remove_own_admin_role(client, make_user):
    admin, h = await make_user("admin")
    r = await client.patch(f"/admin/users/{admin.id}", json={"role": "customer"}, headers=h)
    assert r.status_code == 409
    assert (await client.get("/me", headers=h)).json()["role"] == "admin"


async def test_two_admins_demoting_each_other_leave_one_admin(client, make_user):
    a, a_h = await make_user("admin")
    b, b_h = await make_user("admin")
    demote = {"role": "customer"}
    async with stalled("SELECT 1 FROM users WHERE role = 'admin' FOR UPDATE"):
        both = asyncio.gather(
            client.patch(f"/admin/users/{b.id}", json=demote, headers=a_h),
            client.patch(f"/admin/users/{a.id}", json=demote, headers=b_h),
        )
        await blocked_or_done(both, waiters=2)  # both got past the role check

    codes = sorted(r.status_code for r in await both)
    assert codes == [200, 403]
    assert await db(select(func.count()).select_from(User).where(User.role == "admin")) == 1


# ---------- submit racing show edits ----------


async def _draft_with_one_show(client, make_user) -> tuple[dict, str, dict, dict]:
    _, admin_h = await make_user("admin")
    _, org_h = await make_user("organizer")
    venue = await make_venue(client, admin_h)
    event_id, [show] = await make_event(client, org_h, venue["id"])
    return org_h, event_id, show, venue


async def test_submit_waits_for_a_show_being_added(client, make_user):
    org_h, event_id, _, venue = await _draft_with_one_show(client, make_user)
    body = {"venue_id": venue["id"], "starts_at": in_days(40), "categories": CATEGORIES}

    async with stalled("LOCK TABLE ticket_categories IN ACCESS EXCLUSIVE MODE"):
        add = asyncio.create_task(
            client.post(f"/events/{event_id}/shows", json=body, headers=org_h)
        )
        await blocked_or_done(add, waiters=1)
        submit = asyncio.create_task(client.post(f"/events/{event_id}/submit", headers=org_h))
        await blocked_or_done(submit, waiters=2)
        assert not submit.done(), "submit went ahead while a show was being added"

    assert (await add).status_code == 201
    assert (await submit).status_code == 200
    shows = select(func.count()).select_from(Show).where(Show.event_id == uuid.UUID(event_id))
    assert await db(shows) == 2


async def test_submit_while_the_only_show_is_deleted_is_refused(client, make_user):
    """submit's EXISTS(show) must be read after the delete commits, not from a snapshot
    taken while the show was still there."""
    org_h, event_id, show, _ = await _draft_with_one_show(client, make_user)

    async with stalled("LOCK TABLE ticket_categories IN ACCESS EXCLUSIVE MODE"):
        delete = asyncio.create_task(client.delete(f"/shows/{show['id']}", headers=org_h))
        await blocked_or_done(delete, waiters=1)
        submit = asyncio.create_task(client.post(f"/events/{event_id}/submit", headers=org_h))
        await blocked_or_done(submit, waiters=2)

    assert (await delete).status_code == 204
    assert (await submit).status_code == 409
    status = select(Event.status).where(Event.id == uuid.UUID(event_id))
    assert await db(status) == "DRAFT"


@pytest.mark.parametrize("what", ["show", "price"])
async def test_an_edit_that_waits_for_its_show_to_be_deleted_is_a_404(client, make_user, what):
    org_h, _, show, _ = await _draft_with_one_show(client, make_user)
    url, body = {
        "show": (f"/shows/{show['id']}", {"starts_at": in_days(50)}),
        "price": (f"/ticket-categories/{show['categories'][0]['id']}", {"price": 1_000}),
    }[what]
    # The deletion stops at its last step.
    async with stalled(f"SELECT 1 FROM shows WHERE id = '{show['id']}' FOR KEY SHARE"):
        delete = asyncio.create_task(client.delete(f"/shows/{show['id']}", headers=org_h))
        await blocked_or_done(delete, waiters=1)
        edit = asyncio.create_task(client.patch(url, json=body, headers=org_h))
        await blocked_or_done(edit, waiters=2)

    assert (await delete).status_code == 204
    assert (await edit).status_code == 404


async def test_a_show_added_while_its_venue_is_deleted_is_refused(client, make_user):
    org_h, event_id, _, _ = await _draft_with_one_show(client, make_user)
    _, admin_h = await make_user("admin")
    venue = await make_venue(client, admin_h)
    body = {"venue_id": venue["id"], "starts_at": in_days(40), "categories": CATEGORIES}
    async with stalled("LOCK TABLE admin_actions IN ACCESS EXCLUSIVE MODE"):
        delete = asyncio.create_task(client.delete(f"/admin/venues/{venue['id']}", headers=admin_h))
        await blocked_or_done(delete, waiters=1)
        add = asyncio.create_task(
            client.post(f"/events/{event_id}/shows", json=body, headers=org_h)
        )
        await blocked_or_done(add, waiters=2)

    assert (await delete).status_code == 204
    r = await add
    assert (r.status_code, r.json()["error"]["message"]) == (422, "Venue not found.")


# ---------- search ----------


async def test_admin_finds_any_order_by_reference_or_email(client, make_user, published):
    show, admin_h = published["show_id"], published["admin"]
    user, h = await make_user(email="Buyer.Search@example.com")
    order = await checkout(client, h, show, [(await seat_map(client, show))[0]["seat_id"]])
    await pay(client, order)

    async def found(**params):
        r = await client.get("/admin/orders", params=params, headers=admin_h)
        assert r.status_code == 200, r.text
        return [(o["id"], o["status"]) for o in r.json()["items"]]

    paid = [(order["id"], "PAID")]
    assert await found(reference=order["payment"]["reference"].lower()) == paid
    assert await found(email="buyer.search@EXAMPLE.com") == paid
    assert await found(email=user.email, status="PAID") == paid
    assert await found(email=user.email, status="PENDING") == []
    assert await found() == []  # no search: still only the flagged queue


async def test_listing_unflagged_orders_needs_a_search(client, make_user):
    _, admin_h = await make_user("admin")
    r = await client.get("/admin/orders", params={"status": "PAID"}, headers=admin_h)
    assert r.status_code == 422, r.text


async def test_admin_finds_a_user_by_email(client, make_user):
    _, admin_h = await make_user("admin")
    user, _ = await make_user(email="Organizer.Search@example.com")
    url = "/admin/users"
    r = await client.get(url, params={"email": "organizer.search@example.COM"}, headers=admin_h)
    assert [(u["id"], u["role"]) for u in r.json()] == [(str(user.id), "customer")]
    r = await client.get(url, params={"email": "nobody@example.com"}, headers=admin_h)
    assert r.json() == []


async def test_admin_reads_who_an_id_is(client, make_user):
    admin, admin_h = await make_user("admin")
    _, h = await make_user("organizer")
    r = await client.get(f"/admin/users/{admin.id}", headers=admin_h)
    assert (r.json()["email"], r.json()["role"]) == (admin.email, "admin")
    assert (await client.get(f"/admin/users/{uuid.uuid4()}", headers=admin_h)).status_code == 404
    assert (await client.get(f"/admin/users/{admin.id}", headers=h)).status_code == 403


async def test_admin_finds_users_by_the_start_of_their_email(client, make_user):
    _, admin_h = await make_user("admin")
    for email in ("Lan.Nguyen@example.com", "lan.tran@example.com", "minh@example.com"):
        await make_user(email=email)

    async def found(email):
        r = await client.get("/admin/users", params={"email": email}, headers=admin_h)
        return [u["email"] for u in r.json()]

    assert await found("LAN.") == ["Lan.Nguyen@example.com", "lan.tran@example.com"]
    assert await found("lan_") == []  # typed characters, not LIKE wildcards
    assert await found("%") == []


# ---------- one order, resending tickets, dead letters (roadmap 3.9) ----------


async def test_admin_order_detail_tells_where_an_order_is(client, make_user, published):
    show, admin_h = published["show_id"], published["admin"]
    user, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    order = await checkout(client, h, show, seats[:2])
    url = f"/admin/orders/{order['id']}"

    r = await client.get(url, headers=admin_h)
    assert r.status_code == 200, r.text
    detail = r.json()
    assert (detail["status"], detail["customer"]["email"]) == ("PENDING", user.email)
    assert detail["pay_by"] == order["payment"]["expires_at"]
    assert [(s["section"], s["number"], s["price"]) for s in detail["seats"]] == [
        ("A", 1, 2_500_000),
        ("A", 2, 2_500_000),
    ]
    assert (detail["payments"], detail["tickets"], detail["events"]) == ([], [], [])

    await pay(client, order)
    await pay(client, order)  # a second transfer, flagged on its own
    await worker.issue_tickets()
    detail = (await client.get(url, headers=admin_h)).json()
    assert (detail["status"], detail["pay_by"]) == ("PAID", None)
    assert [p["outcome"] for p in detail["payments"]] == ["CONFIRMED", "DUPLICATE_PAYMENT"]
    assert len(detail["tickets"]) == 2
    events = {e["event_type"]: e for e in detail["events"]}
    assert events.keys() == {"OrderPaid", "MoneyToReturn", "TicketsIssued"}
    assert events["OrderPaid"]["processed_at"] and not events["TicketsIssued"]["processed_at"]

    r = await client.get(f"/admin/orders/{uuid.uuid4()}", headers=admin_h)
    assert r.status_code == 404


async def test_admin_resends_the_tickets_of_a_paid_order(client, make_user, published, monkeypatch):
    sent = capture_emails(monkeypatch)
    show, admin_h = published["show_id"], published["admin"]
    user, h = await make_user()
    order = await checkout(client, h, show, [(await seat_map(client, show))[0]["seat_id"]])
    url = f"/admin/orders/{order['id']}/resend-tickets"

    assert (await client.post(url, headers=admin_h)).status_code == 409  # not paid
    await pay(client, order)
    # Paid, but the worker has not issued the tickets yet: the email would have none in it.
    assert (await client.post(url, headers=admin_h)).status_code == 409
    await worker.issue_tickets()
    assert await worker.send_emails() == 1

    assert (await client.post(url, headers=admin_h)).status_code == 202
    assert await worker.send_emails() == 1
    assert [to for to, *_ in sent] == [user.email] * 2
    assert sent[1][1].text == sent[0][1].text  # the same tickets
    r = await client.get("/admin/actions", params={"target_id": order["id"]}, headers=admin_h)
    assert [a["action"] for a in r.json()["items"]] == ["resend_tickets"]
    r = await client.post(f"/admin/orders/{uuid.uuid4()}/resend-tickets", headers=admin_h)
    assert r.status_code == 404


async def test_admin_retries_an_email_the_worker_gave_up_on(
    client, make_user, published, monkeypatch
):
    show, admin_h = published["show_id"], published["admin"]
    _, h = await make_user()
    order = await checkout(client, h, show, [(await seat_map(client, show))[0]["seat_id"]])
    await pay(client, order)
    await worker.issue_tickets()

    def down(*_, **__):
        raise OSError("mail quota reached")

    monkeypatch.setattr(ticketing, "send_email", down)
    async with SessionLocal() as session:
        await session.execute(update(Outbox).values(attempts=ticketing.MAX_ATTEMPTS - 1))
        await session.commit()
    await worker.send_emails()

    [failed] = (await client.get("/admin/outbox?failed=true", headers=admin_h)).json()["items"]
    assert (failed["event_type"], failed["aggregate_id"]) == ("TicketsIssued", order["id"])
    assert "mail quota reached" in failed["last_error"]

    sent = capture_emails(monkeypatch)
    url = f"/admin/outbox/{failed['id']}/retry"
    r = await client.post(url, headers=admin_h)
    assert (r.status_code, r.json()["attempts"], r.json()["failed_at"]) == (200, 0, None)
    assert (await client.post(url, headers=admin_h)).status_code == 409  # no longer failed
    r = await client.post(f"/admin/outbox/{uuid.uuid4()}/retry", headers=admin_h)
    assert r.status_code == 404
    assert (await client.get("/admin/outbox", headers=admin_h)).json()["items"] == []
    assert await worker.send_emails() == 1
    assert len(sent) == 1
    r = await client.get("/admin/actions", params={"target_id": failed["id"]}, headers=admin_h)
    assert [a["action"] for a in r.json()["items"]] == ["retry_event"]


async def test_every_admin_route_is_for_admins_only(client, make_user):
    """Reads the routes from the app, so one added later is checked too."""
    from app.admin.router import router

    others = [(await make_user(role))[1] for role in ("customer", "organizer")]
    routes = [
        (method, re.sub(r"\{\w+\}", str(uuid.uuid4()), route.path))
        for route in router.routes
        for method in route.methods
    ]
    assert len(routes) >= 23
    for method, path in routes:
        assert path.startswith("/admin/")
        assert (await client.request(method, path)).status_code == 401, (method, path)
        for headers in others:
            r = await client.request(method, path, headers=headers)
            assert r.status_code == 403, (method, path)


# ---------- audit log ----------


async def test_admin_actions_are_recorded_with_the_admin(client, make_user):
    admin, admin_h = await make_user("admin")
    user, _ = await make_user()
    role = {"role": "organizer"}
    assert (await client.patch(f"/admin/users/{user.id}", json=role, headers=admin_h)).is_success
    r = await client.patch(f"/admin/users/{uuid.uuid4()}", json=role, headers=admin_h)
    assert r.status_code == 404

    r = await client.get("/admin/actions", params={"target_id": str(user.id)}, headers=admin_h)
    [action] = r.json()["items"]
    assert (action["admin_id"], action["action"]) == (str(admin.id), "set_role")
    assert action["details"] == role
    assert await db(text("SELECT count(*) FROM admin_actions")) == 1  # the 404 left none


def test_every_admin_write_is_audited():
    from app.admin.router import Audit, router

    writes = [r for r in router.routes if r.methods & {"POST", "PATCH", "PUT", "DELETE"}]
    assert len(writes) == 17
    for route in writes:
        assert any(d.call is Audit for d in route.dependant.dependencies), route.path


# ---------- money to return ----------


async def money_to_return() -> list[tuple[str, int]]:
    async with SessionLocal() as session:
        stmt = select(Outbox.payload).where(Outbox.event_type == "MoneyToReturn")
        return sorted((p["reason"], p["amount"]) for p in await session.scalars(stmt))


async def test_money_to_return_is_announced_once_per_flagged_amount(
    client, make_user, published, monkeypatch
):
    no_transfers(monkeypatch)
    show = published["show_id"]
    seats = [s["seat_id"] for s in await seat_map(client, show)]

    async def order(seat):  # each its own customer: one live hold per customer and show
        return await checkout(client, (await make_user())[1], show, [seat])

    paid = await order(seats[0])
    await pay(client, paid)
    await pay(client, paid)  # a second transfer for a paid order
    over = await order(seats[1])
    await webhook(client, 1_000, over["payment"]["reference"])
    await webhook(client, over["total"], over["payment"]["reference"])  # 1,000 too much
    short, idle, late = await order(seats[2]), await order(seats[3]), await order(seats[4])
    await webhook(client, 1_000, short["payment"]["reference"])
    for o in (short, idle, late):
        await overdue(o["hold_id"], extensions=3)
    await payments.reconcile_payments()  # short is flagged; idle and late expire with nothing
    await webhook(client, 1_000, idle["payment"]["reference"])  # late and short
    await start_show(show)
    await pay(client, late)  # late, in full, but the show has started

    assert await money_to_return() == sorted(
        [
            ("DUPLICATE_PAYMENT", paid["total"]),
            ("OVERPAID", 1_000),  # only the surplus
            ("EXPIRED_SHORT", 1_000),
            ("AMOUNT_MISMATCH", 1_000),
            ("NEEDS_REFUND", late["total"]),
        ]
    )


@pytest.mark.parametrize(
    "steps, on_order, on_transfers",
    [
        pytest.param([2_500_000, "cancel"], 2_500_000, 0, id="exact"),
        pytest.param([2_501_000, "cancel"], 2_500_000, 1_000, id="surplus"),
        pytest.param([1_000, 2_500_000, "cancel"], 2_500_000, 1_000, id="surplus-in-two"),
        pytest.param([2_500_000, 2_500_000, "cancel"], 2_500_000, 2_500_000, id="paid-twice"),
        pytest.param([1_000, "cancel"], 1_000, 0, id="part-paid"),
        # Nothing is sold, so the surplus is not flagged on its own: all of it is the order's.
        pytest.param(["expire", "start", 2_501_000], 2_501_000, 0, id="surplus-too-late"),
        pytest.param(
            [2_400_000, "expire", 100_000, "accept", "cancel"], 2_400_000, 100_000, id="accepted"
        ),
        pytest.param([2_501_000, "cancel order"], 2_500_000, 1_000, id="order-surplus"),
        pytest.param(
            [2_500_000, "cancel order", 2_500_000], 2_500_000, 2_500_000, id="paid-again-after"
        ),
        pytest.param(
            [2_400_000, "expire", 100_000, "accept", "cancel order"],
            2_400_000,
            100_000,
            id="order-accepted",
        ),
    ],
)
async def test_every_dong_goes_back_exactly_once(
    client, make_user, published, monkeypatch, steps, on_order, on_transfers
):
    """The admin's two queues, orders and transfers, together return what the customer sent, and
    both emails about the order name the amount in the order's queue."""
    no_transfers(monkeypatch)
    show, admin_h = published["show_id"], published["admin"]
    _, h = await make_user()
    order = await checkout(client, h, show, [(await seat_map(client, show))[0]["seat_id"]])

    async def admin(path, **body) -> None:
        r = await client.post(f"/admin/{path}", json=body, headers=admin_h)
        assert r.status_code == 200, r.text

    for step in steps:
        if step == "expire":
            await overdue(order["hold_id"], extensions=3)
            await payments.reconcile_payments()
        elif step == "start":
            await start_show(show)
        elif step == "accept":
            await admin(f"orders/{order['id']}/accept", note="bank fee")
        elif step == "cancel":
            await admin(f"shows/{show}/cancel", reason="The singer is ill")
        elif step == "cancel order":
            await admin(f"orders/{order['id']}/cancel", note="bought twice")
        else:
            await webhook(client, step, order["payment"]["reference"])

    [row] = (await client.get("/admin/orders", headers=admin_h)).json()["items"]
    transfers = (await client.get("/admin/payments", headers=admin_h)).json()["items"]
    assert (row["amount_received"], sum(t["refund_amount"] for t in transfers)) == (
        on_order,
        on_transfers,
    )
    assert on_order + on_transfers == sum(s for s in steps if isinstance(s, int))

    reasons = {"cancel": "SHOW_CANCELLED", "cancel order": "ORDER_CANCELLED"}
    reason = next((reasons[s] for s in steps if s in reasons), "NEEDS_REFUND")
    assert (reason, on_order) in await money_to_return()
    await admin(f"orders/{order['id']}/refund", note="sent")
    refunded = select(Outbox.payload["amount"]).where(Outbox.event_type == "OrderRefunded")
    assert await db(refunded) == on_order


async def test_customer_is_emailed_the_money_to_return_then_its_refund(
    client, make_user, published, monkeypatch
):
    no_transfers(monkeypatch)
    sent = capture_emails(monkeypatch)
    show, admin_h = published["show_id"], published["admin"]
    user, h = await make_user()
    order = await checkout(client, h, show, [(await seat_map(client, show))[0]["seat_id"]])
    reference = order["payment"]["reference"]
    await webhook(client, 1_000, reference)
    await overdue(order["hold_id"], extensions=3)
    await payments.reconcile_payments()
    note = "Returned 1,000 VND, FT26350123"
    r = await client.post(
        f"/admin/orders/{order['id']}/refund", json={"note": note}, headers=admin_h
    )
    assert r.status_code == 200, r.text

    assert await worker.send_emails() == 2
    for to, mail, *_ in sent:  # what comes back, then that it was sent
        assert (to, reference in mail.subject) == (user.email, True)
        assert "1.000đ" in mail.text and "1.000đ" in mail.html
    assert sent[1][1].subject.startswith("Đã hoàn tiền")
    r = await client.get("/admin/actions", params={"target_id": order["id"]}, headers=admin_h)
    [action] = r.json()["items"]
    assert (action["action"], action["details"]) == ("refund_order", {"note": note})


# ---------- small rules (roadmap 3.14) ----------


async def test_event_whose_shows_have_all_started_is_not_approved(client, make_user):
    org_h, event_id, show, venue = await _draft_with_one_show(client, make_user)
    _, admin_h = await make_user("admin")
    assert (await client.post(f"/events/{event_id}/submit", headers=org_h)).is_success
    await start_show(show["id"])  # while it waited for review

    r = await client.post(f"/admin/events/{event_id}/approve", headers=admin_h)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "INVALID_STATE")
    r = await client.post(
        f"/admin/events/{event_id}/reject", json={"reason": "Too late"}, headers=admin_h
    )
    assert r.json()["status"] == "REJECTED"  # the way out


async def test_event_whose_shows_are_all_cancelled_is_not_approved(client, make_user):
    org_h, event_id, show, _ = await _draft_with_one_show(client, make_user)
    _, admin_h = await make_user("admin")
    assert (await client.post(f"/events/{event_id}/submit", headers=org_h)).is_success
    url = f"/admin/shows/{show['id']}/cancel"
    assert (await client.post(url, json={"reason": "x"}, headers=admin_h)).is_success
    r = await client.post(f"/admin/events/{event_id}/approve", headers=admin_h)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "INVALID_STATE")


async def test_admin_fixes_the_text_of_a_published_event(client, make_user):
    org_h, event_id, _, _ = await _draft_with_one_show(client, make_user)
    _, admin_h = await make_user("admin")
    url, typo = f"/admin/events/{event_id}", {"title": "Year-End Concert 2026"}
    assert (await client.patch(url, json=typo, headers=admin_h)).status_code == 409  # a draft
    await publish(client, event_id, org_h, admin_h)

    assert (await client.patch(f"/events/{event_id}", json=typo, headers=org_h)).status_code == 409
    assert (await client.patch(url, json=typo, headers=org_h)).status_code == 403
    assert (await client.patch(url, json={}, headers=admin_h)).status_code == 422
    r = await client.patch(url, json=typo, headers=admin_h)
    assert (r.status_code, r.json()["status"]) == (200, "PUBLISHED")  # no second review
    assert (await client.get(f"/events/{event_id}")).json()["title"] == typo["title"]

    r = await client.get("/admin/actions", params={"target_id": event_id}, headers=admin_h)
    action = r.json()["items"][0]
    assert action["action"] == "edit_event"
    assert action["details"] == {"before": {"title": "Year-End Concert"}, "after": typo}
    r = await client.patch(f"/admin/events/{uuid.uuid4()}", json=typo, headers=admin_h)
    assert r.status_code == 404


async def test_only_an_admin_changes_prices_once_an_event_is_submitted(client, make_user):
    org_h, event_id, show, _ = await _draft_with_one_show(client, make_user)
    _, admin_h = await make_user("admin")
    vip, standard = show["categories"]
    url, admin_url = f"/ticket-categories/{vip['id']}", f"/admin/ticket-categories/{vip['id']}"

    async def price() -> int:
        detail = (await client.get(f"/events/{event_id}", headers=admin_h)).json()
        return detail["shows"][0]["categories"][0]["price"]

    assert (await client.patch(url, json={"price": 2_000_000}, headers=org_h)).is_success
    assert (await client.post(f"/events/{event_id}/submit", headers=org_h)).is_success
    # In review already: otherwise the admin approves a price nobody checked.
    r = await client.patch(url, json={"price": 1}, headers=org_h)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "INVALID_STATE")
    assert (await client.post(f"/admin/events/{event_id}/approve", headers=admin_h)).is_success
    assert (await client.patch(url, json={"price": 1}, headers=org_h)).status_code == 409
    assert await price() == 2_000_000
    # The name stays the organizer's to fix, even from a form that sends the price back as is.
    same = {"name": "VIP front", "price": 2_000_000}
    assert (await client.patch(url, json=same, headers=org_h)).json()["name"] == "VIP front"

    body = {"price": 2_200_000}
    assert (await client.patch(admin_url, json=body, headers=org_h)).status_code == 403
    r = await client.patch(admin_url, json=body, headers=admin_h)
    assert (r.status_code, r.json()["price"]) == (200, 2_200_000)
    assert await price() == 2_200_000
    r = await client.get("/admin/actions", params={"target_id": vip["id"]}, headers=admin_h)
    [action] = r.json()["items"]
    assert action["action"] == "edit_category"
    assert action["details"] == {"before": {"price": 2_000_000}, "after": body}

    r = await client.patch(admin_url, json={"name": standard["name"]}, headers=admin_h)
    assert r.status_code == 422  # two categories of one show with one name
    url = f"/admin/ticket-categories/{uuid.uuid4()}"
    assert (await client.patch(url, json=body, headers=admin_h)).status_code == 404


async def _flagged_short(client, make_user, monkeypatch, show, seats) -> tuple[dict, dict]:
    """An order 1,000 VND short when it expired: NEEDS_REVIEW, its seats back on sale."""
    no_transfers(monkeypatch)
    _, h = await make_user()
    order = await checkout(client, h, show, seats)
    await webhook(client, order["total"] - 1_000, order["payment"]["reference"])
    await overdue(order["hold_id"], extensions=3)
    await payments.reconcile_payments()
    assert await order_status(order) == "NEEDS_REVIEW"
    return order, h


async def order_status(order: dict) -> str:
    return await db(select(Order.status).where(Order.id == uuid.UUID(order["id"])))


async def test_admin_accepts_an_order_paid_a_little_short(
    client, make_user, published, monkeypatch
):
    show, admin_h = published["show_id"], published["admin"]
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    order, h = await _flagged_short(client, make_user, monkeypatch, show, seats[:2])
    # The rest, sent too late to count by itself: flagged, and still flagged afterwards.
    await webhook(client, 1_000, order["payment"]["reference"])
    url, note = f"/admin/orders/{order['id']}/accept", {"note": "1,000 VND bank fee"}

    r = await client.post(url, json=note, headers=admin_h)
    assert r.status_code == 200, r.text
    accepted = r.json()
    assert (accepted["status"], accepted["resolution_note"]) == ("PAID", note["note"])
    assert accepted["amount_received"] == order["total"] - 1_000
    await worker.issue_tickets()
    assert len((await client.get("/me/tickets", headers=h)).json()["items"]) == 2
    assert [s["status"] for s in await seat_map(client, show)][:3] == ["SOLD", "SOLD", "AVAILABLE"]
    # No email about a surplus that does not exist.
    assert [reason for reason, _ in await money_to_return()] == [
        "DUPLICATE_PAYMENT",
        "EXPIRED_SHORT",
    ]
    r = await client.get("/admin/actions", params={"target_id": order["id"]}, headers=admin_h)
    [action] = r.json()["items"]
    assert (action["action"], action["details"]) == ("accept_order", note | {"short": 1_000})
    assert (await client.post(url, json=note, headers=admin_h)).status_code == 409  # once


async def test_short_order_is_not_accepted_without_its_seats(
    client, make_user, published, monkeypatch
):
    show, admin_h = published["show_id"], published["admin"]
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    order, _ = await _flagged_short(client, make_user, monkeypatch, show, seats[:2])
    await pay(client, await checkout(client, (await make_user())[1], show, seats[1:2]))
    url, note = f"/admin/orders/{order['id']}/accept", {"note": "1,000 VND bank fee"}

    r = await client.post(url, json=note, headers=admin_h)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "INVALID_STATE")
    assert await order_status(order) == "NEEDS_REVIEW"  # still there to refund
    # The seat that was free did not go along.
    assert [s["status"] for s in await seat_map(client, show)][:2] == ["AVAILABLE", "SOLD"]

    started, _ = await _flagged_short(client, make_user, monkeypatch, show, seats[2:3])
    await start_show(show)
    r = await client.post(f"/admin/orders/{started['id']}/accept", json=note, headers=admin_h)
    assert r.status_code == 409
    r = await client.post(f"/admin/orders/{uuid.uuid4()}/accept", json=note, headers=admin_h)
    assert r.status_code == 404


async def test_one_order_is_never_both_accepted_and_refunded(
    client, make_user, published, monkeypatch
):
    show, admin_h = published["show_id"], published["admin"]
    for seat in (await seat_map(client, show))[:5]:
        order, _ = await _flagged_short(client, make_user, monkeypatch, show, [seat["seat_id"]])
        url, note = f"/admin/orders/{order['id']}", {"note": "which one?"}
        both = await asyncio.gather(
            client.post(f"{url}/accept", json=note, headers=admin_h),
            client.post(f"{url}/refund", json=note, headers=admin_h),
        )
        assert sorted(r.status_code for r in both) == [200, 409]


async def test_resolving_an_order_closes_it_and_is_recorded(
    client, make_user, published, monkeypatch
):
    show, admin_h = published["show_id"], published["admin"]
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    order, _ = await _flagged_short(client, make_user, monkeypatch, show, seats[:1])
    url, body = f"/admin/orders/{order['id']}/resolve", {"note": "Khách đồng ý bỏ"}

    r = await client.post(url, json=body, headers=admin_h)
    assert (r.status_code, r.json()["status"]) == (200, "RESOLVED"), r.text
    assert await order_status(order) == "RESOLVED"
    assert (await client.post(url, json=body, headers=admin_h)).status_code == 409
    r = await client.post(f"/admin/orders/{uuid.uuid4()}/resolve", json=body, headers=admin_h)
    assert r.status_code == 404
    r = await client.get("/admin/actions", params={"target_id": order["id"]}, headers=admin_h)
    assert [a["action"] for a in r.json()["items"]] == ["resolve_order"]


async def _checks() -> dict[str, int]:
    """What the worker counts every minute, and ops/load/check.sql: all of them stay 0."""
    async with SessionLocal() as session:
        return {name: n for name, n in await session.execute(worker.CHECKS) if n}


async def test_an_admin_cancels_one_paid_order(client, make_user, published, monkeypatch):
    sent = capture_emails(monkeypatch)
    show, admin_h, org_h = published["show_id"], published["admin"], published["organizer"]
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    (user, h), (_, other_h) = await make_user(), await make_user()
    order = await checkout(client, h, show, seats[:2])
    await pay(client, order)
    other = await checkout(client, other_h, show, seats[2:3])
    url, note = f"/admin/orders/{order['id']}/cancel", {"note": "Mua nhầm ngày"}
    assert (await client.post(url, json=note, headers=h)).status_code == 403
    # An order nobody has paid is its buyer's to cancel, and expires by itself.
    r = await client.post(f"/admin/orders/{other['id']}/cancel", json=note, headers=admin_h)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "INVALID_STATE")
    r = await client.post(f"/admin/orders/{uuid.uuid4()}/cancel", json=note, headers=admin_h)
    assert r.status_code == 404
    await pay(client, other)
    await ticketing.process_outbox()
    codes = [t["code"] for t in (await client.get("/me/tickets", headers=h)).json()["items"]]
    assert len(codes) == 2
    sent.clear()

    r = await client.post(url, json=note, headers=admin_h)
    assert r.status_code == 200, r.text
    out = r.json()
    assert (out["status"], out["resolution_note"]) == ("NEEDS_REFUND", note["note"])
    assert out["amount_received"] == order["total"]
    assert (await client.post(url, json=note, headers=admin_h)).status_code == 409  # once

    # Its tickets are gone, and its seats are on sale. The order next to it is untouched.
    assert (await client.get("/me/tickets", headers=h)).json()["items"] == []
    await start_show(show)
    for code in codes:
        body = {"code": code, "show_id": show}
        assert (await client.post("/check-ins", json=body, headers=org_h)).status_code == 404
    assert [s["status"] for s in await seat_map(client, show)][:3] == ["AVAILABLE"] * 2 + ["SOLD"]
    assert len((await client.get("/me/tickets", headers=other_h)).json()["items"]) == 1

    await ticketing.process_outbox()
    [(to, mail, *_)] = sent
    assert to == user.email
    assert "5.000.000đ" in mail.text and "đơn đã được huỷ" in mail.text
    r = await client.post(f"/admin/orders/{order['id']}/refund", json=note, headers=admin_h)
    assert (r.status_code, r.json()["status"]) == (200, "REFUNDED"), r.text
    r = await client.get("/admin/actions", params={"target_id": order["id"]}, headers=admin_h)
    assert [(a["action"], a["details"]) for a in r.json()["items"]] == [
        ("refund_order", note),
        ("cancel_order", note | {"amount": order["total"]}),
    ]
    assert await _checks() == {}


async def test_the_seats_of_a_cancelled_order_sell_again(client, make_user, published, monkeypatch):
    capture_emails(monkeypatch)
    show, admin_h = published["show_id"], published["admin"]
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    _, h = await make_user()
    order = await checkout(client, h, show, seats[:8])  # as many as one customer may have
    await pay(client, order)
    await ticketing.process_outbox()
    url = f"/admin/orders/{order['id']}/cancel"
    assert (await client.post(url, json={"note": "x"}, headers=admin_h)).status_code == 200

    # Free to this customer too: the cancelled order no longer counts towards their 8 tickets.
    again = await checkout(client, h, show, seats[:8])
    await pay(client, again)
    await ticketing.process_outbox()
    tickets = (await client.get("/me/tickets", headers=h)).json()["items"]
    assert [t["order_id"] for t in tickets] == [again["id"]] * 8
    assert await _checks() == {}


async def test_an_order_used_at_the_gate_is_not_cancelled(
    client, make_user, published, monkeypatch
):
    capture_emails(monkeypatch)
    show, admin_h, org_h = published["show_id"], published["admin"], published["organizer"]
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    _, h = await make_user()
    order = await checkout(client, h, show, seats[:2])
    await pay(client, order)
    await ticketing.process_outbox()
    code = (await client.get("/me/tickets", headers=h)).json()["items"][0]["code"]
    await start_show(show)
    r = await client.post("/check-ins", json={"code": code, "show_id": show}, headers=org_h)
    assert r.json()["valid"]

    url, note = f"/admin/orders/{order['id']}/cancel", {"note": "Không tới xem"}
    r = await client.post(url, json=note, headers=admin_h)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "INVALID_STATE")
    assert await order_status(order) == "PAID"
    assert len((await client.get("/me/tickets", headers=h)).json()["items"]) == 2  # neither is gone
    # Scanned by mistake: once the organizer has undone it, the order can be cancelled.
    r = await client.post("/check-ins/undo", json={"code": code}, headers=org_h)
    assert r.status_code == 204
    assert (await client.post(url, json=note, headers=admin_h)).status_code == 200


@pytest.mark.parametrize("first", ["worker", "cancel"])
async def test_a_cancelled_order_never_keeps_tickets_issued_at_that_moment(
    client, make_user, published, first
):
    show, admin_h = published["show_id"], published["admin"]
    _, h = await make_user()
    order = await checkout(client, h, show, [(await seat_map(client, show))[0]["seat_id"]])
    await pay(client, order)  # the worker has not issued its ticket yet
    url = f"/admin/orders/{order['id']}/cancel"
    steps = {
        "worker": worker.issue_tickets,
        "cancel": lambda: client.post(url, json={"note": "x"}, headers=admin_h),
    }
    tasks = {}
    # Each writes to the outbox last. The first stops there, before its commit; then the second
    # goes as far as it can.
    async with stalled("LOCK TABLE outbox IN SHARE MODE"):
        for n, name in enumerate(sorted(steps, key=lambda name: name != first), 1):
            tasks[name] = asyncio.ensure_future(steps[name]())
            await blocked_or_done(tasks[name], n)
    assert (await tasks["cancel"]).status_code == 200
    assert await tasks["worker"] == 1
    # Done, with or without tickets to issue: not an event that fails until it is given up on.
    paid = select(Outbox.processed_at).where(Outbox.event_type == "OrderPaid")
    assert await db(paid) is not None
    assert await db(select(func.count()).select_from(Ticket)) == 0
    assert await _checks() == {}


async def test_no_invitation_slips_out_while_the_show_is_being_cancelled(client, published):
    show, org_h = published["show_id"], published["organizer"]
    seat = (await seat_map(client, show))[0]["seat_id"]
    await client.post(f"/shows/{show}/seats/block", json={"seat_ids": [seat]}, headers=org_h)
    guest = {"seat_id": seat, "email": "guest@example.com", "full_name": "Khách"}
    async with engine.connect() as admin:
        await admin.execute(text(f"UPDATE shows SET cancelled_at = now() WHERE id = '{show}'"))
        invite = asyncio.ensure_future(
            client.post(f"/shows/{show}/invitations", json=guest, headers=org_h)
        )
        await blocked_or_done(invite, 1)
        await admin.commit()
    r = await invite
    assert (r.status_code, r.json()["error"]["code"]) == (409, "SHOW_CANCELLED")


async def test_no_order_stays_open_when_its_show_is_cancelled_during_checkout(
    client, make_user, published
):
    show, admin_h = published["show_id"], published["admin"]
    _, h = await make_user()
    seat = (await seat_map(client, show))[0]["seat_id"]
    held = (await hold(client, h, show, [seat])).json()
    # The checkout stops just before it writes its order, and the cancel goes as far as it can.
    async with stalled("SELECT 1 FROM hold_seats FOR UPDATE"):
        key = {"Idempotency-Key": "k"}
        buying = asyncio.ensure_future(
            client.post("/orders", json={"hold_id": held["id"]}, headers=h | key)
        )
        await blocked_or_done(buying, 1)
        url = f"/admin/shows/{show}/cancel"
        cancelling = asyncio.ensure_future(
            client.post(url, json={"reason": "The singer is ill"}, headers=admin_h)
        )
        await blocked_or_done(cancelling, 2)
    bought, cancelled = await asyncio.gather(buying, cancelling)
    assert (bought.status_code, cancelled.status_code) == (201, 200)
    assert cancelled.json()["orders_expired"] == 1
    order = (await client.get(f"/orders/{bought.json()['id']}", headers=h)).json()
    assert (order["status"], order["payment"]) == ("EXPIRED", None)
