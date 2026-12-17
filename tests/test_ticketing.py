"""My orders and my tickets (US-25), and who may work the gate (US-26, roadmap 3.11)."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update

from app.db import SessionLocal
from app.models import Order, Show, Ticket, User
from app.ticketing import router as ticketing
from tests.test_booking import seat_map
from tests.test_payments import capture_emails, checkout, db, pay


async def all_pages(client, path, headers, limit=2) -> list[str]:
    """Follows next_cursor to the end and returns every id seen, in order."""
    ids, cursor = [], None
    for _ in range(10):
        params = {"limit": limit} | ({"cursor": cursor} if cursor else {})
        r = await client.get(path, params=params, headers=headers)
        assert r.status_code == 200, r.text
        page = r.json()
        assert len(page["items"]) <= limit
        ids += [item["id"] for item in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            return ids
    raise AssertionError("next_cursor never ran out")


async def test_my_tickets_pages_through_tickets_with_the_same_created_at(
    client, make_user, show, monkeypatch
):
    capture_emails(monkeypatch)
    _, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    await pay(client, await checkout(client, h, show, seats[:3]))
    await ticketing.process_outbox()

    # One INSERT issued all 3 tickets, so they share created_at: only the id tells them apart.
    assert await db(select(func.count(func.distinct(Ticket.created_at)))) == 1
    ids = await all_pages(client, "/me/tickets", h)
    assert len(ids) == 3 and len(set(ids)) == 3


async def test_my_orders_pages_through_orders_with_the_same_created_at(client, make_user, show):
    _, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    for seat in seats[:3]:
        await pay(client, await checkout(client, h, show, [seat]))
    async with SessionLocal() as session:
        await session.execute(update(Order).values(created_at=func.now()))
        await session.commit()

    ids = await all_pages(client, "/me/orders", h)
    assert len(ids) == 3 and len(set(ids)) == 3


async def test_customer_made_organizer_still_sees_their_orders_and_tickets(
    client, make_user, show, monkeypatch
):
    """#24: the orders and tickets are theirs whatever their role is now."""
    capture_emails(monkeypatch)
    user, h = await make_user()
    _, admin_h = await make_user("admin")
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    order = await checkout(client, h, show, seats[:1])
    await pay(client, order)
    await ticketing.process_outbox()

    r = await client.patch(f"/admin/users/{user.id}", json={"role": "organizer"}, headers=admin_h)
    assert r.status_code == 200, r.text
    assert len((await client.get("/me/tickets", headers=h)).json()["items"]) == 1
    assert len((await client.get("/me/orders", headers=h)).json()["items"]) == 1
    assert (await client.get(f"/orders/{order['id']}", headers=h)).status_code == 200


async def test_buyer_can_have_the_tickets_emailed_again(client, make_user, show, monkeypatch):
    sent = capture_emails(monkeypatch)
    _, h = await make_user()
    _, stranger_h = await make_user()
    order = await checkout(client, h, show, [(await seat_map(client, show))[0]["seat_id"]])
    url = f"/orders/{order['id']}/resend-tickets"
    assert (await client.post(url, headers=h)).status_code == 409  # not paid yet
    await pay(client, order)
    await ticketing.process_outbox()

    assert (await client.post(url, headers=stranger_h)).status_code == 404
    assert [(await client.post(url, headers=h)).status_code for _ in range(4)] == [202] * 3 + [429]
    await ticketing.process_outbox()
    assert len(sent) == 4


# ---------- gate staff (roadmap 3.11) ----------


async def _event_of(client, show) -> str:
    items = (await client.get("/shows")).json()["items"]
    [event_id] = [i["event"]["id"] for i in items if i["show_id"] == show]
    return event_id


