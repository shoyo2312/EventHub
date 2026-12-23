"""Creates one on-sale show and N customers with tokens, and prints them as JSON for k6.

Writes straight to the database: run it against staging, never production.
"""

import argparse
import asyncio
import json
import sys
from datetime import UTC, datetime, timedelta

from sqlalchemy import insert, literal, select

from app.auth.security import create_access_token
from app.db import SessionLocal, engine
from app.models import Event, Seat, Show, ShowSeat, TicketCategory, User, Venue


async def main(customers: int, sections: int, sale_in: int | None = None) -> None:
    now = datetime.now(UTC)
    run = int(now.timestamp())  # so a second run does not collide with the first
    async with SessionLocal() as session:

        async def add(row):
            session.add(row)
            await session.flush()
            return row

        organizer = await add(
            User(email=f"o{run}@load.test", password_hash="x", full_name="O", role="organizer")
        )
        venue = await add(Venue(name=f"Load test {run}", city="Hanoi", address="x"))
        await session.execute(
            insert(Seat),
            [
                {"venue_id": venue.id, "section": f"S{s}", "row_label": str(r), "number": n}
                for s in range(sections)
                for r in range(1, 21)
                for n in range(1, 51)
            ],
        )
        event = await add(
            Event(
                organizer_id=organizer.id, title="Load test", status="PUBLISHED", published_at=now
            )
        )
        starts_at = now + timedelta(days=30)
        # Later on-sale: whoever joins before it is numbered in random order at that moment.
        sale_at = now + timedelta(seconds=sale_in) if sale_in else None
        show = await add(
            Show(
                event_id=event.id,
                venue_id=venue.id,
                starts_at=starts_at,
                sale_starts_at=sale_at,
                queue_enabled=True,
            )
        )
        category = await add(TicketCategory(show_id=show.id, name="GA", price=500_000))
        seats = select(literal(show.id), Seat.id, literal(category.id))
        await session.execute(
            insert(ShowSeat).from_select(
                ["show_id", "seat_id", "category_id"], seats.where(Seat.venue_id == venue.id)
            )
        )
        # Verified, or the queue turns them away.
        customer = {
            "password_hash": "x",
            "full_name": "C",
            "role": "customer",
            "email_verified_at": now,
        }
        ids = await session.scalars(
            insert(User).returning(User.id),
            [customer | {"email": f"c{run}-{i}@load.test"} for i in range(customers)],
        )
        tokens = [create_access_token(user_id, "customer") for user_id in ids]
        await session.commit()
    await engine.dispose()
    print(f"show {show.id}: {sections * 1000} seats, {customers} customers", file=sys.stderr)
    sale = sale_at.timestamp() if sale_at else None
    json.dump(
        {"show": str(show.id), "event": str(event.id), "sale_at": sale, "tokens": tokens},
        sys.stdout,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--customers", type=int, default=1000)
    parser.add_argument("--sections", type=int, default=5, help="1,000 seats each")
    parser.add_argument("--sale-in", type=int, help="seconds until on-sale; default: on sale now")
    args = parser.parse_args()
    asyncio.run(main(args.customers, args.sections, args.sale_in))
