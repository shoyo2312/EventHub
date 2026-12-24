"""What only the website asks for: its settings, and the tags a shared link is previewed from."""

from app.config import settings
from tests.test_catalog import make_event, make_venue, publish


async def test_the_website_reads_its_settings_from_the_api(client, monkeypatch):
    """One build of the website runs everywhere: nothing about a server is compiled into it."""
    monkeypatch.setattr(settings, "terms_version", "2027-01")
    monkeypatch.setattr(settings, "turnstile_site_key", "0x4AAA")
    r = await client.get("/config")
    assert r.json() == {"terms_version": "2027-01", "turnstile_site_key": "0x4AAA"}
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
    # What an organizer types cannot leave its attribute: this lands in every visitor's page.
    assert "&quot;Đêm nhạc&quot; &lt;script&gt;" in r.text and "<script" not in r.text
    assert f'<meta property="og:url" content="{settings.frontend_url}/events/{event_id}">' in r.text
    assert f"{venue['name']}, {venue['city']}. Dòng một dòng hai xxx" in r.text
    assert "og:image" not in r.text  # it has no poster
    assert len(r.text) < 1500
