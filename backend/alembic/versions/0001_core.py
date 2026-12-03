"""Initial workspace, authentication, upload and dispatch tables."""

from alembic import op

revision = "0001_core"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the backend core schema."""
    statements = [
        """
        CREATE TABLE users (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            email text NOT NULL UNIQUE,
            password_hash text NOT NULL,
            email_verified_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """,
        """
        CREATE TABLE workspaces (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            name text NOT NULL,
            deleting_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """,
        """
        CREATE TABLE memberships (
            workspace_id uuid REFERENCES workspaces ON DELETE CASCADE,
            user_id uuid REFERENCES users ON DELETE CASCADE,
            role text NOT NULL CHECK (role IN ('owner','member')),
            PRIMARY KEY (workspace_id,user_id)
        )
        """,
        "CREATE INDEX membership_user ON memberships(user_id)",
        "CREATE UNIQUE INDEX one_owner ON memberships(workspace_id) WHERE role='owner'",
        """
        CREATE TABLE session_families (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
            expires_at timestamptz NOT NULL DEFAULT now() + interval '14 days',
            revoked_at timestamptz
        )
        """,
        "CREATE INDEX family_user ON session_families(user_id)",
        """
        CREATE TABLE refresh_sessions (
            token_hash bytea PRIMARY KEY,
            family_id uuid NOT NULL REFERENCES session_families ON DELETE CASCADE,
            consumed_at timestamptz
        )
        """,
        "CREATE INDEX refresh_family ON refresh_sessions(family_id)",
        """
        CREATE TABLE email_challenges (
            user_id uuid PRIMARY KEY REFERENCES users ON DELETE CASCADE,
            code_hash bytea NOT NULL,
            attempts integer NOT NULL DEFAULT 0,
            expires_at timestamptz NOT NULL
        )
        """,
        """
        CREATE TABLE invites (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            workspace_id uuid NOT NULL REFERENCES workspaces ON DELETE CASCADE,
            email text NOT NULL,
            token_hash bytea NOT NULL UNIQUE,
            expires_at timestamptz NOT NULL,
            used_at timestamptz
        )
        """,
        "CREATE INDEX invite_email ON invites(workspace_id,email)",
        """
        CREATE TABLE invoices (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            workspace_id uuid NOT NULL REFERENCES workspaces ON DELETE CASCADE,
            uploader_id uuid REFERENCES users ON DELETE SET NULL,
            file_sha256 bytea NOT NULL,
            media_type text NOT NULL,
            byte_size integer NOT NULL CHECK (byte_size BETWEEN 1 AND 10000000),
            source_key text NOT NULL UNIQUE,
            deleting_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (workspace_id,file_sha256),
            UNIQUE (workspace_id,id)
        )
        """,
        "CREATE INDEX invoices_page ON invoices(workspace_id,created_at,id)",
        """
        CREATE TABLE jobs (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            workspace_id uuid NOT NULL,
            invoice_id uuid NOT NULL,
            status text NOT NULL DEFAULT 'queued' CHECK
              (status IN ('queued','processing','needs_review','approved','failed')),
            stage text NOT NULL DEFAULT 'scan' CHECK
              (stage IN ('scan','awaiting_extraction')),
            attempt_count integer NOT NULL DEFAULT 0,
            lease_token uuid,
            lease_until timestamptz,
            next_attempt_at timestamptz NOT NULL DEFAULT now(),
            failure_code text,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            FOREIGN KEY (workspace_id,invoice_id)
              REFERENCES invoices(workspace_id,id) ON DELETE CASCADE,
            UNIQUE (workspace_id,invoice_id),
            UNIQUE (workspace_id,id)
        )
        """,
        "CREATE INDEX jobs_due ON jobs(stage,status,next_attempt_at)",
        "CREATE INDEX jobs_leases ON jobs(lease_until) WHERE status='processing'",
        """
        CREATE TABLE outbox (
            job_id uuid PRIMARY KEY,
            workspace_id uuid NOT NULL,
            available_at timestamptz NOT NULL DEFAULT now(),
            published_at timestamptz,
            FOREIGN KEY (workspace_id,job_id)
              REFERENCES jobs(workspace_id,id) ON DELETE CASCADE
        )
        """,
        "CREATE INDEX outbox_due ON outbox(available_at)",
        """
        CREATE TABLE dead_letters (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            workspace_id uuid NOT NULL,
            job_id uuid NOT NULL,
            reason_code text NOT NULL,
            attempts integer NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            FOREIGN KEY (workspace_id,job_id)
              REFERENCES jobs(workspace_id,id) ON DELETE CASCADE
        )
        """,
        """
        CREATE TABLE staged_objects (
            object_key text PRIMARY KEY,
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """,
        "CREATE INDEX staged_age ON staged_objects(created_at)",
        """
        CREATE TABLE audit_events (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            workspace_id uuid REFERENCES workspaces ON DELETE CASCADE,
            actor_id uuid REFERENCES users ON DELETE SET NULL,
            action text NOT NULL,
            target_id uuid,
            request_id uuid NOT NULL,
            occurred_at timestamptz NOT NULL DEFAULT now()
        )
        """,
        "CREATE INDEX audit_workspace ON audit_events(workspace_id,occurred_at)",
    ]
    for statement in statements:
        op.execute(statement)


def downgrade() -> None:
    """Remove the initial schema in dependency order."""
    for table in (
        "audit_events", "staged_objects", "dead_letters", "outbox", "jobs",
        "invoices", "invites", "email_challenges", "refresh_sessions",
        "session_families", "memberships", "workspaces", "users",
    ):
        op.drop_table(table)