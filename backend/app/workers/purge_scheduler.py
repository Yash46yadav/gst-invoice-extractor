"""Run pending account and invoice purges with durable retry timing."""

import json
import logging
from time import sleep
from typing import Literal
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError

from backend.app.models.db import engine, execute
from backend.app.workers.purge_account import purge_account
from backend.app.workers.purge_invoice import purge_invoice

Kind = Literal["invoice", "account"]
TABLES = {
    "invoice": "invoice_deletions",
    "account": "account_deletions",
}
PURGERS = {
    "invoice": purge_invoice,
    "account": purge_account,
}

LOG = logging.getLogger(__name__)
POLL_SECONDS = 5
CLAIM_SECONDS = 300
WORKER_RETRY_SECONDS = 30


def claim(kind: Kind) -> tuple[UUID, int] | None:
    """Claim one due receipt and leave a retry time in case the process exits."""
    table = TABLES[kind]

    with engine.begin() as conn:
        row = execute(
            conn,
            f"""
            WITH due AS (
                SELECT id FROM {table}
                WHERE completed_at IS NULL AND next_attempt_at <= now()
                ORDER BY next_attempt_at,id
                LIMIT 1 FOR UPDATE SKIP LOCKED
            )
            UPDATE {table} AS receipt
            SET attempts=receipt.attempts+1,
                next_attempt_at=now()+make_interval(secs=>:claim_seconds)
            FROM due
            WHERE receipt.id=due.id
            RETURNING receipt.id,receipt.attempts
            """,
            claim_seconds=CLAIM_SECONDS,
        ).one_or_none()

    return (row[0], row[1]) if row is not None else None


def reschedule(kind: Kind, deletion_id: UUID, attempt: int, seconds: int) -> None:
    """Update retry timing while the claimed attempt is still current."""
    table = TABLES[kind]
    with engine.begin() as conn:
        execute(
            conn,
            f"""
            UPDATE {table}
            SET next_attempt_at=now()+make_interval(secs=>:seconds)
            WHERE id=:id AND attempts=:attempt AND completed_at IS NULL
            """,
            id=deletion_id,
            attempt=attempt,
            seconds=seconds,
        )


def retry_delay(attempt: int) -> int:
    """Back off from 30 seconds to a maximum of 15 minutes."""
    return min(900, 30 * 2 ** max(0, min(attempt - 1, 5)))


def process_one(kind: Kind) -> None:
    """Run one available purge and schedule a retry when needed."""
    item = claim(kind)
    if item is None:
        return
    deletion_id, attempt = item

    fields = {"kind": kind, "deletion_id": str(deletion_id), "attempt": attempt}
    try:
        state = PURGERS[kind](deletion_id)
    except Exception as exc:
        LOG.warning(json.dumps({
            "event": "purge_failed",
            "exception_type": type(exc).__name__,
            **fields,
        }))
        reschedule(kind, deletion_id, attempt, retry_delay(attempt))
        return

    LOG.info(json.dumps({"event": "purge_result", "state": state, **fields}))
    if state == "pending_worker":
        reschedule(kind, deletion_id, attempt, WORKER_RETRY_SECONDS)
    elif state not in {"complete", "not_found"}:
        reschedule(kind, deletion_id, attempt, retry_delay(attempt))


def main() -> None:
    """Poll for pending purges until stopped."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    LOG.info("Purge scheduler started.")

    try:
        while True:
            try:
                process_one("invoice")
                process_one("account")
            except SQLAlchemyError as exc:
                LOG.warning(json.dumps({
                    "event": "purge_scheduler_database_unavailable",
                    "exception_type": type(exc).__name__,
                }))
            sleep(POLL_SECONDS)
    except KeyboardInterrupt:
        LOG.info("Purge scheduler stopped.")


if __name__ == "__main__":
    main()