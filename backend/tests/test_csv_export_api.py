"""Verify that CSV export requires the exact approved revision."""

import csv
import io
import json
from uuid import uuid4

from fastapi import Response
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.models.db import engine, execute
from backend.app.services.auth import start_session
from test_gst_validation import invoice as invoice_fixture  # noqa: F401


def test_exports_only_the_approved_revision(invoice_fixture: dict) -> None:
    workspace_id, user_id, invoice_id = (uuid4() for _ in range(3))
    params = {"w": workspace_id, "u": user_id, "i": invoice_id}
    document = invoice_fixture

    with engine.begin() as conn:
        execute(
            conn,
            "INSERT INTO workspaces(id,name) VALUES (:w,'CSV integration test')",
            **params,
        )
        execute(
            conn,
            """
            INSERT INTO users(id,email,password_hash)
            VALUES (:u,:email,'unused-by-this-test')
            """,
            **params,
            email=f"csv-test-{user_id.hex}@example.com",
        )
        execute(
            conn,
            "INSERT INTO memberships(workspace_id,user_id,role) VALUES (:w,:u,'owner')",
            **params,
        )
        execute(
            conn,
            """
            INSERT INTO invoices(id,workspace_id,file_sha256,media_type,byte_size,source_key)
            VALUES (:i,:w,:sha,'application/pdf',1,:key)
            """,
            **params,
            sha=invoice_id.bytes + invoice_id.bytes,
            key=f"csv-test/{invoice_id}",
        )
        execute(
            conn,
            """
            INSERT INTO jobs(workspace_id,invoice_id,status,stage)
            VALUES (:w,:i,'needs_review','awaiting_extraction')
            """,
            **params,
        )
        execute(
            conn,
            """
            INSERT INTO extraction_results(
                workspace_id,invoice_id,document,findings,pages,reason,model_version,rules_version
            ) VALUES (
                :w,:i,CAST(:document AS jsonb),'[]','[]',
                'VERIFY_EXTRACTION','fixture','fixture'
            )
            """,
            **params,
            document=json.dumps(document),
        )
        session = start_session(conn, Response(), user_id)

    path = f"/api/v1/workspaces/{workspace_id}/invoices/{invoice_id}"
    headers = {"Authorization": f"Bearer {session['access_token']}"}

    try:
        with TestClient(app) as client:
            before = client.get(f"{path}/export?format=csv&revision=0", headers=headers)
            assert before.status_code == 409, before.text
            assert before.json()["code"] == "INVALID_STATE"

            approved = client.post(
                f"{path}/approve",
                headers=headers,
                json={"base_revision": 0, "warning_acknowledgments": []},
            )
            assert approved.status_code == 200, approved.text
            assert approved.json()["status"] == "approved"

            download = client.get(f"{path}/export?format=csv&revision=0", headers=headers)
            assert download.status_code == 200, download.text
            assert download.headers["content-type"].startswith("text/csv")
            assert "attachment" in download.headers["content-disposition"]

            [row] = csv.DictReader(io.StringIO(download.content.decode("utf-8-sig")))
            assert row["invoice_number"] == document["invoice_no"]["value"]
            assert row["invoice_grand_total"] == "118"

            wrong_revision = client.get(
                f"{path}/export?format=csv&revision=1", headers=headers
            )
            assert wrong_revision.status_code == 409, wrong_revision.text
            assert wrong_revision.json()["code"] == "REVISION_CONFLICT"
    finally:
        with engine.begin() as conn:
            execute(conn, "DELETE FROM workspaces WHERE id=:w", w=workspace_id)
            execute(conn, "DELETE FROM users WHERE id=:u", u=user_id)