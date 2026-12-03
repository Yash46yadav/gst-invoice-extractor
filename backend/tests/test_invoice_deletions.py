"""Verify invoice deletion authorization, recovery, and storage cleanup."""

from unittest.mock import Mock, call
from uuid import UUID

import pytest
from botocore.exceptions import ClientError
from fastapi import Response
from fastapi.testclient import TestClient

from backend.app.models.db import engine, execute
from backend.app.review_main import app
from backend.app.services.auth import start_session
from backend.app.workers import purge_invoice as purge
from test_access_boundaries import access_context  # noqa: F401


@pytest.fixture
def owner_headers(access_context):
    """Issue a session for the owner of the synthetic workspace."""
    with engine.begin() as conn:
        owner_id = execute(
            conn,
            """
            SELECT user_id FROM memberships
            WHERE workspace_id=:workspace AND role='owner'
            """,
            workspace=access_context["workspace"],
        ).scalar_one()
        session = start_session(conn, Response(), owner_id)

    return {"Authorization": f"Bearer {session['access_token']}"}


def invoice_path(context):
    return (
        f"/api/v1/workspaces/{context['workspace']}"
        f"/invoices/{context['invoice']}"
    )


def invoice_exists(invoice_id):
    with engine.connect() as conn:
        return execute(
            conn,
            "SELECT EXISTS (SELECT 1 FROM invoices WHERE id=:id)",
            id=invoice_id,
        ).scalar_one()


def request_deletion(client, path, headers):
    response = client.delete(path, headers=headers)
    assert response.status_code == 202, response.text

    receipt = response.json()
    return (
        UUID(receipt["deletion_id"]),
        {"Authorization": f"Bearer {receipt['receipt_token']}"},
    )


def test_only_workspace_owner_can_request_deletion(access_context):
    path = invoice_path(access_context)

    with TestClient(app) as client:
        assert client.delete(path).status_code == 401
        assert client.delete(path, headers=access_context["member"]).status_code == 403
        assert client.delete(path, headers=access_context["outsider"]).status_code == 404

    assert invoice_exists(access_context["invoice"])


def test_purge_waits_for_active_worker(access_context, owner_headers, monkeypatch):
    invoice_id = access_context["invoice"]
    delete_source = Mock()
    monkeypatch.setattr(purge, "delete_source", delete_source)

    with engine.begin() as conn:
        execute(
            conn,
            """
            UPDATE jobs SET status='processing',lease_token=gen_random_uuid(),
                lease_until=now()+interval '5 minutes'
            WHERE workspace_id=:workspace AND invoice_id=:invoice
            """,
            workspace=access_context["workspace"],
            invoice=invoice_id,
        )

    with TestClient(app) as client:
        deletion_id, receipt_headers = request_deletion(
            client, invoice_path(access_context), owner_headers
        )
        assert purge.purge_invoice(deletion_id) == "pending_worker"
        receipt = client.get(f"/api/v1/deletions/{deletion_id}", headers=receipt_headers)
        assert receipt.status_code == 200
        assert receipt.json() == {"state": "pending"}

    delete_source.assert_not_called()
    assert invoice_exists(invoice_id)


def test_storage_failure_can_be_retried_without_double_deleting(
    access_context, owner_headers, monkeypatch,
):
    invoice_id = access_context["invoice"]
    path = invoice_path(access_context)
    delete_source = Mock(side_effect=[
        ClientError({"Error": {"Code": "ServiceUnavailable"}}, "DeleteObject"),
        None,
    ])
    monkeypatch.setattr(purge, "delete_source", delete_source)

    with TestClient(app) as client:
        deletion_id, receipt_headers = request_deletion(client, path, owner_headers)
        receipt_path = f"/api/v1/deletions/{deletion_id}"

        assert client.get(path, headers=owner_headers).status_code == 404
        assert client.get(receipt_path, headers=owner_headers).status_code == 404

        with pytest.raises(ClientError):
            purge.purge_invoice(deletion_id)

        assert invoice_exists(invoice_id)
        assert client.get(receipt_path, headers=receipt_headers).json() == {
            "state": "pending"
        }

        assert purge.purge_invoice(deletion_id) == "complete"
        assert purge.purge_invoice(deletion_id) == "complete"
        assert client.get(receipt_path, headers=receipt_headers).json() == {
            "state": "complete"
        }

    assert delete_source.call_count == 2
    assert not invoice_exists(invoice_id)

    with engine.connect() as conn:
        job_count = execute(
            conn,
            "SELECT count(*) FROM jobs WHERE workspace_id=:w AND invoice_id=:i",
            w=access_context["workspace"], i=invoice_id,
        ).scalar_one()
    assert job_count == 0


def test_versioned_purge_deletes_only_the_exact_source_key(monkeypatch):
    key = "access-test/source.pdf"
    client = Mock()
    client.get_bucket_versioning.return_value = {"Status": "Enabled"}
    client.get_paginator.return_value.paginate.return_value = [
        {
            "Versions": [
                {"Key": key, "VersionId": "source-version"},
                {"Key": f"{key}.backup", "VersionId": "other-version"},
            ],
            "DeleteMarkers": [{"Key": key, "VersionId": "source-marker"}],
        }
    ]
    monkeypatch.setattr(purge, "storage", lambda: client)
    bucket = purge.settings().s3_bucket

    purge.delete_source(key)

    assert client.delete_object.call_args_list == [
        call(Bucket=bucket, Key=key, VersionId="source-version"),
        call(Bucket=bucket, Key=key, VersionId="source-marker"),
    ]