"""Index business invoice identities inside each workspace."""

from alembic import op

revision = "0002_invoice_identity"
down_revision = "0001_core"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add the searchable identity used by the validation service."""
    op.execute(
        """
        ALTER TABLE invoices
          ADD COLUMN supplier_gstin_normalized varchar(15),
          ADD COLUMN invoice_no_normalized varchar(16),
          ADD COLUMN financial_year_start integer,
          ADD CONSTRAINT invoice_identity_complete CHECK (
            num_nonnulls(supplier_gstin_normalized,invoice_no_normalized,
                         financial_year_start) IN (0,3)
          )
        """
    )
    op.execute(
        """
        CREATE INDEX invoices_business_identity ON invoices (
          workspace_id,supplier_gstin_normalized,financial_year_start,invoice_no_normalized
        ) WHERE deleting_at IS NULL AND supplier_gstin_normalized IS NOT NULL
        """
    )


def downgrade() -> None:
    """Remove the business identity index and columns."""
    op.execute("DROP INDEX invoices_business_identity")
    op.execute(
        """
        ALTER TABLE invoices
          DROP CONSTRAINT invoice_identity_complete,
          DROP COLUMN financial_year_start,
          DROP COLUMN invoice_no_normalized,
          DROP COLUMN supplier_gstin_normalized
        """
    )