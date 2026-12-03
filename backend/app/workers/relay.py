"""Dispatch due jobs, recover abandoned scans and clean staged objects."""

import time
from uuid import uuid4

from botocore.exceptions import BotoCoreError, ClientError
from kombu.exceptions import OperationalError as BrokerError
from sqlalchemy.exc import SQLAlchemyError

from backend.app.config import settings
from backend.app.models.db import engine, execute
from backend.app.services.storage import storage
from backend.app.workers.tasks import MAX_ATTEMPTS, scan


def recover() -> None:
    """Recover expired leases and bound repeated worker crashes."""
    with engine.begin() as conn:
        rows = execute(
            conn, """SELECT id,workspace_id,attempt_count FROM jobs WHERE status='processing'
                     AND stage='scan' AND lease_until<now() ORDER BY lease_until LIMIT 20
                     FOR UPDATE SKIP LOCKED""",
        ).mappings().all()
        for row in rows:
            args = {"w": row["workspace_id"], "j": row["id"]}
            exhausted = row["attempt_count"] >= MAX_ATTEMPTS
            execute(
                conn, """UPDATE jobs SET status=:status,failure_code=:code,lease_token=NULL,
                         lease_until=NULL,next_attempt_at=now(),updated_at=now()
                         WHERE workspace_id=:w AND id=:j""",
                **args, status="failed" if exhausted else "queued",
                code="SCAN_UNAVAILABLE" if exhausted else None,
            )
            if exhausted:
                execute(conn, """INSERT INTO dead_letters(workspace_id,job_id,reason_code,attempts)
                                 VALUES (:w,:j,'SCAN_UNAVAILABLE',:n)""",
                        **args, n=row["attempt_count"])
                execute(conn, "DELETE FROM outbox WHERE workspace_id=:w AND job_id=:j", **args)
            else:
                execute(conn, """UPDATE outbox SET available_at=now(),published_at=NULL
                                 WHERE workspace_id=:w AND job_id=:j""", **args)


def publish_one() -> bool:
    """Publish one DB-backed message. Redelivery remains safe after broker loss."""
    with engine.begin() as conn:
        row = execute(
            conn, """SELECT o.workspace_id,o.job_id FROM outbox o JOIN jobs j
                     ON j.workspace_id=o.workspace_id AND j.id=o.job_id
                     WHERE o.available_at<=now() AND j.status='queued' AND j.stage='scan'
                     AND j.next_attempt_at<=now() ORDER BY o.available_at LIMIT 1
                     FOR UPDATE OF o SKIP LOCKED""",
        ).mappings().first()
        if not row:
            return False
        scan.apply_async(args=[str(row["workspace_id"]), str(row["job_id"])],
                         task_id=str(uuid4()), retry=False)
        execute(conn, """UPDATE outbox SET published_at=now(),available_at=now()+interval '60 seconds'
                         WHERE workspace_id=:w AND job_id=:j""",
                w=row["workspace_id"], j=row["job_id"])
        return True


def clean_one() -> None:
    """Remove an abandoned private object after its grace period."""
    with engine.begin() as conn:
        key = execute(
            conn, """SELECT object_key FROM staged_objects
                     WHERE created_at<now()-interval '1 hour'
                     ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED""",
        ).scalar()
        if key:
            storage().delete_object(Bucket=settings().s3_bucket, Key=key)
            execute(conn, "DELETE FROM staged_objects WHERE object_key=:key", key=key)


def main() -> None:
    """Run the relay until interrupted."""
    while True:
        try:
            recover()
            clean_one()
            if not publish_one():
                time.sleep(1)
        except (OSError, SQLAlchemyError, BotoCoreError, ClientError, BrokerError):
            print('{"event":"relay_dependency_unavailable"}', flush=True)
            time.sleep(5)


if __name__ == "__main__":
    main()