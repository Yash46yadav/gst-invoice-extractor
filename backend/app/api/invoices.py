"""Workspace-scoped uploads, review, invoice exports, and job polling."""

import json
from dataclasses import asdict
from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Body, Depends, File, Query, Request, Response, UploadFile
from sqlalchemy.engine import Connection

from backend.app.models.db import audit, engine, execute
from backend.app.schemas.core import Principal
from backend.app.services.auth import membership, principal
from backend.app.services.common import Problem, limit, missing
from backend.app.services.csv_export import invoice_csv
from backend.app.services.storage import accept_file
from backend.app.services.tally_export import (
    COMPONENTS,
    TallyExportError,
    TallyLedgers,
    purchase_voucher_xml,
)
from backend.app.services.validation import validate_for_invoice

router = APIRouter(prefix="/api/v1/workspaces/{workspace_id}")
STATUSES = "^(queued|processing|needs_review|approved|failed)$"

MESSAGES = {
    "MULTIPLE_INVOICES": "This file contains different invoice numbers. Upload each invoice separately.",
    "INVOICE_IDENTITY_UNCONFIRMED": "The pages could not be confirmed as one invoice. Upload each invoice separately with a readable invoice number.",
    "UNSAFE_FILE": "This file failed the safety scan.",
    "SCAN_UNAVAILABLE": "The safety scan could not finish. Retry later.",
    "CORRUPT_FILE": "This document could not be read. Upload a new copy.",
    "PASSWORD_PROTECTED": "Upload a copy without password protection.",
    "DOCUMENT_LIMIT": "This document exceeds the processing limits.",
    "MODEL_INVALID_OUTPUT": "The model returned an unusable response after retry.",
    "MODEL_TIMEOUT": "Extraction timed out. Retry later.",
    "MODEL_OUT_OF_MEMORY": "The model exceeded available memory. Retry after freeing memory.",
    "MODEL_UNAVAILABLE": "The model service is unavailable. Retry when it is ready.",
    "RENDERER_UNAVAILABLE": "The document renderer is unavailable.",
    "STORAGE_UNAVAILABLE": "Document storage is temporarily unavailable.",
}
RETRYABLE = {
    "SCAN_UNAVAILABLE", "MODEL_INVALID_OUTPUT", "MODEL_TIMEOUT", "MODEL_OUT_OF_MEMORY",
    "MODEL_UNAVAILABLE", "RENDERER_UNAVAILABLE", "STORAGE_UNAVAILABLE",
}


def _review_job(conn: Connection, workspace_id: UUID, invoice_id: UUID) -> dict:
    """Lock the visible invoice's job before reading or changing revisions."""
    row = execute(
        conn,
        """
        SELECT j.status, j.approved_revision
        FROM jobs j
        JOIN invoices i ON i.workspace_id=j.workspace_id AND i.id=j.invoice_id
        WHERE j.workspace_id=:w AND j.invoice_id=:i AND i.deleting_at IS NULL
        FOR UPDATE OF j
        """,
        w=workspace_id, i=invoice_id,
    ).mappings().first()
    if row is None:
        raise missing()
    return dict(row)


def _latest_document(conn: Connection, workspace_id: UUID, invoice_id: UUID) -> dict:
    """Load the latest correction or the original extraction at revision zero."""
    row = execute(
        conn,
        """
        SELECT revision, document FROM invoice_revisions
        WHERE workspace_id=:w AND invoice_id=:i
        ORDER BY revision DESC LIMIT 1
        """,
        w=workspace_id, i=invoice_id,
    ).mappings().first()
    if row is not None:
        return dict(row)

    original = execute(
        conn,
        "SELECT document FROM extraction_results WHERE workspace_id=:w AND invoice_id=:i",
        w=workspace_id, i=invoice_id,
    ).mappings().first()
    if original is None:
        raise missing()
    return {"revision": 0, "document": original["document"]}


def _check_revision(current: int, requested: int) -> None:
    if current != requested:
        raise Problem(409, "REVISION_CONFLICT", "The invoice changed. Reload it and try again.")


def _check_source_identity(conn: Connection, workspace_id: UUID, invoice_id: UUID) -> None:
    """Corrections cannot erase an original mixed-invoice boundary."""
    findings = execute(conn, """
        SELECT findings FROM extraction_results WHERE workspace_id=:w AND invoice_id=:i
    """, w=workspace_id, i=invoice_id).scalar() or []
    if any(f.get("rule_id") == "PAGE_CONFLICT" and f.get("path") == "/invoice_no"
           for f in findings):
        raise Problem(422, "MULTIPLE_INVOICES", MESSAGES["MULTIPLE_INVOICES"])


