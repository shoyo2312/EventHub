"""Roadmap 7.3: nobody reaches someone else's data through an `{id}` in the URL.

Every endpoint with a path parameter is called by each person who must not use it, with a valid
body, so that a 422 cannot hide a missing check. A new endpoint fails the second test until it
has a row here.
"""

import re

import pytest
from sqlalchemy import func, select

from app.db import SessionLocal
from app.main import app
from app.models import Order, Outbox, PaymentEvent
from tests.test_booking import seat_map
from tests.test_catalog import CATEGORIES, in_days, make_event, make_venue, publish
from tests.test_payments import checkout, db, webhook
from tests.test_storage import PNG

OWNER, ORGANIZER, CUSTOMER, STAFF = "its organizer", "another organizer", "a customer", "gate staff"
STRANGERS = (ORGANIZER, CUSTOMER, STAFF)
NOT_ADMIN = (OWNER, *STRANGERS)
NOTE = {"note": "Đã gọi cho khách"}
SHOW = {"venue_id": "{venue}", "starts_at": in_days(40), "categories": CATEGORIES}
GUEST = {"seat_id": "{free_seat}", "email": "khach@example.com", "full_name": "Khách mời"}

# (method, path, body, who is refused). A published event, its shows and seats are public: the
# rows that read them use a draft. `{me}` is the caller's own id.
ROUTES = [
    ("GET", "/events/{draft_event}", None, STRANGERS),
    ("GET", "/shows/{draft_show}/seats", None, STRANGERS),
    ("GET", "/shows/{draft_show}/seats/status", None, STRANGERS),
    ("POST", "/shows/{draft_show}/queue", None, STRANGERS),
    ("POST", "/events/{draft_event}/submit", None, STRANGERS),
    # The organizer's
    ("PATCH", "/events/{event}", {"title": "Đã bị đổi"}, STRANGERS),
    ("POST", "/events/{event}/poster", "poster", STRANGERS),
    ("POST", "/events/{event}/seat-map", "poster", STRANGERS),
    ("POST", "/events/{event}/shows", SHOW, STRANGERS),
    ("PATCH", "/shows/{show}", {"queue_enabled": True}, STRANGERS),
    ("DELETE", "/shows/{show}", None, STRANGERS),
    ("PATCH", "/ticket-categories/{category}", {"price": 1}, STRANGERS),
    ("POST", "/events/{event}/staff", {"email": "{my_email}"}, STRANGERS),
    ("GET", "/events/{event}/staff", None, STRANGERS),
    ("DELETE", "/events/{event}/staff/{staff}", None, STRANGERS),
    ("POST", "/shows/{show}/seats/block", {"seat_ids": ["{free_seat}"]}, STRANGERS),
    ("POST", "/shows/{show}/seats/unblock", {"seat_ids": ["{free_seat}"]}, STRANGERS),
    ("POST", "/shows/{show}/invitations", GUEST, STRANGERS),
    ("GET", "/shows/{show}/invitations", None, STRANGERS),
    ("POST", "/shows/{show}/invitations/{invitation}/resend", None, STRANGERS),
    ("DELETE", "/shows/{show}/invitations/{invitation}", None, STRANGERS),
    ("GET", "/shows/{show}/revenue", None, STRANGERS),
    ("GET", "/shows/{show}/funnel", None, STRANGERS),
    ("GET", "/shows/{show}/check-ins/summary", None, (ORGANIZER, CUSTOMER)),  # its staff may
    # The buyer's, which the show's organizer does not see either
    ("GET", "/holds/{hold}", None, NOT_ADMIN),
    ("DELETE", "/holds/{hold}", None, NOT_ADMIN),
    ("GET", "/orders/{order}", None, NOT_ADMIN),
    ("POST", "/orders/{order}/cancel", None, NOT_ADMIN),
    ("POST", "/orders/{order}/resend-tickets", None, NOT_ADMIN),
    ("GET", "/queue/{queue_token}", None, NOT_ADMIN),
    # Admins'
    ("POST", "/admin/events/{event}/approve", None, NOT_ADMIN),
    ("POST", "/admin/events/{event}/reject", {"reason": "Không đạt"}, NOT_ADMIN),
    ("PATCH", "/admin/events/{event}", {"title": "Đã bị đổi"}, NOT_ADMIN),
    ("PATCH", "/admin/ticket-categories/{category}", {"price": 1}, NOT_ADMIN),
    ("POST", "/admin/shows/{show}/cancel", {"reason": "Ca sĩ ốm"}, NOT_ADMIN),
    ("PATCH", "/admin/shows/{show}", {"starts_at": in_days(60)}, NOT_ADMIN),
    ("DELETE", "/admin/venues/{venue}", None, NOT_ADMIN),
    ("GET", "/admin/users/{me}", None, NOT_ADMIN),
    ("PATCH", "/admin/users/{me}", {"role": "admin"}, NOT_ADMIN),
    ("GET", "/admin/orders/{order}", None, NOT_ADMIN),
    ("POST", "/admin/orders/{order}/resend-tickets", None, NOT_ADMIN),
    ("POST", "/admin/orders/{order}/cancel", NOTE, NOT_ADMIN),
    ("POST", "/admin/orders/{order}/refund", NOTE, NOT_ADMIN),
    ("POST", "/admin/orders/{order}/accept", NOTE, NOT_ADMIN),
    ("POST", "/admin/orders/{order}/resolve", NOTE, NOT_ADMIN),
    ("POST", "/admin/payments/{payment}/resolve", NOTE, NOT_ADMIN),
    ("POST", "/admin/payments/{payment}/apply", NOTE | {"order_id": "{order}"}, NOT_ADMIN),
    ("POST", "/admin/outbox/{outbox}/retry", None, NOT_ADMIN),
]


