"""Plans per user (profiles) and the size of each call (usage_events.request_bytes).

- profiles: one row per user account with its plan ("free" or "premium").
  A new user gets a "free" row the first time they use the API. Change a plan by
  hand in the Supabase dashboard (Table Editor > profiles) for now; later the
  payment service does it.
- usage_events.request_bytes: how big the call was (text length or audio size),
  for the cost per user. Empty for calls made before this migration.
- An index on (user_id, created_at) so "this user's calls today" stays fast.

Revision ID: 0002
Revises: 0001
Created: 2026-12-29
"""

from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "profiles",
        sa.Column("user_id", sa.String(64), primary_key=True),
        sa.Column("plan", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.add_column("usage_events", sa.Column("request_bytes", sa.Integer(), nullable=True))
    op.create_index("ix_usage_events_user_created", "usage_events", ["user_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_usage_events_user_created", table_name="usage_events")
    with op.batch_alter_table("usage_events") as batch:  # batch: SQLite can't drop columns directly
        batch.drop_column("request_bytes")
    op.drop_table("profiles")