def _missing_mapping(field: str) -> Problem:
    return Problem(
        422,
        "LEDGER_MAPPING_MISSING",
        "Configure the required Tally mapping before exporting.",
        {"field": field},
    )


def _tally_xml(conn: Connection, workspace_id: UUID, document: dict) -> bytes:
    """Load workspace ledger mappings and generate one Tally voucher."""
    settings = execute(
        conn,
        "SELECT settings FROM workspace_export_settings WHERE workspace_id=:w",
        w=workspace_id,
    ).scalar_one_or_none()
    if settings is None:
        raise _missing_mapping("export_settings")

    gstin = document["seller"]["gstin"]["value"]
    supplier = settings["supplier_ledgers"].get(gstin)
    if not supplier:
        raise _missing_mapping("supplier_ledgers")

    components = {}
    for key in COMPONENTS:
        setting = f"{key}_ledger"
        name = settings.get(setting)
        if name:
            components[key] = name

    try:
        return purchase_voucher_xml(
            document,
            TallyLedgers(
                company=settings["company_name"],
                supplier=supplier,
                purchase=settings["purchase_ledger"],
                components=components,
            ),
        )
    except TallyExportError as exc:
        # The generator checks amounts before requesting component mappings.
        for key in COMPONENTS:
            if str(exc) == f"Enter the {key} ledger.":
                raise _missing_mapping(f"{key}_ledger") from None
        raise Problem(422, "EXPORT_INVALID_DOCUMENT", str(exc)) from None


@router.post("/invoices")
def upload(
    workspace_id: UUID, request: Request, files: list[UploadFile] = File(...),
    user: Principal = Depends(principal),
) -> dict:
    """Accept a batch with one result per input file."""
    with engine.begin() as conn:
        membership(conn, workspace_id, user.user_id)
    limit("upload", str(workspace_id), 30, 60)
    if not 1 <= len(files) <= 10:
        raise Problem(400, "INVALID_REQUEST", "Choose between 1 and 10 files.")

    items = []
    for index, file in enumerate(files):
        try:
            result = accept_file(
                workspace_id, user.user_id, request.state.rid, file.file,
                file.filename or "", file.content_type or "",
            )
        except Problem as exc:
            if exc.status not in (413, 415):
                raise
            result = {"outcome": "rejected", "error": exc.body()}
        items.append({"index": index, **result})
    return {"items": items}


@router.get("/invoices")
def invoices(
    workspace_id: UUID, status: str | None = Query(None, pattern=STATUSES),
    cursor: str | None = Query(None, max_length=100),
    limit: int = Query(30, ge=1, le=100), user: Principal = Depends(principal),
) -> dict:
    """Page newest-first using timestamp and invoice ID."""
    stamp = last = None
    if cursor:
        try:
            date_part, id_part = cursor.split("|", 1)
            stamp, last = datetime.fromisoformat(date_part), UUID(id_part)
            if stamp.tzinfo is None:
                raise ValueError
        except ValueError:
            raise Problem(400, "INVALID_REQUEST", "The pagination cursor is invalid.") from None

    with engine.begin() as conn:
        membership(conn, workspace_id, user.user_id)
        rows = execute(conn, """
            SELECT i.id,j.id AS job_id,j.status,i.created_at FROM invoices i
            JOIN jobs j ON j.workspace_id=i.workspace_id AND j.invoice_id=i.id
            WHERE i.workspace_id=:w AND i.deleting_at IS NULL
              AND (CAST(:status AS text) IS NULL OR j.status=:status)
              AND (CAST(:stamp AS timestamptz) IS NULL OR
                  (i.created_at,i.id)<(:stamp,CAST(:last AS uuid)))
            ORDER BY i.created_at DESC,i.id DESC LIMIT :n
        """, w=workspace_id, status=status, stamp=stamp, last=last, n=limit + 1).mappings().all()

    page = rows[:limit]
    cursor_out = None
    if len(rows) > limit:
        cursor_out = f"{page[-1]['created_at'].isoformat()}|{page[-1]['id']}"
    return {"items": [dict(row) for row in page], "next_cursor": cursor_out}


