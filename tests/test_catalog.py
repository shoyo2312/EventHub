"""US-01 browse, US-02 seat map, US-03 create, US-04 review, US-05 poster, US-08 revenue."""

import asyncio
import re
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import event, insert, select, text, update

from app import storage
from app.catalog import router as catalog
from app.config import settings
from app.db import SessionLocal, engine, redis_client
from app.models import Hold, HoldSeat, Order, Show, ShowSeat, Ticket
from tests.test_storage import PNG, FakeS3

VENUE = {
    "name": "My Dinh Stadium",
    "city": "Hanoi",
    "address": "1 Le Duc Tho",
    "sections": [
        {"section": "A", "rows": [{"row_label": "1", "seats": 3}, {"row_label": "2", "seats": 2}]},
        {"section": "B", "rows": [{"row_label": "1", "seats": 4}]},
    ],
}
CATEGORIES = [
    {"name": "VIP", "price": 2_500_000, "sections": ["A"]},
    {"name": "Standard", "price": 800_000, "sections": ["B"]},
]


def in_days(days: int) -> str:
    return (datetime.now(UTC) + timedelta(days=days)).isoformat()


async def make_venue(client, admin_h, **overrides) -> dict:
    r = await client.post("/admin/venues", json=VENUE | overrides, headers=admin_h)
    assert r.status_code == 201, r.text
    return r.json()


async def make_event(client, org_h, venue_id, days=(30,)) -> tuple[str, list[dict]]:
    r = await client.post("/events", json={"title": "Year-End Concert"}, headers=org_h)
    assert r.status_code == 201, r.text
    event_id = r.json()["id"]
    shows = []
    for d in days:
        body = {"venue_id": venue_id, "starts_at": in_days(d), "categories": CATEGORIES}
        body["queue_enabled"] = False  # tests that need the waiting room turn it on
        r = await client.post(f"/events/{event_id}/shows", json=body, headers=org_h)
        assert r.status_code == 201, r.text
        shows.append(r.json())
    return event_id, shows


async def publish(client, event_id, org_h, admin_h) -> None:
    assert (await client.post(f"/events/{event_id}/submit", headers=org_h)).status_code == 200
    r = await client.post(f"/admin/events/{event_id}/approve", headers=admin_h)
    assert r.status_code == 200, r.text


async def test_organizer_to_customer_happy_path(client, make_user):
    _, admin_h = await make_user("admin")
    _, org_h = await make_user("organizer")
    venue = await make_venue(client, admin_h)
    assert venue["total_seats"] == 9
    assert [s["section"] for s in venue["sections"]] == ["A", "B"]

    event_id, [show] = await make_event(client, org_h, venue["id"])
    assert show["starts_at"].endswith("+07:00")

    # DRAFT: hidden from the public, visible to its organizer.
    assert (await client.get(f"/events/{event_id}")).status_code == 404
    assert (await client.get(f"/events/{event_id}", headers=org_h)).json()["status"] == "DRAFT"
    assert (await client.get(f"/shows/{show['id']}/seats")).status_code == 404

    assert (await client.post(f"/events/{event_id}/submit", headers=org_h)).status_code == 200
    queue = (await client.get("/admin/events", headers=admin_h)).json()["items"]
    assert [e["id"] for e in queue] == [event_id]
    r = await client.post(f"/admin/events/{event_id}/approve", headers=admin_h)
    assert r.json()["status"] == "PUBLISHED"
    assert r.json()["published_at"] is not None

    listed = (await client.get("/shows")).json()
    assert [i["show_id"] for i in listed["items"]] == [show["id"]]
    assert listed["items"][0]["min_price"] == 800_000
    assert listed["items"][0]["available_seats"] == 9
    assert listed["next_cursor"] is None
    detail = (await client.get(f"/events/{event_id}")).json()
    assert detail["shows"][0]["available_seats"] == 9

    seat_map = (await client.get(f"/shows/{show['id']}/seats")).json()
    assert [s["section"] for s in seat_map["sections"]] == ["A", "B"]
    row_a1 = seat_map["sections"][0]["rows"][0]
    assert row_a1["row_label"] == "1"
    assert [s["number"] for s in row_a1["seats"]] == [1, 2, 3]
    statuses = {
        s["status"] for sec in seat_map["sections"] for r in sec["rows"] for s in r["seats"]
    }
    assert statuses == {"AVAILABLE"}


async def test_event_page_query_count_does_not_grow_with_shows(client, make_user):
    _, admin_h = await make_user("admin")
    _, org_h = await make_user("organizer")
    venue = await make_venue(client, admin_h)
    queries, counts = [], []

    def record(conn, cursor, statement, *_):
        queries.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        for days in ((30,), (40, 30, 50)):
            event_id, shows = await make_event(client, org_h, venue["id"], days)
            queries.clear()
            r = await client.get(f"/events/{event_id}", headers=org_h)
            counts.append(len(queries))
            # Earliest first, each show with its own categories.
            assert r.json()["shows"] == sorted(shows, key=lambda s: s["starts_at"])
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)
    assert counts[0] == counts[1]


# The plan PostgreSQL reuses whatever the show, for a statement as the app sends it.
GENERIC_PLAN = """
CREATE FUNCTION pg_temp.generic_plan(query text) RETURNS SETOF text LANGUAGE plpgsql AS $$
BEGIN RETURN QUERY EXECUTE 'EXPLAIN (GENERIC_PLAN, COSTS OFF) ' || query; END $$
"""