def _fill(value, ids: dict):
    if isinstance(value, str):
        return value.format(**ids)
    if isinstance(value, list):
        return [_fill(v, ids) for v in value]
    if isinstance(value, dict):
        return {k: _fill(v, ids) for k, v in value.items()}
    return value


@pytest.fixture
async def world(client, make_user) -> tuple[dict, dict]:
    """What one organizer and one buyer own, and the people who must not touch it."""
    _, admin_h = await make_user("admin")
    org, org_h = await make_user("organizer")
    venue = await make_venue(client, admin_h)
    event, [show] = await make_event(client, org_h, venue["id"])
    await publish(client, event, org_h, admin_h)
    draft_event, [draft_show] = await make_event(client, org_h, venue["id"])
    seats = [s["seat_id"] for s in await seat_map(client, show["id"])]

    staff, staff_h = await make_user()
    r = await client.post(f"/events/{event}/staff", json={"email": staff.email}, headers=org_h)
    assert r.status_code == 201, r.text
    guest = GUEST | {"seat_id": seats[-1]}
    url = f"/shows/{show['id']}/seats/block"
    assert (await client.post(url, json={"seat_ids": seats[-1:]}, headers=org_h)).status_code == 204
    r = await client.post(f"/shows/{show['id']}/invitations", json=guest, headers=org_h)
    assert r.status_code == 201, r.text
    invitation = r.json()["id"]

    buyer, buyer_h = await make_user()
    order = await checkout(client, buyer_h, show["id"], seats[:1])
    assert (await webhook(client, 50_000, "no order reference")).status_code == 200
    # In the waiting room for real: its token gets its owner an answer, and nobody else.
    r = await client.patch(f"/shows/{show['id']}", json={"queue_enabled": True}, headers=org_h)
    assert r.status_code == 200, r.text
    queue_token = (await client.post(f"/shows/{show['id']}/queue", headers=buyer_h)).json()
    queue_token = queue_token["queue_token"]
    assert (await client.get(f"/queue/{queue_token}", headers=buyer_h)).status_code == 200
    async with SessionLocal() as session:
        failed = Outbox(event_type="X", aggregate_id=order["id"], payload={}, failed_at=func.now())
        session.add(failed)
        await session.commit()

    ids = {
        "event": event,
        "draft_event": draft_event,
        "show": show["id"],
        "draft_show": draft_show["id"],
        "venue": venue["id"],
        "category": show["categories"][0]["id"],
        "free_seat": seats[1],
        "staff": str(staff.id),
        "invitation": invitation,
        "order": order["id"],
        "hold": str(await db(select(Order.hold_id).where(Order.id == order["id"]))),
        "payment": str(await db(select(PaymentEvent.id))),
        "outbox": str(failed.id),
        "queue_token": queue_token,
    }
    other_org, other_org_h = await make_user("organizer")
    customer, customer_h = await make_user()
    callers = {
        OWNER: (org, org_h),
        ORGANIZER: (other_org, other_org_h),
        CUSTOMER: (customer, customer_h),
        STAFF: (staff, staff_h),
    }
    return ids, callers


async def test_no_one_reaches_what_is_not_theirs(client, world):
    ids, callers = world
    reached = []
    for method, path, body, refused in ROUTES:
        for who in refused:
            user, headers = callers[who]
            filled = ids | {"me": str(user.id), "my_email": user.email}
            if body == "poster":
                kwargs = {"files": {"file": ("poster.png", PNG, "image/png")}}
            else:
                kwargs = {} if body is None else {"json": _fill(body, filled)}
            r = await client.request(method, _fill(path, filled), headers=headers, **kwargs)
            if r.status_code not in (403, 404):
                reached.append(f"{who}: {method} {path} -> {r.status_code} {r.text[:80]}")
    assert reached == []


def test_every_endpoint_with_an_id_has_a_row():
    def shape(path: str) -> str:
        return re.sub(r"\{\w+\}", "{}", path.removeprefix("/api/v1"))

    served = {
        (method.upper(), shape(path))
        for path, operations in app.openapi()["paths"].items()
        if "{" in path
        for method in operations
    }
    assert {(method, shape(path)) for method, path, *_ in ROUTES} == served