@router.get("/invoices/{invoice_id}")
def invoice(workspace_id: UUID, invoice_id: UUID, user: Principal = Depends(principal)) -> dict:
    """Return the latest review document and its approval marker."""
    with engine.begin() as conn:
        membership(conn, workspace_id, user.user_id)
        row = execute(conn, """
            SELECT i.id,j.id AS job_id,j.status,j.approved_revision,
              coalesce(v.document,r.document) AS document,
              CASE WHEN r.invoice_id IS NOT NULL THEN 1 END AS revision,
              coalesce(v.findings,r.findings,'[]'::jsonb) AS findings,
              coalesce(r.pages,'[]'::jsonb) AS pages,r.reason AS review_reason,
              r.model_version,r.rules_version,coalesce(v.revision,0) AS base_revision
            FROM invoices i JOIN jobs j ON j.workspace_id=i.workspace_id AND j.invoice_id=i.id
            LEFT JOIN extraction_results r ON r.workspace_id=i.workspace_id AND r.invoice_id=i.id
            LEFT JOIN LATERAL (
                SELECT * FROM invoice_revisions v
                WHERE v.workspace_id=i.workspace_id AND v.invoice_id=i.id
                ORDER BY revision DESC LIMIT 1
            ) v ON true
            WHERE i.workspace_id=:w AND i.id=:i AND i.deleting_at IS NULL
        """, w=workspace_id, i=invoice_id).mappings().first()
        if row is None:
            raise missing()
        return dict(row)


@router.put("/invoices/{invoice_id}/draft")
def draft(
    workspace_id: UUID, invoice_id: UUID, payload: dict = Body(...),
    user: Principal = Depends(principal),
) -> dict:
    """Save a new revision and clear approval when the document changes."""
    document, base = payload.get("document"), payload.get("base_revision")
    if not isinstance(document, dict) or type(base) is not int or base < 0:
        raise Problem(400, "INVALID_REQUEST", "A document and base revision are required.")

    with engine.begin() as conn:
        membership(conn, workspace_id, user.user_id)
        job = _review_job(conn, workspace_id, invoice_id)
        current = _latest_document(conn, workspace_id, invoice_id)
        _check_revision(current["revision"], base)
        report = validate_for_invoice(conn, workspace_id, invoice_id, document)
        revision = base + 1
        findings = [asdict(f) for f in report.findings]
        execute(conn, """
            INSERT INTO invoice_revisions(workspace_id,invoice_id,revision,document,findings,rules_version)
            VALUES (:w,:i,:n,CAST(:d AS jsonb),CAST(:f AS jsonb),:r)
        """, w=workspace_id, i=invoice_id, n=revision, d=json.dumps(document),
            f=json.dumps(findings), r=report.rules_version)
        if job["status"] == "approved":
            execute(conn, """
                UPDATE jobs SET status='needs_review',approved_revision=NULL,updated_at=now()
                WHERE workspace_id=:w AND invoice_id=:i
            """, w=workspace_id, i=invoice_id)

    return {"revision": revision, "document": document, "findings": findings}


@router.post("/invoices/{invoice_id}/approve")
def approve(
    workspace_id: UUID, invoice_id: UUID, request: Request, payload: dict = Body(...),
    user: Principal = Depends(principal),
) -> dict:
    """Approve exactly the latest revision and audit each new approval."""
    base = payload.get("base_revision")
    warning_ids = payload.get("warning_acknowledgments", [])
    if type(base) is not int or base < 0:
        raise Problem(400, "INVALID_REQUEST", "A base revision is required.")
    if not isinstance(warning_ids, list) or not all(isinstance(x, str) for x in warning_ids):
        raise Problem(400, "INVALID_REQUEST", "Warning acknowledgments must be a list of strings.")
    acknowledgments = set(warning_ids)

    with engine.begin() as conn:
        membership(conn, workspace_id, user.user_id)
        job = _review_job(conn, workspace_id, invoice_id)
        if job["status"] not in {"needs_review", "approved"}:
            raise Problem(409, "INVALID_STATE", "This invoice is not ready for approval.")

        current = _latest_document(conn, workspace_id, invoice_id)
        _check_revision(current["revision"], base)
        _check_source_identity(conn, workspace_id, invoice_id)
        report = validate_for_invoice(conn, workspace_id, invoice_id, current["document"])
        findings = [asdict(f) for f in report.findings]
        blocking = [f for f in findings if f["severity"] == "error"]
        unacknowledged = [
            f for f in findings
            if f["severity"] == "warning" and f["rule_id"] not in acknowledgments
        ]
        if blocking or unacknowledged:
            raise Problem(
                422, "REVIEW_REQUIRED", "Resolve blocking findings and acknowledge warnings.",
                {"findings": blocking + unacknowledged},
            )

        if job["status"] != "approved" or job["approved_revision"] != base:
            execute(conn, """
                UPDATE jobs SET status='approved',approved_revision=:revision,updated_at=now()
                WHERE workspace_id=:w AND invoice_id=:i
            """, w=workspace_id, i=invoice_id, revision=base)
            audit(conn, "approve", request.state.rid, user.user_id, workspace_id, invoice_id)

    return {"status": "approved", "revision": base, "findings": findings}