async def test_gate_staff_scan_only_their_event_and_only_while_listed(
    client, make_user, published, monkeypatch
):
    capture_emails(monkeypatch)
    show, org_h = published["show_id"], published["organizer"]
    event_id = await _event_of(client, show)
    _, buyer_h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    await pay(client, await checkout(client, buyer_h, show, seats[:2]))
    await ticketing.process_outbox()
    codes = [t["code"] for t in (await client.get("/me/tickets", headers=buyer_h)).json()["items"]]

    staff, staff_h = await make_user(email="Gate.One@example.com")  # an ordinary account
    scan = {"code": codes[0], "show_id": show}
    assert (await client.post("/check-ins", json=scan, headers=staff_h)).status_code == 403
    url = f"/events/{event_id}/staff"
    for _ in range(2):  # adding someone twice changes nothing
        r = await client.post(url, json={"email": "gate.one@EXAMPLE.com"}, headers=org_h)
        assert (r.status_code, r.json()) == (201, {"user_id": str(staff.id), "email": staff.email})
    assert (await client.get(url, headers=org_h)).json() == [r.json()]

    r = await client.post("/check-ins", json=scan, headers=staff_h)
    assert (r.status_code, r.json()["valid"]) == (200, True)
    # The gate is all they get: no revenue, no staff list, no editing.
    assert (await client.get(f"/shows/{show}/revenue", headers=staff_h)).status_code == 403
    assert (await client.get(url, headers=staff_h)).status_code == 403
    r = await client.patch(f"/shows/{show}", json={"queue_enabled": True}, headers=staff_h)
    assert r.status_code == 403

    # Another organizer's event: its tickets are not theirs to scan, nor its staff to change.
    _, other_org_h = await make_user("organizer")
    body = {"email": staff.email}
    assert (await client.post(url, json=body, headers=other_org_h)).status_code == 403
    r = await client.post("/check-ins", json=scan, headers=other_org_h)
    assert r.status_code == 403

    assert (await client.delete(f"{url}/{staff.id}", headers=org_h)).status_code == 204
    assert (await client.delete(f"{url}/{staff.id}", headers=org_h)).status_code == 404
    r = await client.post("/check-ins", json=scan | {"code": codes[1]}, headers=staff_h)
    assert r.status_code == 403  # at once, with the token they already had


async def test_gate_staff_need_a_verified_account(client, make_user, published):
    url = f"/events/{await _event_of(client, published['show_id'])}/staff"
    user, _ = await make_user(email="typo@example.com")
    async with SessionLocal() as session:
        await session.execute(update(User).where(User.id == user.id).values(email_verified_at=None))
        await session.commit()
    answers = [
        await client.post(url, json={"email": email}, headers=published["organizer"])
        for email in ("typo@example.com", "nobody@example.com")
    ]
    assert [r.status_code for r in answers] == [422, 422]
    assert answers[0].json() == answers[1].json()  # which of the two is not the organizer's to know


async def test_demoted_organizer_cannot_work_the_gate(client, make_user, published):
    show, org_h, admin_h = published["show_id"], published["organizer"], published["admin"]
    me = (await client.get("/me", headers=org_h)).json()
    assert len((await client.get("/me/gate-shows", headers=org_h)).json()) == 0  # in 30 days
    url = f"/shows/{show}/check-ins/summary"
    assert (await client.get(url, headers=org_h)).status_code == 200
    await client.patch(f"/admin/users/{me['id']}", json={"role": "customer"}, headers=admin_h)
    assert (await client.get(url, headers=org_h)).status_code == 404


async def test_gate_shows_and_how_many_are_in(client, make_user, published, monkeypatch):
    capture_emails(monkeypatch)
    show, org_h = published["show_id"], published["organizer"]
    event_id = await _event_of(client, show)
    _, buyer_h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]  # 0-4 VIP, 5-8 Standard
    await pay(client, await checkout(client, buyer_h, show, [seats[0], seats[1], seats[5]]))
    await ticketing.process_outbox()
    staff, staff_h = await make_user()
    _, stranger_h = await make_user()
    body = {"email": staff.email}
    assert (await client.post(f"/events/{event_id}/staff", json=body, headers=org_h)).is_success

    async def gate_shows(headers) -> list[str]:
        return [s["show_id"] for s in (await client.get("/me/gate-shows", headers=headers)).json()]

    for hours, listed in [(30 * 24, []), (6, [show]), (-3, [show]), (-13, [])]:
        async with SessionLocal() as session:
            at = datetime.now(UTC) + timedelta(hours=hours)
            await session.execute(update(Show).where(Show.id == show).values(starts_at=at))
            await session.commit()
        assert await gate_shows(staff_h) == await gate_shows(org_h) == listed, hours
        assert await gate_shows(stranger_h) == []

    tickets = (await client.get("/me/tickets", headers=buyer_h)).json()["items"]
    [vip, *_] = [t["code"] for t in tickets if t["category"] == "VIP"]
    scan = {"code": vip, "show_id": show}
    assert (await client.post("/check-ins", json=scan, headers=staff_h)).json()["valid"]
    url = f"/shows/{show}/check-ins/summary"
    summary = (await client.get(url, headers=staff_h)).json()
    assert (summary["checked_in"], summary["tickets"]) == (1, 3)
    assert [(c["name"], c["checked_in"], c["tickets"]) for c in summary["categories"]] == [
        ("VIP", 1, 2),
        ("Standard", 0, 1),
    ]
    assert (await client.get(url, headers=stranger_h)).status_code == 404
