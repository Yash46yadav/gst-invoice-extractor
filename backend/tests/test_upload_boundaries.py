"""Regression tests for invoice upload limits and unsafe scan results."""

from hashlib import sha256
from io import BytesIO
from uuid import uuid4

import pytest
from fastapi import Response
from fastapi.testclient import TestClient

from backend.app import main
from backend.app.models.db import engine, execute
from backend.app.services.auth import start_session
from backend.app.services.common import Problem
from backend.app.services.storage import MAX_FILE, inspect_file

PDF_HEADER = b"%PDF-1.7\n"


@pytest.mark.parametrize(
    ("filename", "content_type", "data"),
    [
        ("bill.txt", "application/pdf", PDF_HEADER),
        ("bill.pdf", "image/png", PDF_HEADER),
        ("bill.pdf", "application/pdf", b"plain text"),
    ],
)
def test_rejects_unsupported_file_metadata(filename, content_type, data):
    with pytest.raises(Problem) as error:
        inspect_file(BytesIO(data), filename, content_type)

    assert error.value.status == 415
    assert error.value.code == "UNSUPPORTED_FILE"


def test_file_limit_accepts_exact_boundary_and_rejects_one_extra_byte():
    data = PDF_HEADER + bytes(MAX_FILE - len(PDF_HEADER))
    stream = BytesIO(data)

    size, digest = inspect_file(stream, "bill.pdf", "application/pdf")
    assert size == MAX_FILE
    assert digest == sha256(data).digest()
    assert stream.tell() == 0

    with pytest.raises(Problem) as error:
        inspect_file(BytesIO(data + b"x"), "bill.pdf", "application/pdf")

    assert error.value.status == 413
    assert error.value.code == "FILE_TOO_LARGE"


def test_api_rejects_oversized_upload_request(monkeypatch):
    monkeypatch.setattr(main, "MAX_BODY", 128)
    workspace_id = uuid4()

    with TestClient(main.app) as client:
        response = client.post(
            f"/api/v1/workspaces/{workspace_id}/invoices",
            files={"files": ("bill.pdf", PDF_HEADER + bytes(128), "application/pdf")},
        )

    assert response.status_code == 413, response.text
    assert response.json()["code"] == "FILE_TOO_LARGE"
    assert response.headers.get("x-request-id")


def test_unsafe_scan_error_is_visible_and_cannot_be_retried():
    workspace_id, user_id, invoice_id, job_id = (uuid4() for _ in range(4))
    params = {"w": workspace_id, "u": user_id, "i": invoice_id, "j": job_id}

    with engine.begin() as conn:
        execute(
            conn,
            "INSERT INTO workspaces(id, name) VALUES (:w, 'Upload boundary test')",
            **params,
        )
        execute(
            conn,
            """
            INSERT INTO users(id, email, password_hash)
            VALUES (:u, :email, 'unused-test-password-hash')
            """,
            **params,
            email=f"upload-boundary-{user_id.hex}@example.com",
        )
        execute(
            conn,
            """
            INSERT INTO memberships(workspace_id, user_id, role)
            VALUES (:w, :u, 'owner')
            """,
            **params,
        )
        execute(
            conn,
            """
            INSERT INTO invoices(
                id, workspace_id, file_sha256, media_type, byte_size, source_key
            ) VALUES (:i, :w, :sha, 'application/pdf', 1, :key)
            """,
            **params,
            sha=sha256(invoice_id.bytes).digest(),
            key=f"upload-boundary-test/{invoice_id}",
        )
        execute(
            conn,
            """
            INSERT INTO jobs(id, workspace_id, invoice_id, status, stage, failure_code)
            VALUES (:j, :w, :i, 'failed', 'scan', 'UNSAFE_FILE')
            """,
            **params,
        )
        session = start_session(conn, Response(), user_id)

    try:
        headers = {"Authorization": f"Bearer {session['access_token']}"}
        path = f"/api/v1/workspaces/{workspace_id}/jobs/{job_id}"

        with TestClient(main.app) as client:
            detail = client.get(path, headers=headers)
            retry = client.post(f"{path}/retry", headers=headers)
            after = client.get(path, headers=headers)

        assert detail.status_code == 200, detail.text
        assert detail.json()["status"] == "failed"
        assert detail.json()["error"]["code"] == "UNSAFE_FILE"
        assert detail.json()["error"]["message"] == "This file failed the safety scan."
        assert retry.status_code == 409, retry.text
        assert retry.json()["code"] == "INVALID_STATE"
        assert after.status_code == 200, after.text
        assert after.json()["status"] == "failed"
    finally:
        with engine.begin() as conn:
            execute(conn, "DELETE FROM workspaces WHERE id=:w", **params)
            execute(conn, "DELETE FROM users WHERE id=:u", **params)