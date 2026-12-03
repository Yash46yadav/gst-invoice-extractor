"""Store immutable initial extraction results and extraction attempts."""

from alembic import op

revision = "0003_extraction"
down_revision = "0002_invoice_identity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add one extraction result per invoice."""
    op.execute("ALTER TABLE jobs ADD COLUMN extraction_attempts integer NOT NULL DEFAULT 0")
    op.execute("""
        CREATE TABLE extraction_results (
            workspace_id uuid NOT NULL,
            invoice_id uuid NOT NULL,
            document jsonb NOT NULL,
            findings jsonb NOT NULL,
            pages jsonb NOT NULL,
            reason text NOT NULL,
            model_version text NOT NULL,
            rules_version text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY(workspace_id,invoice_id),
            FOREIGN KEY(workspace_id,invoice_id)
              REFERENCES invoices(workspace_id,id) ON DELETE CASCADE
        )
    """)


def downgrade() -> None:
    """Remove Phase 4 result storage."""
    op.execute("DROP TABLE extraction_results")
    op.execute("ALTER TABLE jobs DROP COLUMN extraction_attempts")