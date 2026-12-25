"""My orders and my tickets (US-25), and who may work the gate (US-26, roadmap 3.11)."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, update

from app.db import SessionLocal
from app.models import Event, Order, Outbox, Show, ShowSeat, Ticket, User
from app.ticketing import router as ticketing
from tests.test_admin import blocked_or_done
from tests.test_booking import hold, seat_map
from tests.test_payments import capture_emails, checkout, db, pay, start_show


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


async def test_my_orders_say_what_they_are_for(client, make_user, show):
    _, h = await make_user()
    await checkout(client, h, show, [(await seat_map(client, show))[0]["seat_id"]])  # unpaid
    [order] = (await client.get("/me/orders", headers=h)).json()["items"]
    event = (await client.get(f"/events/{order['event_id']}")).json()
    assert (order["show_id"], order["event_title"]) == (show, event["title"])
    assert order["starts_at"] == event["shows"][0]["starts_at"]
    assert order["venue_name"] == event["shows"][0]["venue"]["name"]
    assert order["cancelled_at"] is None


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


async def _starts_in(show, hours: float) -> None:
    async with SessionLocal() as session:
        at = datetime.now(UTC) + timedelta(hours=hours)
        await session.execute(update(Show).where(Show.id == show).values(starts_at=at))
        await session.commit()


async def test_the_gate_scans_from_6_hours_before_the_show_to_12_hours_after(
    client, make_user, published, monkeypatch
):
    """Trying the scanner out on a real ticket the day before used it up, and its customer was
    turned away at the gate."""
    capture_emails(monkeypatch)
    show, org_h = published["show_id"], published["organizer"]
    _, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    await pay(client, await checkout(client, h, show, seats[:2]))
    await ticketing.process_outbox()
    early, late = (await client.get("/me/tickets", headers=h)).json()["items"]

    async def scan(ticket) -> dict:
        body = {"code": ticket["code"], "show_id": show}
        r = await client.post("/check-ins", json=body, headers=org_h)
        assert r.status_code == 200, r.text
        return r.json()

    await _starts_in(show, 6.1)
    assert await scan(early) == {"valid": False, "reason": "TOO_EARLY"}
    await _starts_in(show, -12.1)
    assert await scan(late) == {"valid": False, "reason": "TOO_LATE"}
    # Neither was used up.
    await _starts_in(show, 5.9)
    assert (await scan(early))["valid"] is True
    await _starts_in(show, -11.9)
    assert (await scan(late))["valid"] is True


async def test_tickets_scanned_before_their_show_moved_to_another_day_open_the_gate_then(
    client, make_user, published, monkeypatch
):
    """It rains, the gates are open, and the show moves to tomorrow. The email says that the tickets
    still work."""
    capture_emails(monkeypatch)
    show, org_h, admin_h = published["show_id"], published["organizer"], published["admin"]
    _, h = await make_user()
    await pay(
        client, await checkout(client, h, show, [(await seat_map(client, show))[0]["seat_id"]])
    )
    await ticketing.process_outbox()
    [ticket] = (await client.get("/me/tickets", headers=h)).json()["items"]

    async def scan() -> dict:
        body = {"code": ticket["code"], "show_id": show}
        return (await client.post("/check-ins", json=body, headers=org_h)).json()

    async def move(hours: int) -> dict:
        body = {"starts_at": (datetime.now(UTC) + timedelta(hours=hours)).isoformat()}
        r = await client.patch(f"/admin/shows/{show}", json=body, headers=admin_h)
        assert r.status_code == 200, r.text
        done = await client.get("/admin/actions", params={"target_id": show}, headers=admin_h)
        return done.json()["items"][0]["details"]

    await _starts_in(show, 1)
    assert (await scan())["valid"]
    # A few hours late: whoever was scanned is inside, and must not let a second person in.
    assert (await move(5))["scans_cleared"] == 0
    assert (await scan())["reason"] == "ALREADY_CHECKED_IN"
    assert (await move(25))["scans_cleared"] == 1
    await _starts_in(show, 1)
    assert (await scan())["valid"]


async def test_a_scan_while_the_show_moves_to_another_day_does_not_use_the_ticket_up(
    client, make_user, published, monkeypatch
):
    capture_emails(monkeypatch)
    show, org_h = published["show_id"], published["organizer"]
    _, h = await make_user()
    seat = (await seat_map(client, show))[0]["seat_id"]
    await pay(client, await checkout(client, h, show, [seat]))
    await ticketing.process_outbox()
    [ticket] = (await client.get("/me/tickets", headers=h)).json()["items"]
    await _starts_in(show, 1)
    async with SessionLocal() as admin:  # reschedule_show, just before its commit
        moved = update(Show).values(starts_at=datetime.now(UTC) + timedelta(days=1))
        await admin.execute(moved.where(Show.id == uuid.UUID(show)))
        body = {"code": ticket["code"], "show_id": show}
        scan = asyncio.ensure_future(client.post("/check-ins", json=body, headers=org_h))
        await blocked_or_done(scan, 1)
        await admin.commit()
    assert (await scan).json() == {"valid": False, "reason": "TOO_EARLY"}
    assert await db(select(func.count(Ticket.checked_in_at))) == 0


async def test_a_scan_records_who_made_it_and_the_organizer_can_undo_it(
    client, make_user, published, monkeypatch
):
    capture_emails(monkeypatch)
    show, org_h, admin_h = published["show_id"], published["organizer"], published["admin"]
    _, buyer_h = await make_user()
    order = await checkout(client, buyer_h, show, [(await seat_map(client, show))[0]["seat_id"]])
    await pay(client, order)
    await ticketing.process_outbox()
    [ticket] = (await client.get("/me/tickets", headers=buyer_h)).json()["items"]
    staff, staff_h = await make_user(email="gate.one@example.com")
    url = f"/events/{await _event_of(client, show)}/staff"
    assert (await client.post(url, json={"email": staff.email}, headers=org_h)).is_success
    await start_show(show)
    code = {"code": ticket["code"]}

    async def undo(headers, body=code) -> int:
        return (await client.post("/check-ins/undo", json=body, headers=headers)).status_code

    async def scan(headers) -> str:
        r = await client.post("/check-ins", json=code | {"show_id": show}, headers=headers)
        assert r.json()["valid"], r.text
        return r.json()["checked_in_at"]

    async def seen_by_admin() -> tuple:
        r = await client.get(f"/admin/orders/{order['id']}", headers=admin_h)
        [t] = r.json()["tickets"]
        return t["checked_in_at"], t["checked_in_by"]

    assert await undo(org_h) == 409  # not scanned yet
    first = await scan(staff_h)
    assert await seen_by_admin() == (first, "gate.one@example.com")
    mine = (await client.get("/me/tickets", headers=buyer_h)).json()["items"][0]
    assert "checked_in_by" not in mine  # not the customer's to know

    _, other_org_h = await make_user("organizer")
    for headers in (staff_h, buyer_h, other_org_h, admin_h):
        assert await undo(headers) == 403
    assert await undo(org_h, {"code": "no-such-code"}) == 404
    assert await undo(org_h) == 204
    assert await seen_by_admin() == (None, None)
    organizer = (await client.get("/me", headers=org_h)).json()
    again = await scan(org_h)  # it opens the gate again
    assert await seen_by_admin() == (again, organizer["email"])

    # Asked twice at once: the second waits for the first, and finds nothing left to undo. Else it
    # would also wipe out a scan made in between.
    async with SessionLocal() as session:
        await session.execute(update(Ticket).values(checked_in_at=None, checked_in_by=None))
        second = asyncio.create_task(undo(org_h))
        await asyncio.sleep(0.2)
        await session.commit()
    assert await second == 409

    r = await client.get("/admin/actions", params={"target_id": ticket["id"]}, headers=admin_h)
    [action] = r.json()["items"]
    assert (action["action"], action["admin_id"]) == ("undo_check_in", organizer["id"])
    assert action["details"]["checked_in_by"] == str(staff.id)
    assert datetime.fromisoformat(action["details"]["checked_in_at"]) == datetime.fromisoformat(
        first
    )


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
    await start_show(show)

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
    undo = await client.post("/check-ins/undo", json={"code": "any"}, headers=org_h)
    assert undo.status_code == 403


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

    for hours, listed in [(30 * 24, []), (-13, []), (6, [show]), (-3, [show])]:
        await _starts_in(show, hours)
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


# ---------- blocked seats and invitations (roadmap 3.15) ----------


async def test_blocked_seats_are_not_sold_and_held_seats_cannot_be_blocked(
    client, make_user, published
):
    show, org_h = published["show_id"], published["organizer"]
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    _, buyer_h = await make_user()
    block, unblock = f"/shows/{show}/seats/block", f"/shows/{show}/seats/unblock"

    r = await client.post(block, json={"seat_ids": seats[:2]}, headers=org_h)
    assert r.status_code == 204, r.text
    assert (await hold(client, buyer_h, show, [seats[0]])).status_code == 409

    # All or nothing: a seat someone holds stops the whole request, and says which one.
    assert (await hold(client, buyer_h, show, [seats[2]])).status_code == 201
    r = await client.post(block, json={"seat_ids": seats[2:4]}, headers=org_h)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "SEAT_UNAVAILABLE")
    assert r.json()["error"]["details"] == {"seat_ids": [seats[2]]}
    _, second_h = await make_user()  # one hold per customer and show
    assert (await hold(client, second_h, show, [seats[3]])).status_code == 201

    first = {"seat_ids": [seats[0]]}
    assert (await client.post(unblock, json=first, headers=org_h)).status_code == 204
    assert (await client.post(unblock, json=first, headers=org_h)).status_code == 409
    _, third_h = await make_user()
    assert (await hold(client, third_h, show, [seats[0]])).status_code == 201

    _, other_org_h = await make_user("organizer")
    for headers in (other_org_h, buyer_h):
        r = await client.post(block, json={"seat_ids": [seats[5]]}, headers=headers)
        assert r.status_code == 403
    r = await client.post(block, json={"seat_ids": [str(uuid.uuid4())]}, headers=org_h)
    assert r.status_code == 422


async def test_invitation_is_issued_from_a_blocked_seat_and_scans_at_the_gate(
    client, make_user, published, monkeypatch
):
    sent = capture_emails(monkeypatch)
    show, org_h = published["show_id"], published["organizer"]
    seats = [s["seat_id"] for s in await seat_map(client, show)]  # 0-4 VIP, 5-8 Standard
    _, buyer_h = await make_user()
    await pay(client, await checkout(client, buyer_h, show, [seats[5]]))
    await ticketing.process_outbox()
    before = (await client.get(f"/shows/{show}/revenue", headers=org_h)).json()

    url = f"/shows/{show}/invitations"
    guest = {"seat_id": seats[0], "email": "guest@example.com", "full_name": "Khách Mời"}
    r = await client.post(url, json=guest, headers=org_h)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "SEAT_NOT_BLOCKED")  # still on sale
    await client.post(f"/shows/{show}/seats/block", json={"seat_ids": [seats[0]]}, headers=org_h)
    r = await client.post(url, json=guest, headers=org_h)
    assert r.status_code == 201, r.text
    invitation = r.json()
    assert (invitation["price"], invitation["category"]) == (0, "VIP")
    assert (await client.post(url, json=guest, headers=org_h)).status_code == 409  # one per seat
    r = await client.post(
        f"/shows/{show}/seats/unblock", json={"seat_ids": [seats[0]]}, headers=org_h
    )
    assert r.status_code == 409  # an invited seat never goes back on sale

    await ticketing.process_outbox()
    assert sent[-1][0] == "guest@example.com"
    assert invitation["code"] in sent[-1][1].text and "vé mời" in sent[-1][1].text

    await start_show(show)
    scan = {"code": invitation["code"], "show_id": show}
    assert (await client.post("/check-ins", json=scan, headers=org_h)).json()["valid"]

    after = (await client.get(f"/shows/{show}/revenue", headers=org_h)).json()
    assert (after["total_revenue"], after["total_tickets_sold"]) == (
        before["total_revenue"],
        before["total_tickets_sold"],
    )
    assert (before["total_invitations"], after["total_invitations"]) == (0, 1)
    assert [(c["name"], c["invitations"]) for c in after["categories"]] == [
        ("VIP", 1),
        ("Standard", 0),
    ]


async def _guest_seat(client, published) -> tuple[str, dict]:
    """A blocked seat of the show, and the invitation to send for it."""
    show, org_h = published["show_id"], published["organizer"]
    seat = (await seat_map(client, show))[0]["seat_id"]
    r = await client.post(f"/shows/{show}/seats/block", json={"seat_ids": [seat]}, headers=org_h)
    assert r.status_code == 204
    return show, {"seat_id": seat, "email": "guest@example.com", "full_name": "Khách Mời"}


@pytest.mark.parametrize(
    "state,code",
    [
        (update(Event).values(status="PENDING_REVIEW"), "INVALID_STATE"),  # may be rejected
        (update(Show).values(cancelled_at=func.now()), "SHOW_CANCELLED"),
        (update(Show).values(starts_at=func.now() - timedelta(minutes=1)), "INVALID_STATE"),
    ],
    ids=["not approved", "cancelled", "started"],
)
async def test_nobody_is_invited_to_a_show_that_will_not_take_place(client, published, state, code):
    show, guest = await _guest_seat(client, published)
    async with SessionLocal() as session:
        await session.execute(state)
        await session.commit()
    r = await client.post(f"/shows/{show}/invitations", json=guest, headers=published["organizer"])
    assert (r.status_code, r.json()["error"]["code"]) == (409, code)
    assert await db(select(func.count()).select_from(Ticket)) == 0
    emails = select(func.count()).where(Outbox.event_type == "InvitationIssued")
    assert await db(emails) == 0
    seat = select(ShowSeat.status).where(ShowSeat.seat_id == uuid.UUID(guest["seat_id"]))
    assert await db(seat) == "BLOCKED"


async def test_show_with_guests_is_not_moved_or_deleted_behind_their_back(client, published):
    """Only buyers were counted, so guests kept a ticket for the old time, or the delete failed."""
    show, guest = await _guest_seat(client, published)
    org_h = published["organizer"]
    r = await client.post(f"/shows/{show}/invitations", json=guest, headers=org_h)
    assert r.status_code == 201, r.text

    later = (datetime.now(UTC) + timedelta(days=60)).isoformat()
    r = await client.patch(f"/shows/{show}", json={"starts_at": later}, headers=org_h)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "INVALID_STATE")

    async with SessionLocal() as session:  # invited before this was refused for drafts
        await session.execute(update(Event).values(status="DRAFT"))
        await session.commit()
    r = await client.delete(f"/shows/{show}", headers=org_h)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "SHOW_HAS_SALES")


async def test_organizer_changes_nothing_on_a_cancelled_show(client, published):
    show, org_h = published["show_id"], published["organizer"]
    async with SessionLocal() as session:
        await session.execute(update(Show).values(cancelled_at=func.now()))
        await session.commit()
    later = (datetime.now(UTC) + timedelta(days=60)).isoformat()
    for change in ({"starts_at": later}, {"queue_enabled": True}):
        r = await client.patch(f"/shows/{show}", json=change, headers=org_h)
        assert (r.status_code, r.json()["error"]["code"]) == (409, "SHOW_CANCELLED")