async def _plans(request, *tables: str) -> list[str]:
    """The plan of each query on one of these tables that `request` makes."""
    queries, plans = [], []

    def record(conn, cursor, statement, *_):
        if any(re.search(rf"\b(FROM|JOIN|UPDATE) {table}\b", statement) for table in tables):
            queries.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        r = await request
        assert r.status_code == 200, r.text
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)

    async with engine.connect() as conn:
        await conn.exec_driver_sql(GENERIC_PLAN)
        # The tables of a test are so small that PostgreSQL would rather read them whole.
        await conn.exec_driver_sql("SET LOCAL enable_seqscan = off")
        for query in queries:
            rows = await conn.scalars(text("SELECT pg_temp.generic_plan(:query)"), {"query": query})
            plans.append("\n".join(rows))
        await conn.rollback()
    return plans


async def test_reports_read_the_tickets_and_orders_of_their_show_only(client, published):
    """Both are kept for ever, so a report that reads them all gets slower for ever."""

    async def report(name, table) -> str:
        url = f"/shows/{published['show_id']}/{name}"
        [plan] = await _plans(client.get(url, headers=published["organizer"]), table)
        return plan

    revenue = await report("revenue", "tickets")
    assert "uq_tickets_show_id_seat_id" in revenue and "ix_orders_paid_by_show" in revenue
    assert "uq_tickets_show_id_seat_id" in await report("check-ins/summary", "tickets")
    assert "ix_holds_show_id" in await report("funnel", "holds")


async def test_cancelling_a_show_reads_its_own_orders_and_holds_only(client, published):
    url, body = f"/admin/shows/{published['show_id']}/cancel", {"reason": "Ca sĩ ốm"}
    cancel = client.post(url, json=body, headers=published["admin"])
    plans = await _plans(cancel, "orders", "holds")
    # Refunds those paid, expires the rest, and then the holds.
    assert len(plans) == 3
    assert all("ix_orders_show_id" in p or "ix_holds_show_id" in p for p in plans), plans


async def test_submit_needs_a_show_and_only_admins_review(client, make_user):
    _, admin_h = await make_user("admin")
    _, org_h = await make_user("organizer")
    event_id = (await client.post("/events", json={"title": "Empty"}, headers=org_h)).json()["id"]

    r = await client.post(f"/events/{event_id}/submit", headers=org_h)
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "INVALID_STATE"

    venue = await make_venue(client, admin_h)
    event_id, _ = await make_event(client, org_h, venue["id"])
    await client.post(f"/events/{event_id}/submit", headers=org_h)
    r = await client.post(f"/admin/events/{event_id}/approve", headers=org_h)
    assert r.status_code == 403


async def test_every_section_needs_exactly_one_category(client, make_user):
    _, admin_h = await make_user("admin")
    _, org_h = await make_user("organizer")
    venue = await make_venue(client, admin_h)
    event_id = (await client.post("/events", json={"title": "X"}, headers=org_h)).json()["id"]

    for categories in (
        [{"name": "VIP", "price": 1, "sections": ["A"]}],  # B missing
        [
            {"name": "VIP", "price": 1, "sections": ["A", "B"]},
            {"name": "Std", "price": 1, "sections": ["B"]},  # B twice
        ],
        [{"name": "VIP", "price": 1, "sections": ["A", "B", "Z"]}],  # Z does not exist
    ):
        body = {"venue_id": venue["id"], "starts_at": in_days(5), "categories": categories}
        r = await client.post(f"/events/{event_id}/shows", json=body, headers=org_h)
        assert r.status_code == 422, categories
        assert r.json()["error"]["code"] == "VALIDATION_ERROR"

    past = {"venue_id": venue["id"], "starts_at": in_days(-1), "categories": CATEGORIES}
    r = await client.post(f"/events/{event_id}/shows", json=past, headers=org_h)
    assert r.status_code == 422


async def test_a_new_show_has_a_waiting_room_unless_its_organizer_turns_it_off(client, make_user):
    _, admin_h = await make_user("admin")
    _, org_h = await make_user("organizer")
    venue = await make_venue(client, admin_h)
    event_id = (await client.post("/events", json={"title": "X"}, headers=org_h)).json()["id"]
    body = {"venue_id": venue["id"], "categories": CATEGORIES}
    for day, extra, queue in ((5, {}, True), (6, {"queue_enabled": False}, False)):
        body["starts_at"] = in_days(day)
        r = await client.post(f"/events/{event_id}/shows", json=body | extra, headers=org_h)
        assert (r.status_code, r.json()["queue_enabled"]) == (201, queue)


async def test_organizers_only_touch_their_own_events(client, make_user):
    _, admin_h = await make_user("admin")
    _, org_h = await make_user("organizer")
    _, other_h = await make_user("organizer")
    _, customer_h = await make_user("customer")
    venue = await make_venue(client, admin_h)
    event_id, [show] = await make_event(client, org_h, venue["id"])

    r = await client.post("/events", json={"title": "X"}, headers=customer_h)
    assert r.status_code == 403
    # Another organizer cannot even see a DRAFT event...
    r = await client.patch(f"/events/{event_id}", json={"title": "Hijack"}, headers=other_h)
    assert r.status_code == 404
    await publish(client, event_id, org_h, admin_h)
    # ...and gets 403 once it is public.
    r = await client.patch(f"/events/{event_id}", json={"title": "Hijack"}, headers=other_h)
    assert r.status_code == 403
    r = await client.patch(f"/shows/{show['id']}", json={"queue_enabled": True}, headers=other_h)
    assert r.status_code == 403
    assert (await client.get(f"/shows/{show['id']}/revenue", headers=other_h)).status_code == 404


