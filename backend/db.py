"""The connection to the database (Postgres on Supabase).

The rest of the app only needs get_engine(). Which database we use is decided by
one setting, DATABASE_URL in .env, so moving to another Postgres host means
changing that setting, not the code.
"""

from functools import lru_cache

from sqlalchemy import Engine, MetaData, create_engine, text

from backend.config import Config

# The list of all our tables. Each table is defined next to the code that uses it
# (e.g. usage_events in backend/usage.py); Alembic (migrations/) creates them.
metadata = MetaData()


def to_sqlalchemy_url(url: str) -> str:
    """Tell SQLAlchemy to use the psycopg (version 3) driver.

    Supabase gives "postgresql://...". Without "+psycopg", SQLAlchemy looks for
    the old psycopg2 driver, which we don't install. Other URLs (like the
    "sqlite://" the tests use) are left as they are.
    """
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


@lru_cache
def get_engine() -> Engine:
    """Create the engine once: SQLAlchemy's manager that opens and reuses connections."""
    url = Config().database_url
    if not url:
        raise RuntimeError(
            "DATABASE_URL is not set. Add the Supabase connection string to .env "
            "(see .env.example)."
        )
    # pool_pre_ping: check a connection is still alive before using it, because
    # Supabase's pooler closes connections that were idle for a while.
    return create_engine(to_sqlalchemy_url(url), pool_pre_ping=True)


def check_database(engine: Engine | None = None) -> bool:
    """Ask the database "are you there?" (SELECT 1). True if it answers."""
    engine = engine or get_engine()
    with engine.connect() as conn:
        return conn.execute(text("SELECT 1")).scalar() == 1
