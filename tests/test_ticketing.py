"""My orders and my tickets: cursor pagination (US-25)."""

from sqlalchemy import func, select, update

from app.db import SessionLocal
from app.models import Order, Ticket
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