async def test_reject_then_edit_goes_back_to_draft(client, make_user):
    _, admin_h = await make_user("admin")
    _, org_h = await make_user("organizer")
    venue = await make_venue(client, admin_h)
    event_id, _ = await make_event(client, org_h, venue["id"])
    await client.post(f"/events/{event_id}/submit", headers=org_h)

    # Only DRAFT/REJECTED can be edited, and that includes the poster.
    r = await client.patch(f"/events/{event_id}", json={"title": "New"}, headers=org_h)
    assert r.status_code == 409
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 100
    r = await client.post(
        f"/events/{event_id}/poster", files={"file": ("p.png", png, "image/png")}, headers=org_h
    )
    assert r.json()["error"]["code"] == "INVALID_STATE"

    # The admin can check shows and prices before deciding; other users cannot.
    r = await client.get(f"/events/{event_id}", headers=admin_h)
    assert r.status_code == 200
    assert r.json()["shows"][0]["categories"]
    _, customer_h = await make_user()
    assert (await client.get(f"/events/{event_id}", headers=customer_h)).status_code == 404

    r = await client.post(f"/admin/events/{event_id}/reject", json={}, headers=admin_h)
    assert r.status_code == 422
    r = await client.post(
        f"/admin/events/{event_id}/reject", json={"reason": "Poster missing"}, headers=admin_h
    )
    assert r.json()["status"] == "REJECTED"
    assert r.json()["reject_reason"] == "Poster missing"

    r = await client.patch(f"/events/{event_id}", json={"title": "Fixed"}, headers=org_h)
    assert r.status_code == 200
    assert r.json()["status"] == "DRAFT"
    assert r.json()["title"] == "Fixed"

    r = await client.post(f"/admin/events/{event_id}/approve", headers=admin_h)
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "INVALID_STATE"

    # Once approved, the old rejection note is gone from the public page.
    await publish(client, event_id, org_h, admin_h)
    r = await client.get(f"/events/{event_id}")
    assert r.json()["status"] == "PUBLISHED"
    assert r.json()["reject_reason"] is None
    # A stale token on a public endpoint is treated as anonymous, not 401.
    r = await client.get(f"/events/{event_id}", headers={"Authorization": "Bearer expired"})
    assert r.status_code == 200


@pytest.mark.parametrize("correction", ["time", "price"])
async def test_a_rejected_event_is_sent_again_once_its_show_is_corrected(
    client, make_user, correction
):
    _, admin_h = await make_user("admin")
    _, org_h = await make_user("organizer")
    venue = await make_venue(client, admin_h)
    event_id, [show] = await make_event(client, org_h, venue["id"])

    async def correct() -> str:
        """The status of the event after it."""
        path, body = f"/shows/{show['id']}", {"sale_starts_at": in_days(3)}
        if correction == "price":
            path, body = f"/ticket-categories/{show['categories'][0]['id']}", {"name": "SVIP"}
        r = await client.patch(path, json=body, headers=org_h)
        assert r.status_code == 200, r.text
        return (await client.get(f"/events/{event_id}", headers=org_h)).json()["status"]

    assert (await client.post(f"/events/{event_id}/submit", headers=org_h)).status_code == 200
    assert await correct() == "PENDING_REVIEW"  # allowed meanwhile, and the admin goes on
    r = await client.post(f"/admin/events/{event_id}/reject", json={"reason": "x"}, headers=admin_h)
    assert r.json()["status"] == "REJECTED"
    assert await correct() == "DRAFT"
    await publish(client, event_id, org_h, admin_h)


async def test_the_same_show_is_not_added_twice(client, make_user):
    """Its answer was lost, so the organizer pressed again. Each seat would be sold twice."""
    _, admin_h = await make_user("admin")
    _, org_h = await make_user("organizer")
    venue = await make_venue(client, admin_h)
    event_id, _ = await make_event(client, org_h, venue["id"])
    show = {"venue_id": venue["id"], "starts_at": in_days(5), "categories": CATEGORIES}

    async def add(**other):
        return await client.post(f"/events/{event_id}/shows", json=show | other, headers=org_h)

    answers = await asyncio.gather(add(), add())
    assert sorted(r.status_code for r in answers) == [201, 409]
    r = await add()
    assert (r.status_code, r.json()["error"]["code"]) == (409, "SHOW_EXISTS")
    elsewhere = await make_venue(client, admin_h, name="Hanoi Opera House")
    assert (await add(venue_id=elsewhere["id"])).status_code == 201
    assert (await add(starts_at=in_days(6))).status_code == 201


@pytest.mark.parametrize("mover", ["organizer", "admin"])
async def test_a_show_is_not_moved_onto_another_of_its_event(client, make_user, mover):
    """The two would sell each seat of that night twice."""
    _, admin_h = await make_user("admin")
    _, org_h = await make_user("organizer")
    venue = await make_venue(client, admin_h)
    event_id, shows = await make_event(client, org_h, venue["id"], days=(30, 31, 32))
    await make_event(client, org_h, venue["id"], days=(33,))  # another event's night
    await publish(client, event_id, org_h, admin_h)
    first, second, third = (s["id"] for s in shows)
    prefix, headers = ("/admin", admin_h) if mover == "admin" else ("", org_h)

    async def move(show_id, starts_at):
        body = {"starts_at": starts_at}
        return await client.patch(f"{prefix}/shows/{show_id}", json=body, headers=headers)

    r = await move(second, shows[0]["starts_at"])
    assert (r.status_code, r.json()["error"]["code"]) == (409, "SHOW_EXISTS")
    assert (await move(first, shows[0]["starts_at"])).status_code == 200  # where it is already
    free = in_days(40)
    answers = await asyncio.gather(move(first, free), move(second, free))
    assert sorted(r.status_code for r in answers) == [200, 409]

    r = await client.post(f"/admin/shows/{third}/cancel", json={"reason": "x"}, headers=admin_h)
    assert r.status_code == 200, r.text
    assert (await move(first, shows[2]["starts_at"])).status_code == 200  # it sells nothing now


