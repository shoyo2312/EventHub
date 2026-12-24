"""Managing invitations (roadmap 3.15): the guest list, sending one again, withdrawing it, and
telling guests that their show is cancelled."""

import asyncio
import uuid

import pytest
from sqlalchemy import func, select

from app import worker
from app.catalog import router as catalog
from app.db import SessionLocal
from app.models import Outbox, ShowSeat, Ticket
from app.ticketing import router as ticketing
from tests.test_booking import hold, seat_map
from tests.test_payments import capture_emails, checkout, db, pay, start_show


@pytest.fixture
async def guests(client, published):
    """Invites guests by name, each to their own seat, and returns the invitations."""
    show, org_h = published["show_id"], published["organizer"]
    seats = iter([s["seat_id"] for s in await seat_map(client, show)])

    async def invite(*names: str) -> list[dict]:
        invitations = []
        for name in names:
            seat = next(seats)
            block = {"seat_ids": [seat]}
            r = await client.post(f"/shows/{show}/seats/block", json=block, headers=org_h)
            assert r.status_code == 204
            guest = {"seat_id": seat, "email": f"{name.lower()}@example.com", "full_name": name}
            r = await client.post(f"/shows/{show}/invitations", json=guest, headers=org_h)
            assert r.status_code == 201, r.text
            invitations.append(r.json())
        return invitations

    return invite


async def _seat_status(seat_id: str) -> str:
    return await db(select(ShowSeat.status).where(ShowSeat.seat_id == uuid.UUID(seat_id)))


async def _sold_ticket(client, make_user, show) -> str:
    _, h = await make_user()
    free = [s["seat_id"] for s in await seat_map(client, show) if s["status"] == "AVAILABLE"]
    await pay(client, await checkout(client, h, show, free[-1:]))
    await worker.issue_tickets()
    return str(await db(select(Ticket.id).where(Ticket.order_id.is_not(None))))


async def test_the_guest_list_says_who_sits_where_and_who_is_in(
    client, make_user, published, guests
):
    show, org_h = published["show_id"], published["organizer"]
    lan, minh, hoa = await guests("Lan", "Minh", "Hoa")
    await _sold_ticket(client, make_user, show)  # a buyer is not a guest
    await start_show(show)
    scan = {"code": minh["code"], "show_id": show}
    assert (await client.post("/check-ins", json=scan, headers=org_h)).json()["valid"]

    url = f"/shows/{show}/invitations"
    page = (await client.get(url, params={"limit": 2}, headers=org_h)).json()
    assert [g["guest_name"] for g in page["items"]] == ["Hoa", "Minh"]  # newest first
    assert page["items"][0] == hoa
    assert (hoa["seat"], hoa["checked_in_at"]) == (
        {"section": "A", "row_label": "1", "number": 3},
        None,
    )
    assert page["items"][1]["checked_in_at"] is not None
    rest = {"limit": 2, "cursor": page["next_cursor"]}
    page = (await client.get(url, params=rest, headers=org_h)).json()
    assert (page["items"], page["next_cursor"]) == ([lan], None)

    assert len((await client.get(url, headers=published["admin"])).json()["items"]) == 3
    _, other_org_h = await make_user("organizer")
    assert (await client.get(url, headers=other_org_h)).status_code == 404
    _, customer_h = await make_user()
    assert (await client.get(url, headers=customer_h)).status_code == 403


async def test_an_invitation_is_emailed_again_a_few_times(client, published, guests, monkeypatch):
    sent = capture_emails(monkeypatch)
    show, org_h = published["show_id"], published["organizer"]
    [lan] = await guests("Lan")
    url = f"/shows/{show}/invitations/{lan['id']}/resend"
    for _ in range(3):
        assert (await client.post(url, headers=org_h)).status_code == 202
    assert (await client.post(url, headers=org_h)).status_code == 429
    await ticketing.process_outbox()
    assert [to for to, *_ in sent] == ["lan@example.com"] * 4
    assert all(lan["code"] in mail.text for _, mail, *_ in sent)  # the same ticket, not a new one


async def test_an_organizer_sends_only_so_many_invitations_an_hour(
    client, published, guests, monkeypatch
):
    """They go out with the same quota as the tickets of everyone else."""
    monkeypatch.setattr(catalog, "INVITATIONS_PER_HOUR", 3)
    show, org_h = published["show_id"], published["organizer"]
    lan, _ = await guests("Lan", "Minh")
    url = f"/shows/{show}/invitations"
    r = await client.post(f"{url}/{lan['id']}/resend", headers=org_h)
    assert r.status_code == 202  # counts as one more
    await client.delete(f"{url}/{lan['id']}", headers=org_h)
    again = {"seat_id": lan["seat_id"], "email": "lan@example.com", "full_name": "Lan"}
    r = await client.post(url, json=again, headers=org_h)
    assert (r.status_code, r.json()["error"]["code"]) == (429, "RATE_LIMITED")
    assert await _seat_status(lan["seat_id"]) == "BLOCKED"


