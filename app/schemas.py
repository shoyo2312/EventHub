"""What every router shares: local-time datetimes, names of people, cursor pagination."""

import base64
import binascii
import json
import re
import uuid
from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, Field, PlainSerializer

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


def encode_cursor(sort_value: datetime, row_id: uuid.UUID) -> str:
    raw = json.dumps({"s": sort_value.isoformat(), "i": str(row_id)}).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        data = json.loads(raw)
        return datetime.fromisoformat(data["s"]), uuid.UUID(data["i"])
    except (binascii.Error, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise validation_error(
            "Invalid cursor.", [{"loc": ["query", "cursor"], "message": "invalid"}]
        ) from exc