async def test_list_shows_filters_and_paginates(client, make_user, monkeypatch):
    monkeypatch.setattr(settings, "cache_ttl_seconds", 60)  # no page may pass for another
    _, admin_h = await make_user("admin")
    _, org_h = await make_user("organizer")
    hanoi = await make_venue(client, admin_h)
    saigon = await make_venue(client, admin_h, name="Phu Tho", city="Ho Chi Minh City")
    event_id, hanoi_shows = await make_event(client, org_h, hanoi["id"], days=(10, 20, 30))
    other_id, [saigon_show] = await make_event(client, org_h, saigon["id"], days=(15,))
    await make_event(client, org_h, hanoi["id"], days=(12,))  # stays DRAFT, never listed
    await publish(client, event_id, org_h, admin_h)
    await publish(client, other_id, org_h, admin_h)

    seen, cursor = [], None
    while True:
        params = {"limit": 2} | ({"cursor": cursor} if cursor else {})
        page = (await client.get("/shows", params=params)).json()
        assert len(page["items"]) <= 2
        seen += [i["show_id"] for i in page["items"]]
        if not (cursor := page["next_cursor"]):
            break
    expected = [hanoi_shows[0]["id"], saigon_show["id"], hanoi_shows[1]["id"], hanoi_shows[2]["id"]]
    assert seen == expected
    assert [i["show_id"] for i in (await client.get("/shows")).json()["items"]] == expected

    r = await client.get("/shows", params={"city": "Ho Chi Minh City"})
    assert [i["show_id"] for i in r.json()["items"]] == [saigon_show["id"]]
    # #28: customers type the city however they like.
    r = await client.get("/shows", params={"city": "ho chi minh city"})
    assert [i["show_id"] for i in r.json()["items"]] == [saigon_show["id"]]
    assert (await client.get("/cities")).json() == ["Hanoi", "Ho Chi Minh City"]
    r = await client.get("/shows", params={"to": in_days(16)})
    assert [i["show_id"] for i in r.json()["items"]] == [hanoi_shows[0]["id"], saigon_show["id"]]
    assert (await client.get("/shows", params={"cursor": "garbage"})).status_code == 422


@contextmanager
def recorded_queries():
    """The SQL sent to PostgreSQL meanwhile."""
    queries = []

    def record(conn, cursor, statement, *_):
        queries.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        yield queries
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)


async def test_a_list_page_no_cache_has_does_not_count_the_seats_again(
    client, published, monkeypatch
):
    """Anyone can ask for a page that is not cached, as often as they like: another `from`,
    another cursor. Counting every show's free seats each time slowed down a whole sale."""
    monkeypatch.setattr(settings, "cache_ttl_seconds", 60)
    with recorded_queries() as queries:
        for days in range(1, 11):
            r = await client.get("/shows", params={"from": in_days(days), "limit": days})
            assert [i["available_seats"] for i in r.json()["items"]] == [9], r.text
    assert len([q for q in queries if "show_seats" in q]) == 1


async def test_simultaneous_list_requests_share_the_work(client, published, monkeypatch):
    monkeypatch.setattr(settings, "cache_ttl_seconds", 60)
    with recorded_queries() as queries:
        same = [client.get("/shows") for _ in range(20)]
        assert {r.status_code for r in await asyncio.gather(*same)} == {200}
        assert len(queries) == 2, queries  # the page, and its free seats
        queries.clear()
        catalog._free_seats.clear()
        others = [client.get("/shows", params={"from": in_days(d)}) for d in range(20)]
        assert {r.status_code for r in await asyncio.gather(*others)} == {200}
    assert len([q for q in queries if "show_seats" in q]) == 1


async def test_simultaneous_event_pages_share_the_work(client, make_user, published, monkeypatch):
    monkeypatch.setattr(settings, "cache_ttl_seconds", 60)
    [item] = (await client.get("/shows")).json()["items"]
    _, h = await make_user()
    with recorded_queries() as queries:
        # Signed in or not: a published event looks the same to everyone.
        same = [
            client.get(f"/events/{item['event']['id']}", headers=h if i % 2 else {})
            for i in range(20)
        ]
        assert {r.status_code for r in await asyncio.gather(*same)} == {200}
    assert len(queries) == 3, queries  # the event, its shows, their prices


async def test_an_unpublished_event_many_ask_for_at_once_stays_private(
    client, make_user, published, monkeypatch
):
    """They share the look at whether it is published, never what its organizer and admins see."""
    monkeypatch.setattr(settings, "cache_ttl_seconds", 60)
    org_h, admin_h = published["organizer"], published["admin"]
    venue = await make_venue(client, admin_h, name="Small Hall")
    draft, _ = await make_event(client, org_h, venue["id"])
    _, customer_h = await make_user()
    _, other_h = await make_user("organizer")
    everyone = [({}, 404), (org_h, 200), (customer_h, 404), (admin_h, 200), (other_h, 404)]
    for asked in (everyone * 3, everyone[::-1] * 3):  # whoever comes first
        pages = await asyncio.gather(*(client.get(f"/events/{draft}", headers=h) for h, _ in asked))
        assert [r.status_code for r in pages] == [status for _, status in asked]
        assert {r.headers["cache-control"] for r in pages} == {"no-store"}
        assert await redis_client.exists(f"cache:event:{draft}") == 0
    assert (await client.get(f"/events/{uuid.uuid4()}", headers=admin_h)).status_code == 404


