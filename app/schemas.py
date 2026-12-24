"""What every router shares: local-time datetimes, names of people, cursor pagination."""

import base64
import binascii
import json
import re
import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, Field, PlainSerializer
from sqlalchemy import Row, Select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from app.config import LOCAL_TZ
from app.errors import validation_error

# Stored in UTC, shown in Asia/Ho_Chi_Minh (+07:00).
LocalDatetime = Annotated[
    datetime, PlainSerializer(lambda d: d.astimezone(LOCAL_TZ).isoformat(), return_type=str)
]

# Lower case after the dot, so "TS.Trần" and "J.R.R." stay names.
_LINK = re.compile(r"://|\bwww\.|\w\.[a-z]{2,}")


def _one_line_name(name: str) -> str:
    name = " ".join(name.split())
    if not name:
        raise ValueError("a name is needed")
    if not name.isprintable() or _LINK.search(name):
        raise ValueError("a name cannot hold links or control characters")
    return name


# Names are printed in emails from our domain: one must not be able to pass for a message.
PersonName = Annotated[str, Field(max_length=200), AfterValidator(_one_line_name)]


class Page[T](BaseModel):
    items: list[T]
    next_cursor: str | None


def _encode_cursor(sort_value: datetime, row_id: uuid.UUID) -> str:
    raw = json.dumps({"s": sort_value.isoformat(), "i": str(row_id)}).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        data = json.loads(raw)
        return datetime.fromisoformat(data["s"]), uuid.UUID(data["i"])
    except (binascii.Error, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise validation_error(
            "Invalid cursor.", [{"loc": ["query", "cursor"], "message": "invalid"}]
        ) from exc


async def paginate(
    session: AsyncSession,
    stmt: Select,
    sort: InstrumentedAttribute[datetime],
    cursor: str | None,
    limit: int,
    newest_first: bool = False,
) -> tuple[Sequence[Row], str | None]:
    """One page of `stmt` and the cursor of the next, None after the last. `sort` is a time column
    of the first model `stmt` selects; the model's id orders rows of the same time."""
    key = (sort, sort.class_.id)
    if cursor is not None:
        after = tuple_(*_decode_cursor(cursor))
        stmt = stmt.where(tuple_(*key) < after if newest_first else tuple_(*key) > after)
    stmt = stmt.order_by(*(column.desc() if newest_first else column for column in key))
    rows = (await session.execute(stmt.limit(limit + 1))).all()  # one more: is there a next page?
    if len(rows) <= limit:
        return rows, None
    last = rows[limit - 1][0]
    return rows[:limit], _encode_cursor(getattr(last, sort.key), last.id)
