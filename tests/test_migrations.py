"""How migrations connect: they run on the production database while customers are buying."""

import re
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import event, text
from sqlalchemy.pool import Pool

from app.db import engine

ROOT = Path(__file__).parents[1]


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
        command.upgrade(Config(ROOT / "alembic.ini"), "head")
    finally:
        event.remove(Pool, "connect", note)
    assert seen == ["3s"]


async def test_the_app_can_add_to_the_audit_log_but_not_rewrite_it():
    """Whoever gets hold of the app's database password must not be able to hide what they did."""
    role = re.sub(r"--.*", "", (ROOT / "ops/postgres/app-role.sql").read_text())
    role = role.replace(":'password'", "'x'")
    if_missing = "SELECT 1 FROM pg_roles WHERE rolname = 'eventhub_app'"
    script = ScriptDirectory.from_config(Config(ROOT / "alembic.ini"))
    revoke = script.get_revision("3e7a90c4d1b8").module

    def migrate(connection, step):
        with Operations.context(MigrationContext.configure(connection)):
            step()

    async def allowed(connection, table):
        rights = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE")
        ask = text("SELECT has_table_privilege('eventhub_app', :table, :right)")
        return {r for r in rights if await connection.scalar(ask, {"table": table, "right": r})}

    everything = {"SELECT", "INSERT", "UPDATE", "DELETE"}
    async with engine.connect() as connection:  # rolled back: a role belongs to the whole server
        for statement in filter(str.strip, role.split(";")):
            if "CREATE ROLE" in statement and await connection.scalar(text(if_missing)):
                continue
            await connection.execute(text(statement))
        assert await allowed(connection, "admin_actions") == everything
        await connection.run_sync(migrate, revoke.upgrade)
        assert await allowed(connection, "admin_actions") == {"SELECT", "INSERT"}
        assert await allowed(connection, "orders") == everything
        await connection.run_sync(migrate, revoke.downgrade)
        assert await allowed(connection, "admin_actions") == everything
        # The worker warns about an old backup: it may ask PostgreSQL when the last one ended.
        see = text("SELECT has_function_privilege('eventhub_app', 'pg_ls_waldir()', 'execute')")
        assert await connection.scalar(see) is False
        await connection.run_sync(migrate, script.get_revision("9a4f0c6d21be").module.upgrade)
        assert await connection.scalar(see) is True