async def test_waiting_for_the_seat_count_keeps_no_database_connection(
    client, published, monkeypatch
):
    """Requests that wait for another one's count must leave the pool to holds and payments."""
    monkeypatch.setattr(settings, "cache_ttl_seconds", 60)
    with recorded_queries() as queries:
        async with catalog._counting:  # another request is counting
            pages = [
                asyncio.create_task(client.get("/shows", params={"from": in_days(d)}))
                for d in range(settings.db_pool_size + 5)
            ]
            await asyncio.sleep(0.5)
            assert not any(p.done() for p in pages)
            assert engine.pool.checkedout() == 0
            queries.clear()
        assert {(await p).status_code for p in pages} == {200}
    assert len(queries) == 1, queries  # the first one's count does for the others


async def test_a_show_deleted_while_its_seats_are_counted_has_none(client):
    gone = uuid.uuid4()
    async with SessionLocal() as session:
        assert await catalog._available_seats(session, [gone]) == {gone: 0}


async def test_list_times_are_rounded_down_to_the_minute(client, published, monkeypatch):
    """A website that sends the time now as `from` shares one cached page with everyone."""
    monkeypatch.setattr(settings, "cache_ttl_seconds", 60)
    [item] = (await client.get("/shows")).json()["items"]
    starts = datetime.now(UTC).replace(second=0, microsecond=0) + timedelta(days=5)
    async with SessionLocal() as session:
        await session.execute(update(Show).values(starts_at=starts))
        await session.commit()
    with recorded_queries() as queries:
        for seconds in (0, 1.5, 59.999999):
            moment = (starts + timedelta(seconds=seconds)).isoformat()
            r = await client.get("/shows", params={"from": moment, "to": moment})
            assert [i["show_id"] for i in r.json()["items"]] == [item["show_id"]], r.text
    assert len(queries) == 1, queries


async def test_a_mistyped_year_is_refused(client, published):
    """The year 9999 cannot be shown in Vietnam time: one such show made GET /shows fail for
    everybody. Nor can the year 1, which is how some clients write "no time"."""
    show, org_h, admin_h = published["show_id"], published["organizer"], published["admin"]
    venue = await make_venue(client, admin_h, name="Second Hall")
    event_id, [draft] = await make_event(client, org_h, venue["id"])
    new = {"venue_id": venue["id"], "starts_at": in_days(30), "categories": CATEGORIES}

    async def refused(field, when):
        change = {field: when}
        answers = [
            await client.post(f"/events/{event_id}/shows", json=new | change, headers=org_h),
            await client.patch(f"/shows/{draft['id']}", json=change, headers=org_h),
        ]
        if field == "starts_at":
            answers.append(await client.patch(f"/admin/shows/{show}", json=change, headers=admin_h))
        for r in answers:
            assert r.status_code == 422, r.text
            assert [f["loc"] for f in r.json()["error"]["details"]["fields"]] == [["body", field]]

    await refused("starts_at", in_days(6 * 365))
    await refused("starts_at", "9999-12-31T23:00:00Z")
    await refused("sale_starts_at", "0001-01-01T00:00:00Z")

    far = {"starts_at": in_days(4 * 365)}
    assert (await client.patch(f"/shows/{show}", json=far, headers=org_h)).status_code == 200
    assert (await client.get("/shows")).status_code == 200


async def test_shows_are_found_by_title_and_genre(client, make_user):
    _, admin_h = await make_user("admin")
    _, org_h = await make_user("organizer")
    venue = await make_venue(client, admin_h)
    ids = {}
    for title, genre in (("Đêm nhạc 100% Trịnh", "MUSIC"), ("Kịch nói", "THEATER")):
        ids[genre], _ = await make_event(client, org_h, venue["id"])
        body = {"title": title, "genre": genre}
        r = await client.patch(f"/events/{ids[genre]}", json=body, headers=org_h)
        assert r.json()["genre"] == genre
        await publish(client, ids[genre], org_h, admin_h)

    async def found(**params) -> list[str]:
        r = await client.get("/shows", params=params)
        assert r.status_code == 200, r.text
        return [i["event"]["genre"] for i in r.json()["items"]]

    assert await found() == ["MUSIC", "THEATER"]
    assert await found(genre="THEATER") == ["THEATER"]
    assert await found(q="  ĐÊM   nhạc ") == ["MUSIC"]
    assert await found(q="dem nhac") == ["MUSIC"]
    assert await found(q="KICH") == ["THEATER"]
    assert await found(q="nha\u0323c") == ["MUSIC"]  # how some keyboards write nhạc
    assert await found(q="trịnh nhạc") == ["MUSIC"]  # every word, in any order
    assert await found(q="trịnh kịch") == []
    assert await found(q="100%") == ["MUSIC"]
    assert await found(q="%") == ["MUSIC"]  # a character to look for, not a wildcard
    assert await found(q="_") == []
    assert await found(q="nhạc", genre="THEATER") == []
    assert await found(q="   ") == ["MUSIC", "THEATER"]
    assert (await client.get("/shows", params={"genre": "OPERA"})).status_code == 422

    for body, genre in (({"title": "X", "genre": "SPORTS"}, "SPORTS"), ({"title": "X"}, "OTHER")):
        r = await client.post("/events", json=body, headers=org_h)
        assert r.json()["genre"] == genre
    assert (await client.get("/shows", params={"q": "x" * 101})).status_code == 422

    show = (await client.get("/shows", params={"q": "kịch"})).json()["items"][0]
    assert show["venue"]["address"] == VENUE["address"]


