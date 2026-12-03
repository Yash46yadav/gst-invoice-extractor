"""Request owner-authorized invoice deletion and check deletion receipts."""

from hashlib import sha256
from secrets import token_urlsafe
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, Request

from backend.app.models.db import audit, engine, execute
from backend.app.schemas.core import Principal
from backend.app.services.auth import membership, principal
from backend.app.services.common import missing

router = APIRouter(prefix="/api/v1")


@router.delete("/workspaces/{workspace_id}/invoices/{invoice_id}", status_code=202)
def delete_invoice(
    workspace_id: UUID,
    invoice_id: UUID,
    request: Request,
    user: Annotated[Principal, Depends(principal)],
) -> dict:
    """Hide an invoice and issue a receipt for its pending purge."""
    deletion_id = uuid4()
    token = token_urlsafe(32)

    with engine.begin() as conn:
        membership(conn, workspace_id, user.user_id, owner=True)
        job_id = execute(
            conn,
            """
            SELECT j.id
            FROM jobs j JOIN invoices i
              ON i.workspace_id=j.workspace_id AND i.id=j.invoice_id
            WHERE j.workspace_id=:w AND j.invoice_id=:i AND i.deleting_at IS NULL
            FOR UPDATE OF j
            """,
            w=workspace_id, i=invoice_id,
        ).scalar_one_or_none()
        if job_id is None:
            raise missing()

        hidden = execute(
            conn,
            """
            UPDATE invoices SET deleting_at=now()
            WHERE workspace_id=:w AND id=:i AND deleting_at IS NULL
            RETURNING id
            """,
            w=workspace_id, i=invoice_id,
        ).scalar_one_or_none()
        if hidden is None:
            raise missing()

        execute(
            conn,
            """
            INSERT INTO invoice_deletions(
                id,workspace_id,invoice_id,receipt_hash,receipt_expires_at
            ) VALUES (:id,:w,:i,:digest,now()+interval '24 hours')
            """,
            id=deletion_id, w=workspace_id, i=invoice_id,
            digest=sha256(token.encode()).digest(),
        )
        audit(conn, "delete", request.state.rid, user.user_id, workspace_id, invoice_id)

    return {"deletion_id": deletion_id, "receipt_token": token}


@router.get("/deletions/{deletion_id}")
def deletion_status(
    deletion_id: UUID,
    authorization: Annotated[str | None, Header()] = None,
) -> dict:
    """Return the state of an invoice or account purge to its receipt holder."""
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not 1 <= len(token) <= 128:
        raise missing()

    with engine.connect() as conn:
        row = execute(
            conn,
            """
            SELECT completed_at FROM invoice_deletions
            WHERE id=:id AND receipt_hash=:digest AND receipt_expires_at>now()
            UNION ALL
            SELECT completed_at FROM account_deletions
            WHERE id=:id AND receipt_hash=:digest AND receipt_expires_at>now()
            """,
            id=deletion_id, digest=sha256(token.encode()).digest(),
        ).mappings().first()

    if row is None:
        raise missing()
    return {"state": "complete" if row["completed_at"] else "pending"}