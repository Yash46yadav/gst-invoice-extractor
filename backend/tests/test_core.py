"""Phase 2 integration tests against local PostgreSQL, Redis and MinIO."""

from io import BytesIO
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.app.config import settings
from backend.app.main import app
from backend.app.models.db import engine, execute
from backend.app.services.auth import COOKIE
from backend.app.services.common import Problem
from backend.app.services.storage import inspect_file
from backend.app.workers import tasks
from backend.app.workers.relay import recover

PDF = b"%PDF-1.7\nphase-two-signature-fixture\n%%EOF"
PASSWORD = "local-integration-password-42"


def account(client: TestClient) -> tuple[dict, dict]:
    """Create an isolated test identity."""
    email = f"test-{uuid4().hex}@example.com"
    response = client.post("/api/v1/auth/signup", json={
        "email": email, "password": PASSWORD, "workspace_name": "Test workspace",
    })
    assert response.status_code == 201, response.text
    data = response.json()
    return data, {"Authorization": f"Bearer {data['access_token']}"}


def send_pdf(client: TestClient, root: str, auth: dict) -> dict:
    """Upload the test fixture and return its first batch result."""
    response = client.post(root + "/invoices", headers=auth,
                           files=[("files", ("sample.pdf", PDF, "application/pdf"))])
    assert response.status_code == 200, response.text
    return response.json()["items"][0]


def test_file_checks() -> None:
    with pytest.raises(Problem) as mismatch:
        inspect_file(BytesIO(PDF), "bill.png", "image/png")
    assert mismatch.value.code == "UNSUPPORTED_FILE"
    with pytest.raises(Problem) as large:
        inspect_file(BytesIO(b"%PDF-" + bytes(10_000_000)), "bill.pdf", "application/pdf")
    assert large.value.code == "FILE_TOO_LARGE"


def test_probes_and_redaction() -> None:
    with TestClient(app) as client:
        assert client.get("/health").json() == {"status": "alive"}
        assert client.get("/ready").status_code == 200
        response = client.post("/api/v1/auth/login", json={"password": "private-marker"})
        assert response.status_code == 422
        assert "private-marker" not in response.text
        assert response.headers["x-request-id"]


def test_rotation_and_replay() -> None:
    with TestClient(app) as client:
        data, _ = account(client)
        original = client.cookies.get(COOKIE)
        headers = {"Origin": settings().web_origin, "X-CSRF-Token": data["csrf_token"]}
        rotated = client.post("/api/v1/auth/refresh", headers=headers)
        assert rotated.status_code == 200
        access = rotated.json()["access_token"]
        client.cookies.clear()
        replay = client.post("/api/v1/auth/refresh",
                             headers={**headers, "Cookie": f"{COOKIE}={original}"})
        assert replay.status_code == 401
        assert client.get("/api/v1/me", headers={"Authorization": f"Bearer {access}"}).status_code == 401


def test_upload_dedup_scope_and_clean_scan(monkeypatch: pytest.MonkeyPatch) -> None:
    with TestClient(app) as client:
        owner, auth = account(client)
        workspace = owner["workspace_id"]
        root = f"/api/v1/workspaces/{workspace}"
        first = send_pdf(client, root, auth)
        duplicate = send_pdf(client, root, auth)
        assert duplicate["outcome"] == "duplicate"
        assert duplicate["invoice_id"] == first["invoice_id"]
        other, other_auth = account(client)
        job_path = root + "/jobs/" + first["job_id"]
        assert client.get(job_path, headers=other_auth).status_code == 404
        other_root = f"/api/v1/workspaces/{other['workspace_id']}"
        assert send_pdf(client, other_root, other_auth)["outcome"] == "accepted"
        monkeypatch.setattr(tasks, "scan_object", lambda key: True)
        tasks.scan.run(workspace, first["job_id"])
        tasks.scan.run(workspace, first["job_id"])
        job = client.get(job_path, headers=auth).json()
        assert (job["status"], job["stage"], job["attempt_count"]) == (
            "queued", "awaiting_extraction", 1,
        )


def test_scanner_failure_and_lease_recovery(monkeypatch: pytest.MonkeyPatch) -> None:
    def offline(key: str) -> bool:
        raise OSError("offline")

    with TestClient(app) as client:
        owner, auth = account(client)
        workspace = owner["workspace_id"]
        root = f"/api/v1/workspaces/{workspace}"
        item = send_pdf(client, root, auth)
        job = item["job_id"]
        monkeypatch.setattr(tasks, "scan_object", offline)
        tasks.scan.run(workspace, job)
        path = root + "/jobs/" + job
        assert client.get(path, headers=auth).json()["next_retry_at"]
        with engine.begin() as conn:
            execute(conn, """UPDATE jobs SET status='processing',attempt_count=4,
                             lease_token=gen_random_uuid(),lease_until=now()-interval '1 minute'
                             WHERE workspace_id=:w AND id=:j""", w=workspace, j=job)
        recover()
        assert client.get(path, headers=auth).json()["error"]["code"] == "SCAN_UNAVAILABLE"
        assert client.post(path + "/retry", headers=auth).status_code == 202
        monkeypatch.setattr(tasks, "scan_object", lambda key: False)
        tasks.scan.run(workspace, job)
        assert client.get(path, headers=auth).json()["error"]["code"] == "UNSAFE_FILE"
        assert client.post(path + "/retry", headers=auth).status_code == 409