async def test_a_search_cannot_be_served_another_searchs_page(client, monkeypatch):
    """The city and the title are free text: neither may spell the other's cache key."""
    keys = []

    async def record(key, *_):
        keys.append(key)
        return {"items": [], "next_cursor": None}

    monkeypatch.setattr(catalog, "cached", record)
    for params in ({"city": "a", "q": "b:c"}, {"city": "a:b", "q": "c"}, {"city": "a':'b:c"}):
        await client.get("/shows", params=params)
    assert len(set(keys)) == 3


async def test_a_city_longer_than_any_venues_is_refused(client):
    assert (await client.get("/shows", params={"city": "x" * 100})).status_code == 200
    assert (await client.get("/shows", params={"city": "x" * 101})).status_code == 422


async def test_poster_upload_checks_content_and_size(client, make_user):
    _, org_h = await make_user("organizer")
    event_id = (await client.post("/events", json={"title": "X"}, headers=org_h)).json()["id"]
    url = f"/events/{event_id}/poster"

    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 100
    r = await client.post(url, files={"file": ("p.png", png, "image/png")}, headers=org_h)
    assert r.status_code == 200
    poster = r.json()["poster_url"]
    assert poster.startswith(f"{settings.media_base_url}/posters/{event_id}-")
    assert poster.endswith(".png")
    got = await _fetch(poster)
    assert got.status_code == 200 and got.content == png
    assert got.headers["content-type"] == "image/png"

    # A text file renamed to .jpg is still rejected. So are an SVG and a page named .png: served
    # from the media domain, either could run a script (roadmap 7.3).
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    page = b"<!DOCTYPE html><html><script>alert(1)</script></html>"
    for name, data, kind in [
        ("p.jpg", b"hello", "image/jpeg"),
        ("p.svg", svg, "image/svg+xml"),
        ("p.png", page, "image/png"),
    ]:
        r = await client.post(url, files={"file": (name, data, kind)}, headers=org_h)
        assert r.json()["error"]["code"] == "UNSUPPORTED_FILE", name

    big = b"\xff\xd8\xff" + b"\x00" * (5 * 1024 * 1024)
    r = await client.post(url, files={"file": ("big.jpg", big, "image/jpeg")}, headers=org_h)
    assert r.json()["error"]["code"] == "FILE_TOO_LARGE"


async def test_a_file_is_not_read_before_its_sender_may_upload_it(client, make_user):
    """FastAPI stores the whole body of a File() parameter before it looks at the token: 110 files
    at once, from anyone, were more memory than an API process may use."""
    _, org_h = await make_user("organizer")
    _, other_h = await make_user("organizer")
    _, customer_h = await make_user()
    event_id = (await client.post("/events", json={"title": "X"}, headers=org_h)).json()["id"]
    read = 0

    async def body():
        nonlocal read
        for _ in range(100):
            read += 1
            yield b"x" * 65536

    kind = {"Content-Type": "multipart/form-data; boundary=b"}
    for headers, status in [({}, 401), (customer_h, 403), (other_h, 404)]:
        r = await client.post(f"/events/{event_id}/poster", content=body(), headers=headers | kind)
        assert (r.status_code, read) == (status, 0)


async def test_a_poster_without_a_file_is_a_422(client, make_user):
    _, org_h = await make_user("organizer")
    event_id = (await client.post("/events", json={"title": "X"}, headers=org_h)).json()["id"]
    url = f"/events/{event_id}/poster"
    for sent in ({"files": {"image": ("p.png", PNG)}}, {"data": {"file": "text"}}, {"json": {}}):
        r = await client.post(url, headers=org_h, **sent)
        assert r.status_code == 422, r.text
        assert r.json()["error"]["details"]["fields"][0]["loc"] == ["body", "file"]


async def _fetch(url: str) -> httpx.Response:
    """GETs a poster URL the way a browser would: straight from the bucket, no auth."""
    async with httpx.AsyncClient() as http:
        return await http.get(url)


async def _upload(client, event_id, org_h, data=PNG, name="p.png") -> httpx.Response:
    files = {"file": (name, data, "application/octet-stream")}
    return await client.post(f"/events/{event_id}/poster", files=files, headers=org_h)


async def test_new_poster_replaces_and_deletes_the_old_one(client, make_user):
    _, org_h = await make_user("organizer")
    event_id = (await client.post("/events", json={"title": "X"}, headers=org_h)).json()["id"]
    old = (await _upload(client, event_id, org_h)).json()["poster_url"]
    jpg = b"\xff\xd8\xff" + b"\x00" * 100
    new = (await _upload(client, event_id, org_h, jpg, "p.jpg")).json()["poster_url"]

    assert (await _fetch(old)).status_code == 404
    got = await _fetch(new)
    assert got.status_code == 200 and got.headers["content-type"] == "image/jpeg"
    event = (await client.get(f"/events/{event_id}", headers=org_h)).json()
    assert event["poster_url"] == new


