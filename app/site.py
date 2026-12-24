"""What only the website asks for (web/)."""

import json
import uuid
from datetime import datetime
from html import escape

from fastapi import APIRouter, Depends, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.catalog.router import get_event
from app.config import settings
from app.db import get_session

router = APIRouter(tags=["site"])
# Not under /api/v1: only nginx asks, while it puts the page together (ops/nginx/website.conf).
head_router = APIRouter()


class SiteConfig(BaseModel):
    terms_version: str
    turnstile_site_key: str | None


@router.get("/config")
async def site_config(response: Response) -> SiteConfig:
    """The settings the website's registration page needs. None of them is a secret."""
    response.headers["Cache-Control"] = "public, max-age=60"
    return SiteConfig(
        terms_version=settings.terms_version,
        turnstile_site_key=settings.turnstile_site_key or None,
    )


@head_router.get("/_head/events/{event_id}", include_in_schema=False)
async def event_head(
    event_id: uuid.UUID, session: AsyncSession = Depends(get_session)
) -> HTMLResponse:
    """The tags Facebook, Zalo and others preview a shared event from. They run no JavaScript."""
    event = json.loads((await get_event(event_id, None, session)).body)
    about = " ".join(event["description"].split())
    if show := next((s for s in event["shows"] if not s["cancelled_at"]), None):
        when = datetime.fromisoformat(show["starts_at"])
        about = f"{when:%H:%M %d/%m/%Y}, {show['venue']['name']}, {show['venue']['city']}. {about}"
    tags = {
        "og:type": "website",
        "og:site_name": "EventHub",
        "og:title": event["title"],
        "og:description": about[:200],
        "og:url": f"{settings.frontend_url}/events/{event_id}",
        "og:image": event["poster_url"],
    }
    return HTMLResponse(
        "\n".join(
            f'<meta property="{name}" content="{escape(text)}">'
            for name, text in tags.items()
            if text
        )
    )