async def test_a_withdrawn_invitation_opens_no_gate_and_frees_its_seat(
    client, make_user, published, guests, monkeypatch
):
    sent = capture_emails(monkeypatch)
    show, org_h = published["show_id"], published["organizer"]
    [lan] = await guests("Lan")
    await ticketing.process_outbox()
    sent.clear()

    url = f"/shows/{show}/invitations/{lan['id']}"
    assert (await client.delete(url, headers=org_h)).status_code == 204
    assert (await client.delete(url, headers=org_h)).status_code == 404
    scan = {"code": lan["code"], "show_id": show}
    assert (await client.post("/check-ins", json=scan, headers=org_h)).status_code == 404
    await ticketing.process_outbox()
    [(to, mail, *_)] = sent
    assert to == "lan@example.com" and "thu hồi" in mail.text and lan["code"] not in mail.text

    # Back to blocked, not on sale: the organizer invites someone else, or sells it.
    assert await _seat_status(lan["seat_id"]) == "BLOCKED"
    guest = {"seat_id": lan["seat_id"], "email": "minh@example.com", "full_name": "Minh"}
    r = await client.post(f"/shows/{show}/invitations", json=guest, headers=org_h)
    assert r.status_code == 201 and r.json()["code"] != lan["code"]
    url = f"/shows/{show}/invitations/{r.json()['id']}"
    assert (await client.delete(url, headers=org_h)).status_code == 204
    seat = {"seat_ids": [lan["seat_id"]]}
    r = await client.post(f"/shows/{show}/seats/unblock", json=seat, headers=org_h)
    assert r.status_code == 204
    _, buyer_h = await make_user()
    assert (await hold(client, buyer_h, show, seat["seat_ids"])).status_code == 201
    async with SessionLocal() as session:
        problems = (await session.execute(worker.CHECKS)).all()
    assert all(count == 0 for _, count in problems), problems


async def test_a_guest_who_is_inside_keeps_the_ticket(client, published, guests):
    show, org_h = published["show_id"], published["organizer"]
    [lan] = await guests("Lan")
    await start_show(show)
    scan = {"code": lan["code"], "show_id": show}
    assert (await client.post("/check-ins", json=scan, headers=org_h)).json()["valid"]
    r = await client.delete(f"/shows/{show}/invitations/{lan['id']}", headers=org_h)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "INVALID_STATE")
    assert await _seat_status(lan["seat_id"]) == "INVITED"


async def test_only_the_shows_own_invitations_can_be_touched(client, make_user, published, guests):
    show, org_h = published["show_id"], published["organizer"]
    [lan] = await guests("Lan")
    sold = await _sold_ticket(client, make_user, show)
    _, other_org_h = await make_user("organizer")
    for ticket, headers, status in (
        (sold, org_h, 404),  # a ticket someone paid for is never an invitation
        (lan["id"], other_org_h, 403),
        (lan["id"], published["admin"], 403),
        (str(uuid.uuid4()), org_h, 404),
    ):
        url = f"/shows/{show}/invitations/{ticket}"
        assert (await client.delete(url, headers=headers)).status_code == status
        assert (await client.post(f"{url}/resend", headers=headers)).status_code == status
    elsewhere = f"/shows/{uuid.uuid4()}/invitations/{lan['id']}"
    assert (await client.delete(elsewhere, headers=org_h)).status_code == 404
    assert await db(select(func.count()).select_from(Ticket)) == 2


async def test_emails_still_queued_for_a_withdrawn_invitation_are_dropped(
    client, published, guests, monkeypatch
):
    """The ticket is gone by then: they must neither go out nor be retried for hours."""
    sent = capture_emails(monkeypatch)
    show, org_h, admin_h = published["show_id"], published["organizer"], published["admin"]
    [lan] = await guests("Lan")  # InvitationIssued is queued
    from tests.test_catalog import in_days

    moved = {"starts_at": in_days(40)}  # and ShowChanged
    assert (await client.patch(f"/admin/shows/{show}", json=moved, headers=admin_h)).is_success
    url = f"/shows/{show}/invitations/{lan['id']}"
    assert (await client.delete(url, headers=org_h)).status_code == 204
    await ticketing.process_outbox()
    assert ["thu hồi" in mail.text for _, mail, *_ in sent] == [True]
    left = select(func.count()).where(Outbox.processed_at.is_(None))
    assert await db(left) == 0


async def test_guests_hear_that_their_show_is_cancelled(
    client, make_user, published, guests, monkeypatch
):
    sent = capture_emails(monkeypatch)
    show, org_h = published["show_id"], published["organizer"]
    lan, minh = await guests("Lan", "Minh")
    await _sold_ticket(client, make_user, show)
    await ticketing.process_outbox()
    [late] = await guests("Hoa")  # her invitation is still queued
    sent.clear()

    url = f"/admin/shows/{show}/cancel"
    r = await client.post(url, json={"reason": "Ca sĩ ốm"}, headers=published["admin"])
    assert r.status_code == 200, r.text
    await ticketing.process_outbox()
    told = [(to, mail) for to, mail, *_ in sent if "vé mời" in mail.text.lower()]
    assert sorted(to for to, _ in told) == [
        "hoa@example.com",
        "lan@example.com",
        "minh@example.com",
    ]
    assert all("đã bị huỷ" in mail.text for _, mail in told)
    assert len(sent) == 4  # and the buyer, about the money
    assert not any(late["code"] in mail.text for _, mail, *_ in sent)  # no ticket for it now

    for call in (
        client.post(f"/shows/{show}/invitations/{lan['id']}/resend", headers=org_h),
        client.delete(f"/shows/{show}/invitations/{minh['id']}", headers=org_h),
    ):
        r = await call
        assert (r.status_code, r.json()["error"]["code"]) == (409, "SHOW_CANCELLED")


async def test_withdrawing_twice_at_once_tells_the_guest_once(client, published, guests):
    show, org_h = published["show_id"], published["organizer"]
    [lan] = await guests("Lan")
    url = f"/shows/{show}/invitations/{lan['id']}"
    codes = await asyncio.gather(*(client.delete(url, headers=org_h) for _ in range(5)))
    assert sorted(r.status_code for r in codes)[0] == 204
    assert sum(r.status_code == 204 for r in codes) == 1
    told = select(func.count()).where(Outbox.event_type == "InvitationCancelled")
    assert (await db(told), await _seat_status(lan["seat_id"])) == (1, "BLOCKED")