async def test_a_seat_map_picture_is_kept_apart_from_the_poster(client, make_user):
    _, org_h = await make_user("organizer")
    event_id = (await client.post("/events", json={"title": "X"}, headers=org_h)).json()["id"]
    poster = (await _upload(client, event_id, org_h)).json()["poster_url"]
    files = {"file": ("m.png", PNG, "image/png")}
    r = await client.post(f"/events/{event_id}/seat-map", files=files, headers=org_h)
    assert r.status_code == 200, r.text
    seat_map = r.json()["seat_map_url"]
    assert seat_map.startswith(f"{settings.media_base_url}/seat-maps/{event_id}-")
    assert (await _fetch(seat_map)).status_code == 200

    event = (await client.get(f"/events/{event_id}", headers=org_h)).json()
    assert (event["poster_url"], event["seat_map_url"]) == (poster, seat_map)
    assert (await _fetch(poster)).status_code == 200


async def test_poster_storage_down_keeps_the_old_poster(client, make_user, monkeypatch):
    _, org_h = await make_user("organizer")
    event_id = (await client.post("/events", json={"title": "X"}, headers=org_h)).json()["id"]
    old = (await _upload(client, event_id, org_h)).json()["poster_url"]

    monkeypatch.setattr(storage, "_s3", FakeS3(down=True))
    r = await _upload(client, event_id, org_h)
    assert r.status_code == 503 and r.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
    event = (await client.get(f"/events/{event_id}", headers=org_h)).json()
    assert event["poster_url"] == old and event["status"] == "DRAFT"


async def test_poster_uploaded_while_the_event_is_submitted_is_refused(
    client, make_user, monkeypatch
):
    _, admin_h = await make_user("admin")
    _, org_h = await make_user("organizer")
    venue = await make_venue(client, admin_h)
    event_id, _ = await make_event(client, org_h, venue["id"])
    reached, go, stored = asyncio.Event(), asyncio.Event(), []
    real = catalog.save_public

    async def paused(key, data, content_type):  # a slow upload: submit lands in the middle
        reached.set()
        await go.wait()
        stored.append(await real(key, data, content_type))
        return stored[-1]

    monkeypatch.setattr(catalog, "save_public", paused)
    upload = asyncio.create_task(_upload(client, event_id, org_h))
    await asyncio.wait_for(reached.wait(), 5)
    # No row lock or connection is held while the file is stored, so submit is not blocked.
    assert (await client.post(f"/events/{event_id}/submit", headers=org_h)).status_code == 200
    go.set()

    r = await upload
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_STATE"
    event = (await client.get(f"/events/{event_id}", headers=org_h)).json()
    assert event["poster_url"] is None and event["status"] == "PENDING_REVIEW"
    assert (await _fetch(stored[0])).status_code == 404  # the file it stored is deleted


async def _sell_one_seat(show_id: str, customer_id) -> None:
    """Writes what phases C/D will produce for one paid seat: hold, order, ticket."""
    async with SessionLocal() as session:
        seat = (
            await session.execute(select(ShowSeat).where(ShowSeat.show_id == show_id).limit(1))
        ).scalar_one()
        hold_id = await session.scalar(
            insert(Hold)
            .values(
                user_id=customer_id,
                show_id=show_id,
                status="CONFIRMED",
                qty=1,
                expires_at=datetime.now(UTC),
                idempotency_key="k1",
            )
            .returning(Hold.id)
        )
        await session.execute(
            insert(HoldSeat).values(hold_id=hold_id, show_id=show_id, seat_id=seat.seat_id)
        )
        await session.execute(
            update(ShowSeat)
            .where(ShowSeat.show_id == show_id, ShowSeat.seat_id == seat.seat_id)
            .values(status="SOLD", hold_id=hold_id)
        )
        order_id = await session.scalar(
            insert(Order)
            .values(
                user_id=customer_id,
                show_id=show_id,
                hold_id=hold_id,
                status="PAID",
                total=2_500_000,
                payment_reference="EVHTEST001",
                idempotency_key="k2",
            )
            .returning(Order.id)
        )
        await session.execute(
            insert(Ticket).values(
                order_id=order_id,
                show_id=show_id,
                seat_id=seat.seat_id,
                category_id=seat.category_id,
                price=2_500_000,
                code="test-ticket-code",
            )
        )
        await session.commit()


async def test_show_with_sales_cannot_be_deleted_and_revenue_keeps_paid_price(client, make_user):
    _, admin_h = await make_user("admin")
    _, org_h = await make_user("organizer")
    customer, _ = await make_user("customer")
    venue = await make_venue(client, admin_h)
    event_id, [sold, empty] = await make_event(client, org_h, venue["id"], days=(10, 20))
    await publish(client, event_id, org_h, admin_h)
    await _sell_one_seat(sold["id"], customer.id)

    r = await client.delete(f"/shows/{sold['id']}", headers=org_h)
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "SHOW_HAS_SALES"
    # Shows of a published event cannot be deleted even without sales.
    r = await client.delete(f"/shows/{empty['id']}", headers=org_h)
    assert r.json()["error"]["code"] == "INVALID_STATE"
    _, [draft_show, _] = await make_event(client, org_h, venue["id"], days=(10, 20))
    assert (await client.delete(f"/shows/{draft_show['id']}", headers=org_h)).status_code == 204

    # A later price change does not rewrite revenue already earned.
    for category in sold["categories"]:
        r = await client.patch(
            f"/admin/ticket-categories/{category['id']}",
            json={"price": 9_000_000},
            headers=admin_h,
        )
        assert r.json()["price"] == 9_000_000

    for headers in (org_h, admin_h):
        revenue = (await client.get(f"/shows/{sold['id']}/revenue", headers=headers)).json()
        assert revenue["total_tickets_sold"] == 1
        assert revenue["total_revenue"] == 2_500_000
        assert sorted(c["tickets_sold"] for c in revenue["categories"]) == [0, 1]


