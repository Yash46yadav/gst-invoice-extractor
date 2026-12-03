"""Verify account deletion revokes refresh and removes a real MinIO object."""

from uuid import UUID

import pytest
from botocore.exceptions import ClientError
from fastapi.testclient import TestClient

from backend.app.api import account_deletions, auth as auth_api
from backend.app.config import settings
from backend.app.models.db import engine, execute
from backend.app.review_main import app
from backend.app.services.auth import COOKIE, HASHER
from backend.app.services.storage import storage
from backend.app.workers.purge_account import purge_account
from backend.app.workers.purge_invoice import delete_source
from test_access_boundaries import access_context  # noqa: F401

PASSWORD = "synthetic-live-account-deletion-password"


def test_account_deletion_blocks_refresh_and_removes_source(access_context, monkeypatch):
    workspace_id = access_context["workspace"]
    invoice_id = access_context["invoice"]
    key = f"access-test/{invoice_id}"
    bucket = settings().s3_bucket
    store = storage()
    deletion_id = None

    monkeypatch.setattr(account_deletions, "limit", lambda *_args: None)
    monkeypatch.setattr(auth_api, "limit", lambda *_args: None)

    with engine.begin() as conn:
        owner_id = execute(
            conn,
            """
            SELECT user_id FROM memberships
            WHERE workspace_id=:workspace AND role='owner'
            """,
            workspace=workspace_id,
        ).scalar_one()
        email = execute(
            conn,
            """
            UPDATE users SET password_hash=:password WHERE id=:id RETURNING email
            """,
            id=owner_id,
            password=HASHER.hash(PASSWORD),
        ).scalar_one()

    try:
        store.put_object(Bucket=bucket, Key=key, Body=b"synthetic purge fixture")
        store.head_object(Bucket=bucket, Key=key)

        with TestClient(app, base_url="https://testserver") as client:
            login = client.post(
                "/api/v1/auth/login",
                json={"email": email, "password": PASSWORD},
            )
            assert login.status_code == 200, login.text

            refresh_cookie = client.cookies.get(COOKIE)
            assert refresh_cookie
            session = login.json()

            deletion = client.request(
                "DELETE",
                "/api/v1/me",
                headers={"Authorization": f"Bearer {session['access_token']}"},
                json={"current_password": PASSWORD},
            )
            assert deletion.status_code == 202, deletion.text
            deletion_id = UUID(deletion.json()["deletion_id"])

            # Replay the cookie captured before DELETE removed it from the client.
            refresh = client.post(
                "/api/v1/auth/refresh",
                headers={
                    "Cookie": f"{COOKIE}={refresh_cookie}",
                    "Origin": settings().web_origin,
                    "X-CSRF-Token": session["csrf_token"],
                },
            )
            assert refresh.status_code == 401, refresh.text
            assert refresh.json()["code"] == "SESSION_EXPIRED"

        assert purge_account(deletion_id) == "complete"

        with pytest.raises(ClientError) as error:
            store.head_object(Bucket=bucket, Key=key)

        assert error.value.response["ResponseMetadata"]["HTTPStatusCode"] == 404
    finally:
        try:
            delete_source(key)
        finally:
            if deletion_id is not None:
                with engine.begin() as conn:
                    execute(
                        conn,
                        "DELETE FROM account_deletions WHERE id=:id",
                        id=deletion_id,
                    )