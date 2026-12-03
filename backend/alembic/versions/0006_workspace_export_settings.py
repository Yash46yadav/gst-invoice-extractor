"""Store Tally ledger mappings for each workspace."""

from alembic import op

revision = "0006_workspace_export_settings"
down_revision = "0005_approved_revision"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create one export-settings record per workspace."""
    op.execute(
        """
        CREATE TABLE workspace_export_settings (
            workspace_id uuid PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
            settings jsonb NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )


def downgrade() -> None:
    """Remove workspace export settings."""
    op.drop_table("workspace_export_settings")