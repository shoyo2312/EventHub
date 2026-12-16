"""Admin gaps: refund amounts, resolution notes, venues, demoting admins, submit racing show
edits, searching orders and users, the audit log, and telling customers about money to return."""

import asyncio
import uuid
from contextlib import asynccontextmanager

from sqlalchemy import func, select, text

from app import worker
from app.catalog import router as catalog
from app.db import SessionLocal, engine
from app.models import Event, Outbox, Seat, Show, User
from app.payments import router as payments
from tests.test_booking import seat_map
from tests.test_catalog import CATEGORIES, VENUE, in_days, make_event, make_venue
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

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 100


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


async def test_poster_uploaded_while_the_event_is_submitted_is_refused(
    client, make_user, monkeypatch
):
    org_h, event_id, _, _ = await _draft_with_one_show(client, make_user)
    reached, go = asyncio.Event(), asyncio.Event()
    real = catalog.run_in_threadpool

    async def paused(fn, *args):  # a slow upload: submit lands in the middle of it
        reached.set()
        await go.wait()
        return await real(fn, *args)

    monkeypatch.setattr(catalog, "run_in_threadpool", paused)
    files = {"file": ("p.png", PNG, "image/png")}
    upload = asyncio.create_task(
        client.post(f"/events/{event_id}/poster", files=files, headers=org_h)
    )
    await asyncio.wait_for(reached.wait(), 5)
    assert (await client.post(f"/events/{event_id}/submit", headers=org_h)).status_code == 200
    go.set()

    assert (await upload).status_code == 409
    poster = select(Event.poster_url).where(Event.id == uuid.UUID(event_id))
    assert await db(poster) is None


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
    assert len(writes) == 9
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
    for to, subject, body in sent:  # what comes back, then that it was sent
        assert (to, reference in subject, "1,000 VND" in body) == (user.email, True, True)
    assert "refunded" in sent[1][1].lower()
    r = await client.get("/admin/actions", params={"target_id": order["id"]}, headers=admin_h)
    [action] = r.json()["items"]
    assert (action["action"], action["details"]) == ("refund_order", {"note": note})
