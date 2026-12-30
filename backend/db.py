"""The connection to the database (Postgres on Supabase).

The rest of the app only needs get_engine(). Which database we use is decided by
one setting, DATABASE_URL in .env, so moving to another Postgres host means
changing that setting, not the code.
"""

import ssl
from functools import lru_cache

from sqlalchemy import Engine, MetaData, create_engine, text

from backend.config import Config

# The list of all our tables. Each table is defined next to the code that uses it
# (e.g. usage_events in backend/usage.py); Alembic (migrations/) creates them.
metadata = MetaData()


def to_sqlalchemy_url(url: str) -> str:
    """Tell SQLAlchemy to use the pg8000 driver.

    Supabase gives "postgresql://...". Without "+pg8000", SQLAlchemy looks for
    the psycopg2 driver, which we don't install. pg8000 is written in plain Python
    (no DLL files), so Windows' Application Control can't block it, which happened
    with psycopg's DLLs. Other URLs (like the "sqlite://" the tests use) are left
    as they are.
    """
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+pg8000://" + url[len(prefix):]
    return url


def encrypted_connection() -> ssl.SSLContext:
    """Encrypt the connection (SSL), without checking the server's certificate.

    Supabase signs its certificate with its own root certificate, which the system
    doesn't know. This is the same level as psycopg's default ("prefer"): the data
    is encrypted on the way. Checking the certificate too needs Supabase's root
    certificate (roadmap B6).
    """
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return context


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
    url = to_sqlalchemy_url(url)
    connect_args = {"ssl_context": encrypted_connection()} if "+pg8000" in url else {}
    return create_engine(url, pool_pre_ping=True, connect_args=connect_args)


def check_database(engine: Engine | None = None) -> bool:
    """Ask the database "are you there?" (SELECT 1). True if it answers."""
    engine = engine or get_engine()
    with engine.connect() as conn:
        return conn.execute(text("SELECT 1")).scalar() == 1
