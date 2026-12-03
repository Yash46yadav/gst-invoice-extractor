"""Verify access controls for invoice reads, previews, and exports."""

import hashlib
from uuid import uuid4

import pytest
from fastapi import Response
from fastapi.testclient import TestClient

from backend.app.models.db import engine, execute
from backend.app.review_main import app
from backend.app.services.auth import start_session


@pytest.fixture
def access_context():
    """Create two workspaces and issue sessions without using signup."""
    workspace, other_workspace, invoice = (uuid4() for _ in range(3))
    owner, member, outsider = (uuid4() for _ in range(3))

    with engine.begin() as conn:
        for workspace_id in (workspace, other_workspace):
            execute(
                conn,
                "INSERT INTO workspaces(id, name) VALUES (:id, 'Access test')",
                id=workspace_id,
            )

        for user_id, workspace_id, role in (
            (owner, workspace, "owner"),
            (member, workspace, "member"),
            (outsider, other_workspace, "owner"),
        ):
            execute(
                conn,
                """
                INSERT INTO users(id, email, password_hash)
                VALUES (:id, :email, 'unused-test-password-hash')
                """,
                id=user_id,
                email=f"access-test-{user_id.hex}@example.com",
            )
            execute(
                conn,
                """
                INSERT INTO memberships(workspace_id, user_id, role)
                VALUES (:workspace, :user, :role)
                """,
                workspace=workspace_id,
                user=user_id,
                role=role,
            )

        execute(
            conn,
            """
            INSERT INTO invoices(
                id, workspace_id, file_sha256, media_type, byte_size, source_key
            ) VALUES (:invoice, :workspace, :sha, 'application/pdf', 1, :key)
            """,
            invoice=invoice,
            workspace=workspace,
            sha=hashlib.sha256(invoice.bytes).digest(),
            key=f"access-test/{invoice}",
        )
        execute(
            conn,
            """
            INSERT INTO jobs(workspace_id, invoice_id, status, stage)
            VALUES (:workspace, :invoice, 'needs_review', 'awaiting_extraction')
            """,
            workspace=workspace,
            invoice=invoice,
        )
        member_session = start_session(conn, Response(), member)
        outsider_session = start_session(conn, Response(), outsider)

    try:
        yield {
            "workspace": workspace,
            "other_workspace": other_workspace,
            "invoice": invoice,
            "member": {"Authorization": f"Bearer {member_session['access_token']}"},
            "outsider": {"Authorization": f"Bearer {outsider_session['access_token']}"},
        }
    finally:
        with engine.begin() as conn:
            for workspace_id in (workspace, other_workspace):
                execute(
                    conn,
                    "DELETE FROM workspaces WHERE id=:id",
                    id=workspace_id,
                )
            for user_id in (owner, member, outsider):
                execute(conn, "DELETE FROM users WHERE id=:id", id=user_id)


@pytest.mark.parametrize(
    "suffix",
    (
        "",
        "/pages/1/preview",
        "/export?format=csv&revision=0",
        "/export?format=tally_xml&revision=0",
    ),
)
def test_private_invoice_routes_require_workspace_access(access_context, suffix):
    workspace = access_context["workspace"]
    other_workspace = access_context["other_workspace"]
    invoice = access_context["invoice"]
    target = f"/api/v1/workspaces/{workspace}/invoices/{invoice}{suffix}"
    wrong_workspace = (
        f"/api/v1/workspaces/{other_workspace}/invoices/{invoice}{suffix}"
    )

    with TestClient(app) as client:
        anonymous = client.get(target)
        denied = client.get(target, headers=access_context["outsider"])
        mismatched = client.get(wrong_workspace, headers=access_context["outsider"])

    assert anonymous.status_code == 401, anonymous.text
    for response in (denied, mismatched):
        assert response.status_code == 404, response.text
        assert set(response.json()) == {"code", "message", "details"}
        assert response.json()["code"] == "NOT_FOUND"


def test_member_can_read_invoice_but_cannot_change_tally_settings(access_context):
    workspace = access_context["workspace"]
    invoice = access_context["invoice"]
    root = f"/api/v1/workspaces/{workspace}"
    headers = access_context["member"]

    with TestClient(app) as client:
        detail = client.get(f"{root}/invoices/{invoice}", headers=headers)
        before = client.get(f"{root}/export-settings", headers=headers)
        update = client.put(
            f"{root}/export-settings",
            headers=headers,
            json={
                "company_name": "Access Test Company",
                "purchase_ledger": "Local Purchases",
            },
        )
        after = client.get(f"{root}/export-settings", headers=headers)

    assert detail.status_code == 200, detail.text
    assert detail.json()["id"] == str(invoice)
    assert before.status_code == 200, before.text
    assert update.status_code == 403, update.text
    assert update.json()["code"] == "FORBIDDEN"
    assert after.status_code == 200, after.text
    assert after.json() == before.json() == {"configured": False, "settings": None}


def test_invalid_tally_settings_do_not_echo_rejected_values(access_context):
    path = f"/api/v1/workspaces/{access_context['workspace']}/export-settings"
    marker = "rejected-input-marker"

    with TestClient(app) as client:
        response = client.put(
            path,
            headers=access_context["member"],
            json={"company_name": "", "purchase_ledger": "Purchases", "extra": marker},
        )

    assert response.status_code == 422, response.text
    assert set(response.json()) == {"code", "message", "details"}
    assert response.json()["code"] == "INVALID_REQUEST"
    assert marker not in response.text
    assert response.headers.get("x-request-id")