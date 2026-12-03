"""Private storage and bounded source-file checks."""

import hashlib
from functools import lru_cache
from pathlib import PurePath
from typing import Any, BinaryIO
from uuid import UUID, uuid4

import boto3
from botocore.config import Config

from backend.app.config import settings
from backend.app.models.db import audit, engine, execute
from backend.app.services.auth import membership
from backend.app.services.common import Problem

MAX_FILE = 10_000_000
FORMATS = {
    ".pdf": ("application/pdf", b"%PDF-"),
    ".png": ("image/png", b"\x89PNG\r\n\x1a\n"),
    ".jpg": ("image/jpeg", b"\xff\xd8\xff"),
    ".jpeg": ("image/jpeg", b"\xff\xd8\xff"),
}


@lru_cache
def storage() -> Any:
    """Create the local S3-compatible client."""
    cfg = settings()
    return boto3.client(
        "s3", endpoint_url=cfg.s3_endpoint, aws_access_key_id=cfg.s3_access_key,
        aws_secret_access_key=cfg.s3_secret_key.get_secret_value(), region_name="us-east-1",
        config=Config(signature_version="s3v4", connect_timeout=3, read_timeout=10,
                      retries={"total_max_attempts": 2}, s3={"addressing_style": "path"}),
    )


def inspect_file(stream: BinaryIO, name: str, mime: str) -> tuple[int, bytes]:
    """Check file identity and calculate a workspace deduplication hash."""
    expected = FORMATS.get(PurePath(name).suffix.lower())
    head = stream.read(16)
    stream.seek(0)
    if not expected or mime != expected[0] or not head.startswith(expected[1]):
        raise Problem(415, "UNSUPPORTED_FILE", "Upload a PDF, JPG or PNG matching its file type.")
    sha = hashlib.sha256()
    size = 0
    while chunk := stream.read(128 * 1024):
        size += len(chunk)
        if size > MAX_FILE:
            raise Problem(413, "FILE_TOO_LARGE", "Each file must be 10 MB or smaller.")
        sha.update(chunk)
    stream.seek(0)
    return size, sha.digest()


def accept_file(
    workspace: UUID, user: UUID, rid: UUID, stream: BinaryIO, name: str, mime: str,
) -> dict:
    """Persist one source and its job with recoverable staging."""
    size, sha = inspect_file(stream, name, mime)
    key = f"quarantine/{workspace}/{uuid4()}"
    with engine.begin() as conn:
        membership(conn, workspace, user)
        execute(conn, "INSERT INTO staged_objects(object_key) VALUES (:key)", key=key)

    with engine.begin() as conn:
        membership(conn, workspace, user)
        execute(conn, "SELECT object_key FROM staged_objects WHERE object_key=:key FOR UPDATE",
                key=key).scalar_one()
        invoice = execute(
            conn,
            """INSERT INTO invoices(workspace_id,uploader_id,file_sha256,media_type,
               byte_size,source_key) VALUES (:w,:u,:sha,:mime,:size,:key)
               ON CONFLICT(workspace_id,file_sha256) DO NOTHING RETURNING id""",
            w=workspace, u=user, sha=sha, mime=mime, size=size, key=key,
        ).scalar()
        if invoice is None:
            row = execute(
                conn, """SELECT i.id AS invoice_id,j.id AS job_id FROM invoices i JOIN jobs j
                         ON j.workspace_id=i.workspace_id AND j.invoice_id=i.id
                         WHERE i.workspace_id=:w AND i.file_sha256=:sha AND i.deleting_at IS NULL""",
                w=workspace, sha=sha,
            ).mappings().first()
            if not row:
                raise Problem(409, "DELETE_PENDING", "An earlier copy is being deleted. Retry later.")
            execute(conn, "DELETE FROM staged_objects WHERE object_key=:key", key=key)
            return {"outcome": "duplicate", **row}
        storage().put_object(Bucket=settings().s3_bucket, Key=key, Body=stream,
                             ContentLength=size, ContentType="application/octet-stream")
        job = execute(conn, """INSERT INTO jobs(workspace_id,invoice_id) VALUES (:w,:i)
                               RETURNING id""", w=workspace, i=invoice).scalar_one()
        execute(conn, "INSERT INTO outbox(workspace_id,job_id) VALUES (:w,:j)", w=workspace, j=job)
        execute(conn, "DELETE FROM staged_objects WHERE object_key=:key", key=key)
        audit(conn, "upload", rid, user, workspace, invoice)
        return {"outcome": "accepted", "invoice_id": invoice, "job_id": job, "status": "queued"}