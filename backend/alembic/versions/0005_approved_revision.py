"""Record the exact invoice revision approved by a reviewer."""

from alembic import op

revision = "0005_approved_revision"
down_revision = "0004_review_revisions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add nullable approval metadata without guessing historic revisions."""
    op.execute(
        """
        ALTER TABLE jobs
            ADD COLUMN approved_revision integer,
            ADD CONSTRAINT jobs_approved_revision_check CHECK (
                approved_revision IS NULL
                OR (approved_revision >= 0 AND status = 'approved')
            )
        """
    )


def downgrade() -> None:
    """Remove the approval revision marker."""
    op.execute(
        """
        ALTER TABLE jobs
            DROP CONSTRAINT jobs_approved_revision_check,
            DROP COLUMN approved_revision
        """
    )