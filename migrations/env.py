"""Alembic runs this file for every command (upgrade, downgrade, revision...).

It connects to the database from DATABASE_URL (via backend/db.py), or uses the
connection handed over in config.attributes["connection"] (the tests do that).
"""

from alembic import context

from backend.db import get_engine, metadata
import backend.usage  # noqa: F401  (defines usage_events, so it is in `metadata`)

target_metadata = metadata


def run_migrations(connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


connection = context.config.attributes.get("connection")
if connection is not None:
    run_migrations(connection)
else:
    with get_engine().connect() as connection:
        run_migrations(connection)
