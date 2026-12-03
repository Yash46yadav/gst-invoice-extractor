"""Track when pending deletion requests should be retried."""

from alembic import op

revision = "0009_purge_retry_schedule"
down_revision = "0008_account_deletions"
branch_labels = None
depends_on = None

TABLES = ("invoice_deletions", "account_deletions")


def upgrade() -> None:
    """Add retry timing and attempt counts to each receipt table."""
    for table in TABLES:
        op.execute(f"""
            ALTER TABLE {table}
                ADD COLUMN next_attempt_at timestamptz NOT NULL DEFAULT now(),
                ADD COLUMN attempts integer NOT NULL DEFAULT 0
        """)
        op.execute(f"""
            CREATE INDEX {table}_pending_due
            ON {table}(next_attempt_at, id)
            WHERE completed_at IS NULL
        """)


def downgrade() -> None:
    """Remove purge scheduling metadata."""
    for table in reversed(TABLES):
        op.execute(f"DROP INDEX {table}_pending_due")
        op.execute(f"""
            ALTER TABLE {table}
                DROP COLUMN attempts,
                DROP COLUMN next_attempt_at
        """)