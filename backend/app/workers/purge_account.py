"""Purge a disabled account and the data in its owned workspaces."""

import argparse
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy.exc import SQLAlchemyError

from backend.app.models.db import engine, execute
from backend.app.workers.purge_invoice import delete_source


def purge_account(deletion_id: UUID) -> str:
    """Delete owned workspaces one at a time, then remove the disabled user."""
    while True:
        with engine.begin() as conn:
            receipt = execute(
                conn,
                """
                SELECT user_id,completed_at
                FROM account_deletions WHERE id=:id FOR UPDATE
                """,
                id=deletion_id,
            ).mappings().first()
            if receipt is None:
                return "not_found"
            if receipt["completed_at"] is not None:
                return "complete"

            user_id = receipt["user_id"]
            disabled = execute(
                conn,
                """
                SELECT id FROM users
                WHERE id=:user AND deleting_at IS NOT NULL
                FOR UPDATE
                """,
                user=user_id,
            ).scalar_one_or_none()
            if disabled is None:
                return "pending_account"

            workspace = execute(
                conn,
                """
                SELECT w.id,w.deleting_at FROM memberships m
                JOIN workspaces w ON w.id=m.workspace_id
                WHERE m.user_id=:user AND m.role='owner'
                ORDER BY w.id LIMIT 1
                """,
                user=user_id,
            ).mappings().first()

            if workspace is None:
                execute(conn, "DELETE FROM users WHERE id=:user", user=user_id)
                execute(
                    conn,
                    """
                    UPDATE account_deletions SET completed_at=now()
                    WHERE id=:id
                    """,
                    id=deletion_id,
                )
                return "complete"

            if workspace["deleting_at"] is None:
                return "pending_workspace"

            workspace_id = workspace["id"]
            leases = execute(
                conn,
                """
                SELECT status='processing'
                    AND coalesce(lease_until>clock_timestamp(),false) AS active
                FROM jobs WHERE workspace_id=:workspace
                ORDER BY id FOR UPDATE
                """,
                workspace=workspace_id,
            ).scalars().all()
            if any(leases):
                return "pending_worker"

            sources = execute(
                conn,
                """
                SELECT source_key FROM invoices
                WHERE workspace_id=:workspace ORDER BY id FOR UPDATE
                """,
                workspace=workspace_id,
            ).scalars().all()
            staged = execute(
                conn,
                """
                SELECT object_key FROM staged_objects
                WHERE object_key LIKE :prefix ORDER BY object_key FOR UPDATE
                """,
                prefix=f"quarantine/{workspace_id}/%",
            ).scalars().all()

            for key in dict.fromkeys([*sources, *staged]):
                delete_source(key)
            for key in staged:
                execute(
                    conn, "DELETE FROM staged_objects WHERE object_key=:key", key=key
                )
            execute(
                conn,
                "DELETE FROM workspaces WHERE id=:workspace",
                workspace=workspace_id,
            )


def main() -> int:
    """Run the account purge without printing object keys or provider errors."""
    parser = argparse.ArgumentParser()
    parser.add_argument("deletion_id", type=UUID)
    args = parser.parse_args()

    try:
        state = purge_account(args.deletion_id)
    except (BotoCoreError, ClientError, SQLAlchemyError, OSError):
        print("Account purge failed. Check storage and database availability, then retry.")
        return 1

    print(state)
    return 0 if state == "complete" else 1


if __name__ == "__main__":
    raise SystemExit(main())