async def test_browsers_may_call_the_api_from_any_origin(client):
    preflight = {
        "Origin": "https://frontend.example",
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "Authorization, Content-Type, Idempotency-Key",
    }
    r = await client.options("/holds", headers=preflight)
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] == "*"
    # The API takes tokens, never cookies: credentials must stay off with a wildcard origin.
    assert "access-control-allow-credentials" not in r.headers

    r = await client.get("/shows", headers={"Origin": "https://frontend.example"})
    assert r.headers["access-control-allow-origin"] == "*"


async def test_seat_map_has_a_documented_response_model(client, make_user):
    _, admin_h = await make_user("admin")
    _, org_h = await make_user("organizer")
    venue = await make_venue(client, admin_h)
    event_id, [show] = await make_event(client, org_h, venue["id"])
    await publish(client, event_id, org_h, admin_h)

    from app.main import app

    doc = app.openapi()["paths"]["/api/v1/shows/{show_id}/seats"]["get"]
    schema = doc["responses"]["200"]["content"]["application/json"]["schema"]
    assert schema == {"$ref": "#/components/schemas/SeatMapOut"}
    # The documented model must match what the endpoint really returns.
    seat_map = (await client.get(f"/shows/{show['id']}/seats")).json()
    assert catalog.SeatMapOut.model_validate(seat_map).model_dump(mode="json") == seat_map


async def test_organizer_and_admins_see_the_seats_before_the_event_is_published(
    client, make_user, monkeypatch
):
    """Seats are blocked by id (3.15), and that is best done before customers can take them."""
    monkeypatch.setattr(settings, "cache_ttl_seconds", 60)
    _, admin_h = await make_user("admin")
    _, org_h = await make_user("organizer")
    _, other_h = await make_user("organizer")
    _, customer_h = await make_user()
    venue = await make_venue(client, admin_h)
    _, [show] = await make_event(client, org_h, venue["id"])
    url = f"/shows/{show['id']}/seats"

    r = await client.get(url, headers=org_h)
    assert (r.status_code, r.headers["cache-control"]) == (200, "no-store"), r.text
    seat = catalog.SeatMapOut.model_validate(r.json()).sections[0].rows[0].seats[0]
    block = {"seat_ids": [str(seat.seat_id)]}
    r = await client.post(f"{url}/block", json=block, headers=org_h)
    assert r.status_code == 204
    r = await client.get(url, headers=admin_h)  # the new status: a draft's map is never cached
    assert r.json()["sections"][0]["rows"][0]["seats"][0]["status"] == "BLOCKED"
    # Nor did either of them put it where the public would find it.
    for headers in ({}, customer_h, other_h, {"Authorization": "Bearer expired"}):
        assert (await client.get(url, headers=headers)).status_code == 404
    missing = f"/shows/{uuid.uuid4()}/seats"
    assert (await client.get(missing, headers=admin_h)).status_code == 404


async def test_venues_are_listed_for_those_who_plan_shows(client, make_user):
    _, admin_h = await make_user("admin")
    _, org_h = await make_user("organizer")
    venue = await make_venue(client, admin_h)
    for headers in (admin_h, org_h):
        [listed] = (await client.get("/venues", headers=headers)).json()
        assert listed == venue
        assert (listed["total_seats"], len(listed["sections"])) == (9, 2)
    assert (await client.get("/venues", headers=(await make_user())[1])).status_code == 403
    assert (await client.get("/venues")).status_code == 401


async def test_my_events_are_the_organizers_own_newest_first(client, make_user):
    _, org_h = await make_user("organizer")
    _, other_h = await make_user("organizer")
    for title in ("First", "Second", "Third"):
        await client.post("/events", json={"title": title}, headers=org_h)
    await client.post("/events", json={"title": "Not mine"}, headers=other_h)

    page = (await client.get("/me/events", params={"limit": 2}, headers=org_h)).json()
    assert [(e["title"], e["status"]) for e in page["items"]] == [
        ("Third", "DRAFT"),
        ("Second", "DRAFT"),
    ]
    rest = {"limit": 2, "cursor": page["next_cursor"]}
    page = (await client.get("/me/events", params=rest, headers=org_h)).json()
    assert ([e["title"] for e in page["items"]], page["next_cursor"]) == (["First"], None)
    assert (await client.get("/me/events", headers=(await make_user())[1])).status_code == 403


@pytest.mark.parametrize("picture", ["poster", "seat-map"])
async def test_a_picture_is_not_read_before_its_sender_may_upload_it(client, make_user, picture):
    """FastAPI stores the whole body of a File() parameter before it looks at the token: 110 files
    at once, from anyone, were more memory than an API process may use."""
    _, org_h = await make_user("organizer")
    _, other_h = await make_user("organizer")
    _, customer_h = await make_user()
    event_id = (await client.post("/events", json={"title": "X"}, headers=org_h)).json()["id"]
    url = f"/events/{event_id}/{picture}"
    read = 0

    async def body():
        nonlocal read
        for _ in range(100):
            read += 1
            yield b"x" * 65536

    kind = {"Content-Type": "multipart/form-data; boundary=b"}
    for headers, status in [({}, 401), (customer_h, 403), (other_h, 404)]:
        r = await client.post(url, content=body(), headers=headers | kind)
        assert (r.status_code, read) == (status, 0)

    for sent in ({"files": {"image": ("p.png", PNG)}}, {"data": {"file": "text"}}, {"json": {}}):
        r = await client.post(url, headers=org_h, **sent)
        assert r.status_code == 422, r.text
        assert r.json()["error"]["details"]["fields"][0]["loc"] == ["body", "file"]
