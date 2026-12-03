"""Register and check an invoice identity in the caller's transaction."""

from uuid import UUID

from sqlalchemy.engine import Connection

from backend.app.models.db import execute
from backend.app.services.common import missing
from backend.app.validators.engine import Document, Report, validate


def validate_for_invoice(
    conn: Connection, workspace_id: UUID, invoice_id: UUID, document: Document
) -> Report:
    """Validate a draft for an already-authorized worker or workspace member."""
    report = validate(document)
    params = {"w": workspace_id, "i": invoice_id}
    exists = execute(
        conn,
        """
        SELECT i.id FROM workspaces w JOIN invoices i ON i.workspace_id=w.id
        WHERE w.id=:w AND i.id=:i AND w.deleting_at IS NULL AND i.deleting_at IS NULL
        FOR UPDATE OF w,i
        """,
        **params,
    ).scalar()
    if exists is None:
        raise missing()

    gstin, number, year = report.identity or (None, None, None)
    execute(
        conn,
        """
        UPDATE invoices SET supplier_gstin_normalized=:gstin,
            invoice_no_normalized=:number,financial_year_start=:year
        WHERE workspace_id=:w AND id=:i
        """,
        **params, gstin=gstin, number=number, year=year,
    )
    if report.identity:
        duplicate = execute(
            conn,
            """
            SELECT EXISTS (
              SELECT 1 FROM invoices
              WHERE workspace_id=:w AND id<>:i AND deleting_at IS NULL
                AND supplier_gstin_normalized=:gstin
                AND invoice_no_normalized=:number AND financial_year_start=:year
            )
            """,
            **params, gstin=gstin, number=number, year=year,
        ).scalar_one()
        if duplicate:
            report.add("DUPLICATE", "/invoice_no")
    return report