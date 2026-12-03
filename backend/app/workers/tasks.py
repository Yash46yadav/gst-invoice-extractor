"""Celery quarantine scanner with PostgreSQL-backed leases."""

import random
import socket
import struct
from contextlib import closing
from uuid import UUID, uuid4

from botocore.exceptions import BotoCoreError, ClientError
from celery import Celery

from backend.app.config import settings
from backend.app.models.db import engine, execute
from backend.app.services.storage import MAX_FILE, storage

cfg = settings()
celery_app = Celery("gst", broker=cfg.redis_url)
celery_app.conf.update(
    task_ignore_result=True, task_acks_late=True, task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1, task_serializer="json", accept_content=["json"],
    broker_connection_retry_on_startup=True,
)

MAX_ATTEMPTS = 4


def scan_object(key: str) -> bool:
    """Stream an object into ClamAV and require an explicit clean verdict."""
    response = storage().get_object(Bucket=cfg.s3_bucket, Key=key)
    with closing(response["Body"]) as body:
        with socket.create_connection((cfg.clam_host, cfg.clam_port), timeout=8) as sock:
            sock.settimeout(30)
            sock.sendall(b"zINSTREAM\0")
            total = 0
            while chunk := body.read(64 * 1024):
                total += len(chunk)
                if total > MAX_FILE:
                    raise OSError("size")
                sock.sendall(struct.pack("!I", len(chunk)) + chunk)
            sock.sendall(struct.pack("!I", 0))
            answer = bytearray()
            while b"\0" not in answer and len(answer) < 4096:
                chunk = sock.recv(512)
                if not chunk:
                    break
                answer.extend(chunk)
    if bytes(answer) == b"stream: OK\0":
        return True
    if bytes(answer).startswith(b"stream: ") and bytes(answer).endswith(b" FOUND\0"):
        return False
    raise OSError("scanner verdict unavailable")


@celery_app.task(name="gst.scan")
def scan(workspace_id: str, job_id: str) -> None:
    """Claim, scan and finish a quarantine job idempotently."""
    workspace, job, lease = UUID(workspace_id), UUID(job_id), uuid4()
    with engine.begin() as conn:
        row = execute(
            conn,
            """UPDATE jobs j SET status='processing',lease_token=:lease,
               lease_until=now()+interval '3 minutes',attempt_count=attempt_count+1,
               updated_at=now() FROM invoices i WHERE j.workspace_id=:w AND j.id=:j
               AND j.invoice_id=i.id AND i.workspace_id=j.workspace_id AND i.deleting_at IS NULL
               AND j.stage='scan' AND j.status='queued' AND j.next_attempt_at<=now()
               RETURNING j.attempt_count,i.source_key""",
            lease=lease, w=workspace, j=job,
        ).mappings().first()
    if not row:
        return

    attempt = row["attempt_count"]
    code = None
    try:
        if not scan_object(row["source_key"]):
            code = "UNSAFE_FILE"
    except (OSError, BotoCoreError, ClientError):
        code = "SCAN_UNAVAILABLE"

    retrying = code == "SCAN_UNAVAILABLE" and attempt < MAX_ATTEMPTS
    status = "queued" if code is None or retrying else "failed"
    stage = "awaiting_extraction" if code is None else "scan"
    delay = min(120, 5 * 2 ** min(attempt, 5)) + random.randint(0, 5) if retrying else 0
    with engine.begin() as conn:
        updated = execute(
            conn,
            """UPDATE jobs SET status=:status,stage=:stage,lease_token=NULL,lease_until=NULL,
               updated_at=now(),next_attempt_at=now()+make_interval(secs=>:delay),
               failure_code=:code WHERE workspace_id=:w AND id=:j AND lease_token=:lease
               RETURNING id""",
            status=status, stage=stage, delay=delay, code=code if status == "failed" else None,
            w=workspace, j=job, lease=lease,
        ).scalar()
        if not updated:
            return
        if retrying:
            execute(conn, """UPDATE outbox SET available_at=now()+make_interval(secs=>:delay),
                             published_at=NULL WHERE workspace_id=:w AND job_id=:j""",
                    delay=delay, w=workspace, j=job)
        else:
            execute(conn, "DELETE FROM outbox WHERE workspace_id=:w AND job_id=:j",
                    w=workspace, j=job)
        if status == "failed":
            execute(conn, """INSERT INTO dead_letters(workspace_id,job_id,reason_code,attempts)
                             VALUES (:w,:j,:code,:n)""", w=workspace, j=job, code=code, n=attempt)