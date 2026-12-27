"""What only the website asks for (web/), and what search engines and link previews read of it."""

import json
import logging
import uuid
from datetime import UTC, datetime
from html import escape

import sentry_sdk
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.router import client_ip
from app.catalog.router import get_event
from app.config import settings
from app.db import get_session, rate_limit
from app.models import Event, Show

log = logging.getLogger(__name__)
router = APIRouter(tags=["site"])
# Not under /api/v1: only nginx asks, while it puts the page together (ops/nginx/website.conf).
head_router = APIRouter()

# Anyone can report a broken page, and Sentry takes 5,000 errors a month (app/observability.py).
PAGE_ERRORS_FROM_EACH = 10  # address, an hour
PAGE_ERRORS_FROM_ALL = 50  # a day


class SiteConfig(BaseModel):
    terms_version: str
    turnstile_site_key: str | None
    support_email: str | None


@router.get("/config")
async def site_config(response: Response) -> SiteConfig:
    """The settings the website needs. None of them is a secret."""
    response.headers["Cache-Control"] = "public, max-age=60"
    return SiteConfig(
        terms_version=settings.terms_version,
        turnstile_site_key=settings.turnstile_site_key or None,
        support_email=settings.support_email or None,
    )


class PageError(BaseModel):
    message: str = Field(min_length=1, max_length=300)
    # Without its query: the links in our emails carry a token there.
    page: str = Field(pattern=r"^/[^?#\s]*$", max_length=200)
    where: str = Field(default="", max_length=300)


@router.post("/page-errors", status_code=204)
async def page_error(body: PageError, request: Request) -> None:
    """A page of the website broke in someone's browser. Nobody else would tell us."""
    await rate_limit(f"page-error:{client_ip(request)}", PAGE_ERRORS_FROM_EACH, 3600)
    await rate_limit("page-errors", PAGE_ERRORS_FROM_ALL, 86400)
    with sentry_sdk.new_scope() as scope:
        scope.fingerprint = ["page-error", body.message]  # an issue, and an email, for each fault
        log.error("a page of the website broke: %s (%s, %s)", body.message, body.page, body.where)


@head_router.get("/sitemap.xml", include_in_schema=False)
async def sitemap(session: AsyncSession = Depends(get_session)) -> Response:
    """Every event still on, for search engines: the home page lists the first shows only."""
    to_come = select(Show.event_id).where(Show.starts_at > func.now(), Show.cancelled_at.is_(None))
    events = await session.scalars(
        select(Event.id)
        .where(Event.status == "PUBLISHED", Event.id.in_(to_come))
        .order_by(Event.id)
        .limit(49_999)  # one file holds 50,000 addresses
    )
    pages = ["/", *(f"/events/{event_id}" for event_id in events)]
    urls = "".join(f"<url><loc>{settings.frontend_url}{page}</loc></url>" for page in pages)
    return Response(
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>',
        media_type="application/xml",
    )


@head_router.get("/_head/events/{event_id}", include_in_schema=False)
async def event_head(
    event_id: uuid.UUID, session: AsyncSession = Depends(get_session)
) -> HTMLResponse:
    """The tags Facebook, Zalo and others preview a shared event from. They run no JavaScript."""
    event = json.loads((await get_event(event_id, None, session)).body)
    url = f"{settings.frontend_url}/events/{event['id']}"
    about = " ".join(event["description"].split())
    if shows := [s for s in event["shows"] if not s["cancelled_at"]]:  # earliest first
        show = next(filter(_to_come, shows), shows[-1])  # once all are over, the last
        when = datetime.fromisoformat(show["starts_at"])
        about = f"{when:%H:%M %d/%m/%Y}, {show['venue']['name']}, {show['venue']['city']}. {about}"
    tags = {
        "og:type": "website",
        "og:site_name": "EventHub",
        "og:title": event["title"],
        "og:description": about[:200],
        "og:url": url,
        "og:image": event["poster_url"],
    }
    return HTMLResponse(
        "\n".join(
            [
                *(
                    f'<meta property="{name}" content="{escape(text)}">'
                    for name, text in tags.items()
                    if text
                ),
                f'<link rel="canonical" href="{url}">',
                # The page's first request, sent before its code is there. The same address as in
                # web/src/lib/hooks.ts, or it is asked twice.
                f'<link rel="preload" as="fetch" crossorigin href="/api/v1/events/{event["id"]}">',
                _shows_for_search(event, url),
            ]
        )
    )


def _to_come(show: dict) -> bool:
    return datetime.fromisoformat(show["starts_at"]) > datetime.now(UTC)


def _shows_for_search(event: dict, url: str) -> str:
    """The date, place and price that Google shows with a result (schema.org/Event)."""
    shows = [
        {
            "@context": "https://schema.org",
            "@type": "Event",
            "name": event["title"],
            "description": event["description"][:500],
            "image": event["poster_url"],
            "url": url,
            "startDate": show["starts_at"],
            "location": {
                "@type": "Place",
                "name": show["venue"]["name"],
                "address": f"{show['venue']['address']}, {show['venue']['city']}",
            },
            "offers": {
                "@type": "Offer",
                "url": url,
                "price": min((c["price"] for c in show["categories"]), default=None),
                "priceCurrency": "VND",
                "validFrom": show["sale_starts_at"],
                # Missing from an answer kept from the release before.
                "availability": "https://schema.org/"
                + ("SoldOut" if show.get("available_seats") == 0 else "InStock"),
            },
        }
        for show in event["shows"]
        if not show["cancelled_at"] and _to_come(show)
    ]
    # An organizer's "</script>" would end it: "<" never appears.
    data = json.dumps(shows[:10], ensure_ascii=False).replace("<", "\\u003c")
    return f'<script type="application/ld+json">{data}</script>'
