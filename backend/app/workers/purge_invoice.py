"""Purge one hidden invoice and its stored source object."""

import argparse
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy.exc import SQLAlchemyError

from backend.app.config import settings
from backend.app.models.db import engine, execute
from backend.app.services.storage import storage


def delete_source(key: str) -> None:
    """Remove the exact source key, including versions if present."""
    client = storage()
    bucket = settings().s3_bucket
    versioning = client.get_bucket_versioning(Bucket=bucket).get("Status")

    if versioning not in {"Enabled", "Suspended"}:
        client.delete_object(Bucket=bucket, Key=key)
        return

    versions = []
    paginator = client.get_paginator("list_object_versions")
    for page in paginator.paginate(Bucket=bucket, Prefix=key):
        for item in page.get("Versions", []) + page.get("DeleteMarkers", []):
            if item["Key"] == key:
                versions.append(item["VersionId"])

    for version in versions:
        client.delete_object(Bucket=bucket, Key=key, VersionId=version)


def purge_invoice(deletion_id: UUID) -> str:
    """Complete a purge or leave its receipt pending while a worker holds a lease."""
    with engine.begin() as conn:
        receipt = execute(
            conn,
            """
            SELECT workspace_id,invoice_id,completed_at
            FROM invoice_deletions WHERE id=:id FOR UPDATE
            """,
            id=deletion_id,
        ).mappings().first()

        if receipt is None:
            return "not_found"
        if receipt["completed_at"] is not None:
            return "complete"

        scope = {"w": receipt["workspace_id"], "i": receipt["invoice_id"]}
        active = execute(
            conn,
            """
            SELECT status='processing' AND coalesce(lease_until>now(), false)
            FROM jobs WHERE workspace_id=:w AND invoice_id=:i FOR UPDATE
            """,
            **scope,
        ).scalar_one_or_none()
        if active:
            return "pending_worker"

        source = execute(
            conn,
            """
            SELECT source_key FROM invoices
            WHERE workspace_id=:w AND id=:i AND deleting_at IS NOT NULL
            FOR UPDATE
            """,
            **scope,
        ).scalar_one_or_none()
        if source is None:
            return "pending_source"

        delete_source(source)
        execute(
            conn,
            "DELETE FROM invoices WHERE workspace_id=:w AND id=:i",
            **scope,
        )
        execute(
            conn,
            "UPDATE invoice_deletions SET completed_at=now() WHERE id=:id",
            id=deletion_id,
        )

    return "complete"


def main() -> int:
    """Run one purge without printing object keys or provider errors."""
    parser = argparse.ArgumentParser()
    parser.add_argument("deletion_id", type=UUID)
    args = parser.parse_args()

    try:
        state = purge_invoice(args.deletion_id)
    except (BotoCoreError, ClientError, SQLAlchemyError, OSError):
        print("Purge failed. Check storage and database availability, then retry.")
        return 1

    print(state)
    return 0 if state == "complete" else 1


if __name__ == "__main__":
    raise SystemExit(main())