"""Store editable review revisions."""
from alembic import op
revision = "0004_review_revisions"
down_revision = "0003_extraction"
branch_labels = None
depends_on = None
def upgrade() -> None:
    op.execute("""CREATE TABLE invoice_revisions (workspace_id uuid NOT NULL, invoice_id uuid NOT NULL, revision integer NOT NULL, document jsonb NOT NULL, findings jsonb NOT NULL, rules_version text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY(workspace_id,invoice_id,revision), FOREIGN KEY(workspace_id,invoice_id) REFERENCES invoices(workspace_id,id) ON DELETE CASCADE)""")
def downgrade() -> None:
    op.execute("DROP TABLE invoice_revisions")
