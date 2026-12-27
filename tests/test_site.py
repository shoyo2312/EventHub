"""What only the website asks for, and what search engines and link previews read of it."""

import json
import logging
import re
from datetime import datetime

import pytest

from app import site
from app.config import settings
from tests.test_booking import seat_map
from tests.test_catalog import make_event, make_venue, publish
from tests.test_payments import start_show


async def test_the_website_reads_its_settings_from_the_api(client, monkeypatch):
    """One build of the website runs everywhere: nothing about a server is compiled into it."""
    monkeypatch.setattr(settings, "terms_version", "2027-01")
    monkeypatch.setattr(settings, "turnstile_site_key", "0x4AAA")
    monkeypatch.setattr(settings, "support_email", "hotro@eventhub.example")
    r = await client.get("/config")
    assert r.json() == {
        "terms_version": "2027-01",
        "turnstile_site_key": "0x4AAA",
        "support_email": "hotro@eventhub.example",
    }
    assert r.headers["cache-control"] == "public, max-age=60"
    monkeypatch.setattr(settings, "turnstile_site_key", "")
    assert (await client.get("/config")).json()["turnstile_site_key"] is None


async def test_a_shared_event_link_is_previewed_with_its_title_date_and_poster(client, make_user):
    _, admin_h = await make_user("admin")
    _, org_h = await make_user("organizer")
    venue = await make_venue(client, admin_h)
    event_id, _ = await make_event(client, org_h, venue["id"])
    title = '"Đêm nhạc" <script>alert(1)</script>'
    text = {"title": title, "description": "Dòng một\n\ndòng hai " + "x" * 500}
    assert (await client.patch(f"/events/{event_id}", json=text, headers=org_h)).status_code == 200

    head = f"http://test/_head/events/{event_id}"
    r = await client.get(head, headers=org_h)
    assert r.status_code == 404  # a draft tells nobody it exists, whoever asks
    await publish(client, event_id, org_h, admin_h)
    r = await client.get(head)
    assert r.headers["content-type"].startswith("text/html")
    # What an organizer types cannot leave its place: this lands in every visitor's page.
    assert "&quot;Đêm nhạc&quot; &lt;script&gt;" in r.text
    assert '<script type="application/ld+json">' in r.text  # for search engines, and no other
    assert r.text.lower().count("<script") == r.text.lower().count("</script") == 1
    assert f'<meta property="og:url" content="{settings.frontend_url}/events/{event_id}">' in r.text
    assert f"{venue['name']}, {venue['city']}. Dòng một dòng hai xxx" in r.text
    assert "og:image" not in r.text  # it has no poster
    assert f'href="/api/v1/events/{event_id}"' in r.text  # sent before the page's code is there

    # The same for a search engine, one entry for each show still to come.
    [show] = json.loads(r.text.partition('ld+json">')[2].partition("</script>")[0])
    assert show["name"] == title
    assert show["location"]["name"] == venue["name"]
    detail = (await client.get(f"/events/{event_id}")).json()["shows"][0]
    assert show["startDate"] == detail["starts_at"]
    prices = [c["price"] for c in detail["categories"]]
    assert (show["offers"]["price"], show["offers"]["priceCurrency"]) == (min(prices), "VND")
    assert show["offers"]["availability"] == "https://schema.org/InStock"


async def test_a_shared_link_names_the_next_night_not_one_that_is_over(client, make_user):
    _, admin_h = await make_user("admin")
    _, org_h = await make_user("organizer")
    venue = await make_venue(client, admin_h)
    event_id, shows = await make_event(client, org_h, venue["id"], days=(30, 31, 32))
    await publish(client, event_id, org_h, admin_h)

    async def named() -> list[bool]:
        head = (await client.get(f"http://test/_head/events/{event_id}")).text
        about = head.partition('og:description" content="')[2].partition('"')[0]
        nights = (await client.get(f"/events/{event_id}")).json()["shows"]
        days = [datetime.fromisoformat(s["starts_at"]) for s in nights]
        return [f"{day:%H:%M %d/%m/%Y}" in about for day in days]

    assert await named() == [True, False, False]
    await start_show(shows[0]["id"])
    assert await named() == [False, True, False]
    r = await client.post(
        f"/admin/shows/{shows[1]['id']}/cancel", json={"reason": "x"}, headers=admin_h
    )
    assert r.status_code == 200, r.text
    assert await named() == [False, False, True]


async def test_search_engines_hear_that_a_show_is_sold_out(client, published, monkeypatch):
    monkeypatch.setattr(settings, "cache_ttl_seconds", 0)
    show, org_h = published["show_id"], published["organizer"]
    seats = {"seat_ids": [s["seat_id"] for s in await seat_map(client, show)]}
    r = await client.post(f"/shows/{show}/seats/block", json=seats, headers=org_h)
    assert r.status_code == 204
    event_id = (await client.get("/me/events", headers=org_h)).json()["items"][0]["id"]
    r = await client.get(f"http://test/_head/events/{event_id}")
    assert '"availability": "https://schema.org/SoldOut"' in r.text


async def test_the_sitemap_lists_the_events_still_on(client, make_user):
    _, admin_h = await make_user("admin")
    _, org_h = await make_user("organizer")
    venue = await make_venue(client, admin_h)
    draft, _ = await make_event(client, org_h, venue["id"])
    on_sale, _ = await make_event(client, org_h, venue["id"])
    await publish(client, on_sale, org_h, admin_h)
    called_off, [show] = await make_event(client, org_h, venue["id"])
    await publish(client, called_off, org_h, admin_h)
    r = await client.post(
        f"/admin/shows/{show['id']}/cancel", json={"reason": "x"}, headers=admin_h
    )
    assert r.status_code == 200, r.text

    r = await client.get("http://test/sitemap.xml")
    assert r.headers["content-type"].startswith("application/xml")
    pages = re.findall(r"<loc>(.*?)</loc>", r.text)
    assert pages == [f"{settings.frontend_url}/", f"{settings.frontend_url}/events/{on_sale}"]


async def test_a_page_that_breaks_in_a_browser_is_reported(client, caplog):
    fault = {"message": "x is undefined", "page": "/events/1", "where": "at Buy (index.js:1:2)"}
    with caplog.at_level(logging.ERROR):
        assert (await client.post("/page-errors", json=fault)).status_code == 204
    [record] = caplog.records
    assert record.getMessage() == (
        "a page of the website broke: x is undefined (/events/1, at Buy (index.js:1:2))"
    )
    # A link from an email carries its token after "?" or "#": that must never reach the log.
    for page in ("/reset-password?token=secret", "/reset-password#token=secret", "https://x/", ""):
        r = await client.post("/page-errors", json=fault | {"page": page})
        assert r.status_code == 422, page
    assert (
        await client.post("/page-errors", json=fault | {"message": "x" * 301})
    ).status_code == 422


@pytest.mark.parametrize("limit", ["EACH", "ALL"])
async def test_page_errors_cannot_use_up_the_reports_of_a_month(client, caplog, monkeypatch, limit):
    monkeypatch.setattr(site, f"PAGE_ERRORS_FROM_{limit}", 2)
    fault = {"message": "x", "page": "/"}
    with caplog.at_level(logging.ERROR):
        codes = [(await client.post("/page-errors", json=fault)).status_code for _ in range(3)]
    assert codes == [204, 204, 429]
    assert len(caplog.records) == 2
