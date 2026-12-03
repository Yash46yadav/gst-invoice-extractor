"""Read and update workspace-scoped Tally ledger settings."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from backend.app.models.db import engine, execute
from backend.app.schemas.core import Principal
from backend.app.services.auth import membership, principal

router = APIRouter(prefix="/api/v1/workspaces/{workspace_id}")

LedgerName = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=200,
        pattern=r"^[^\x00-\x1F\x7F]+$",
    ),
]
GstinKey = Annotated[str, StringConstraints(pattern=r"^[0-9]{2}[A-Z0-9]{13}$")]


class ExportSettings(BaseModel):
    """Existing company and ledger names used to generate a purchase voucher."""

    model_config = ConfigDict(extra="forbid", strict=True)

    company_name: LedgerName
    purchase_ledger: LedgerName
    cgst_ledger: LedgerName | None = None
    sgst_ledger: LedgerName | None = None
    utgst_ledger: LedgerName | None = None
    igst_ledger: LedgerName | None = None
    cess_ledger: LedgerName | None = None
    other_charges_ledger: LedgerName | None = None
    round_off_ledger: LedgerName | None = None
    supplier_ledgers: dict[GstinKey, LedgerName] = Field(
        default_factory=dict, max_length=1000
    )


@router.get("/export-settings")
def get_export_settings(
    workspace_id: UUID,
    response: Response,
    user: Annotated[Principal, Depends(principal)],
) -> dict:
    """Return the Tally mappings for an authorized workspace."""
    with engine.begin() as conn:
        membership(conn, workspace_id, user.user_id)
        saved = execute(
            conn,
            """
            SELECT settings FROM workspace_export_settings
            WHERE workspace_id=:workspace
            """,
            workspace=workspace_id,
        ).scalar_one_or_none()

    response.headers["Cache-Control"] = "no-store"
    return {"configured": saved is not None, "settings": saved}


@router.put("/export-settings")
def put_export_settings(
    workspace_id: UUID,
    body: ExportSettings,
    user: Annotated[Principal, Depends(principal)],
) -> dict:
    """Replace the workspace's Tally mappings as its owner."""
    with engine.begin() as conn:
        membership(conn, workspace_id, user.user_id, owner=True)
        execute(
            conn,
            """
            INSERT INTO workspace_export_settings(workspace_id,settings)
            VALUES (:workspace,CAST(:settings AS jsonb))
            ON CONFLICT(workspace_id) DO UPDATE SET
                settings=excluded.settings, updated_at=now()
            """,
            workspace=workspace_id,
            settings=body.model_dump_json(),
        )

    return {"configured": True}