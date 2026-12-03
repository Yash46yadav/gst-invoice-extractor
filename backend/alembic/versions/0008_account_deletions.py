"""Add account deletion markers and receipts that survive user removal."""

from alembic import op

revision = "0008_account_deletions"
down_revision = "0007_invoice_deletions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add the account deletion marker and receipt table."""
    op.execute("ALTER TABLE users ADD COLUMN deleting_at timestamptz")

    op.execute("""
        CREATE TABLE account_deletions (
            id uuid PRIMARY KEY,
            user_id uuid NOT NULL UNIQUE,
            receipt_hash bytea NOT NULL,
            requested_at timestamptz NOT NULL DEFAULT now(),
            receipt_expires_at timestamptz NOT NULL,
            completed_at timestamptz
        )
    """)


def downgrade() -> None:
    """Remove account deletion tracking."""
    op.drop_table("account_deletions")
    op.execute("ALTER TABLE users DROP COLUMN deleting_at")