@router.get(
    "/invoices/{invoice_id}/export",
    response_class=Response,
    responses={200: {"content": {"text/csv": {}, "application/xml": {}}}},
)
def export_invoice(
    workspace_id: UUID, invoice_id: UUID, request: Request,
    revision: int = Query(..., ge=0),
    export_format: Literal["csv", "tally_xml"] = Query("csv", alias="format"),
    user: Principal = Depends(principal),
) -> Response:
    """Export the requested revision when its current approval is recorded."""
    with engine.begin() as conn:
        membership(conn, workspace_id, user.user_id)
        job = _review_job(conn, workspace_id, invoice_id)
        if job["status"] != "approved" or job["approved_revision"] is None:
            raise Problem(409, "INVALID_STATE", "Approve the current revision before exporting.")
        _check_revision(job["approved_revision"], revision)
        current = _latest_document(conn, workspace_id, invoice_id)
        _check_revision(current["revision"], revision)
        _check_source_identity(conn, workspace_id, invoice_id)

        try:
            if export_format == "tally_xml":
                content = _tally_xml(conn, workspace_id, current["document"])
                extension, media_type = "xml", "application/xml"
            else:
                content = invoice_csv(current["document"])
                extension, media_type = "csv", "text/csv"
        except Problem:
            raise
        except (KeyError, TypeError, ValueError):
            raise Problem(
                422, "EXPORT_INVALID_DOCUMENT", "The saved invoice could not be exported."
            ) from None

        audit(conn, "export", request.state.rid, user.user_id, workspace_id, invoice_id)

    filename = f"invoice-{invoice_id}-r{revision}.{extension}"
    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/jobs/{job_id}")
def job(workspace_id: UUID, job_id: UUID, user: Principal = Depends(principal)) -> dict:
    """Return job progress and safe failure details."""
    with engine.begin() as conn:
        membership(conn, workspace_id, user.user_id)
        row = execute(conn, """
            SELECT j.id,j.invoice_id,j.status,j.stage,j.attempt_count,j.extraction_attempts,
              j.failure_code,CASE WHEN j.status='queued' AND j.next_attempt_at>now()
              THEN j.next_attempt_at END AS next_retry_at
            FROM jobs j JOIN invoices i ON i.workspace_id=j.workspace_id AND i.id=j.invoice_id
            WHERE j.workspace_id=:w AND j.id=:j AND i.deleting_at IS NULL
        """, w=workspace_id, j=job_id).mappings().first()
        if row is None:
            raise missing()
        result = dict(row)

    code = result.pop("failure_code")
    result["error"] = (
        {"code": code, "message": MESSAGES.get(code, "Processing failed."), "details": {}}
        if code else None
    )
    return result


@router.post("/jobs/{job_id}/retry", status_code=202)
def retry(workspace_id: UUID, job_id: UUID, user: Principal = Depends(principal)) -> dict:
    """Reset only the failed processing stage."""
    with engine.begin() as conn:
        membership(conn, workspace_id, user.user_id)
        row = execute(conn, """
            SELECT j.status,j.stage,j.failure_code FROM jobs j JOIN invoices i
              ON i.workspace_id=j.workspace_id AND i.id=j.invoice_id
            WHERE j.workspace_id=:w AND j.id=:j AND i.deleting_at IS NULL FOR UPDATE OF j
        """, w=workspace_id, j=job_id).mappings().first()
        if row is None:
            raise missing()
        if row["status"] != "failed" or row["failure_code"] not in RETRYABLE:
            raise Problem(409, "INVALID_STATE", "This job cannot be retried in its current state.")
        execute(conn, """
            UPDATE jobs SET status='queued',next_attempt_at=now(),failure_code=NULL,
              attempt_count=CASE WHEN stage='scan' THEN 0 ELSE attempt_count END,
              extraction_attempts=0,updated_at=now()
            WHERE workspace_id=:w AND id=:j
        """, w=workspace_id, j=job_id)
        if row["stage"] == "scan":
            execute(conn, """
                INSERT INTO outbox(workspace_id,job_id) VALUES (:w,:j)
                ON CONFLICT(job_id) DO UPDATE SET available_at=now(),published_at=NULL
            """, w=workspace_id, j=job_id)
    return {"id": job_id, "status": "queued"}
