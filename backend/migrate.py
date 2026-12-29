"""Bring the database tables up to date (Alembic "upgrade head").

main.py calls upgrade_database() when the app starts, so a deploy with a new table
change needs no extra step on Render.
"""

from alembic import command
from alembic.config import Config as AlembicConfig

from backend.config import PROJECT_DIR


def alembic_config(connection=None) -> AlembicConfig:
    config = AlembicConfig(str(PROJECT_DIR / "alembic.ini"))
    if connection is not None:
        # migrations/env.py uses this connection instead of DATABASE_URL (tests).
        config.attributes["connection"] = connection
    return config


def upgrade_database(connection=None) -> None:
    """Apply every migration in migrations/versions/ that the database doesn't have yet."""
    command.upgrade(alembic_config(connection), "head")
