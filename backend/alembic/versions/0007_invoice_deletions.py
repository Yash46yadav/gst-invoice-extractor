"""Store invoice deletion requests until storage and database cleanup finish."""

from alembic import op

revision = "0007_invoice_deletions"
down_revision = "0006_workspace_export_settings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create deletion receipts that can outlive the deleted invoice."""
    op.execute("""
        CREATE TABLE invoice_deletions (
            id uuid PRIMARY KEY,
            workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            invoice_id uuid NOT NULL,
            receipt_hash bytea NOT NULL,
            receipt_expires_at timestamptz NOT NULL,
            completed_at timestamptz,
            UNIQUE (workspace_id, invoice_id)
        )
    """)


def downgrade() -> None:
    """Remove invoice deletion receipts."""
    op.drop_table("invoice_deletions")