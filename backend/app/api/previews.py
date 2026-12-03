"""Serve a rendered invoice page to an authenticated workspace member."""

import os
from contextlib import closing
from threading import BoundedSemaphore
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Response

from backend.app.config import settings
from backend.app.models.db import engine, execute
from backend.app.schemas.core import Principal
from backend.app.services.auth import membership, principal
from backend.app.services.common import Problem, missing
from backend.app.services.extraction import ExtractionError
from backend.app.services.render_client import render_preview
from backend.app.services.storage import MAX_FILE, storage
from backend.app.workers.extract import render

router = APIRouter(prefix="/api/v1/workspaces/{workspace_id}/invoices")
render_slots = BoundedSemaphore(2)
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


@router.get(
    "/{invoice_id}/pages/{page_no}/preview",
    responses={200: {"content": {"image/png": {}}}},
    response_class=Response,
)
def preview_page(
    workspace_id: UUID,
    invoice_id: UUID,
    page_no: Annotated[int, Path(ge=1, le=8)],
    user: Annotated[Principal, Depends(principal)],
) -> Response:
    """Authorize the invoice, render its scanned source, and return one PNG."""
    with engine.begin() as conn:
        membership(conn, workspace_id, user.user_id)
        row = execute(
            conn,
            """
            SELECT i.source_key, r.pages
            FROM invoices i
            JOIN extraction_results r
              ON r.workspace_id = i.workspace_id AND r.invoice_id = i.id
            WHERE i.workspace_id = :workspace
              AND i.id = :invoice
              AND i.deleting_at IS NULL
            """,
            workspace=workspace_id,
            invoice=invoice_id,
        ).mappings().first()

    if row is None or not any(page["page_no"] == page_no for page in row["pages"]):
        raise missing()

    if not render_slots.acquire(blocking=False):
        raise Problem(503, "PREVIEW_BUSY", "The preview service is busy. Try again shortly.")

    try:
        source = storage().get_object(
            Bucket=settings().s3_bucket,
            Key=row["source_key"],
        )
        with closing(source["Body"]) as body:
            raw = body.read(MAX_FILE + 1)
        if len(raw) > MAX_FILE:
            raise Problem(422, "DOCUMENT_LIMIT", "The invoice exceeds the preview size limit.")

        socket_path = os.environ.get("GST_RENDER_SOCKET")
        if socket_path:
            png = render_preview(socket_path, raw, page_no)
        else:
            rendered = render(raw)
            pages = rendered[0] if isinstance(rendered, tuple) else rendered
            if not isinstance(pages, list) or len(pages) < page_no:
                raise ExtractionError("RENDERER_UNAVAILABLE")
            png = pages[page_no - 1]

        if not isinstance(png, bytes) or not png.startswith(PNG_SIGNATURE):
            raise ExtractionError("RENDERER_UNAVAILABLE")
    except ExtractionError:
        raise Problem(
            503, "PREVIEW_UNAVAILABLE", "The invoice page could not be rendered."
        ) from None
    finally:
        render_slots.release()

    return Response(content=png, media_type="image/png")