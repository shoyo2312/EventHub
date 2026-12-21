"""How migrations connect: they run on the production database while customers are buying."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import event
from sqlalchemy.pool import Pool


def test_migrations_give_up_on_a_lock_after_3_seconds():
    # A migration waiting for a table's lock makes every query on that table wait behind it.
    seen = []

    def note(dbapi_connection, _record):
        cursor = dbapi_connection.cursor()
        cursor.execute("SHOW lock_timeout")
        seen.append(cursor.fetchone()[0])
        cursor.close()

    event.listen(Pool, "connect", note)
    try:
        command.upgrade(Config(Path(__file__).parents[1] / "alembic.ini"), "head")
    finally:
        event.remove(Pool, "connect", note)
    assert seen == ["3s"]
