"""Verify account deletion revokes access and preserves other owners' data."""

from uuid import UUID

from fastapi import Response
from fastapi.testclient import TestClient

from backend.app.api import account_deletions, auth as auth_api
from backend.app.models.db import engine, execute
from backend.app.review_main import app
from backend.app.services.auth import HASHER, start_session
from backend.app.workers import purge_account as purge
from test_access_boundaries import access_context  # noqa: F401

PASSWORD = "synthetic-account-deletion-password"


def test_account_deletion_purges_only_owned_workspace(access_context, monkeypatch):
    owned = access_context["workspace"]
    shared = access_context["other_workspace"]
    invoice = access_context["invoice"]
    deleted_keys = []

    # Isolate this lifecycle test from shared Redis rate-limit counters.
    monkeypatch.setattr(account_deletions, "limit", lambda *_args: None)
    monkeypatch.setattr(auth_api, "limit", lambda *_args: None)
    monkeypatch.setattr(purge, "delete_source", deleted_keys.append)

    with engine.begin() as conn:
        owner = execute(
            conn,
            """
            SELECT u.id,u.email
            FROM users u JOIN memberships m ON m.user_id=u.id
            WHERE m.workspace_id=:workspace AND m.role='owner'
            """,
            workspace=owned,
        ).mappings().one()
        user_id, email = owner["id"], owner["email"]
        execute(
            conn,
            "UPDATE users SET password_hash=:hash WHERE id=:user",
            hash=HASHER.hash(PASSWORD),
            user=user_id,
        )
        execute(
            conn,
            """
            INSERT INTO memberships(workspace_id,user_id,role)
            VALUES (:workspace,:user,'member')
            """,
            workspace=shared,
            user=user_id,
        )
        session = start_session(conn, Response(), user_id)

    headers = {"Authorization": f"Bearer {session['access_token']}"}
    deletion_id = None

    try:
        with TestClient(app) as client:
            assert client.get("/api/v1/me", headers=headers).status_code == 200

            rejected = client.request(
                "DELETE",
                "/api/v1/me",
                headers=headers,
                json={"current_password": "wrong-password"},
            )
            assert rejected.status_code == 401, rejected.text
            assert client.get("/api/v1/me", headers=headers).status_code == 200

            deletion = client.request(
                "DELETE",
                "/api/v1/me",
                headers=headers,
                json={"current_password": PASSWORD},
            )
            assert deletion.status_code == 202, deletion.text
            receipt = deletion.json()
            deletion_id = UUID(receipt["deletion_id"])
            receipt_path = f"/api/v1/deletions/{deletion_id}"
            receipt_headers = {"Authorization": f"Bearer {receipt['receipt_token']}"}

            assert client.get("/api/v1/me", headers=headers).status_code == 401
            login = client.post(
                "/api/v1/auth/login", json={"email": email, "password": PASSWORD}
            )
            assert login.status_code == 401, login.text
            assert client.get(receipt_path, headers=receipt_headers).json() == {
                "state": "pending"
            }

            assert purge.purge_account(deletion_id) == "complete"
            assert purge.purge_account(deletion_id) == "complete"
            assert client.get(receipt_path, headers=receipt_headers).json() == {
                "state": "complete"
            }

        assert deleted_keys == [f"access-test/{invoice}"]

        with engine.connect() as conn:
            assert execute(
                conn, "SELECT count(*) FROM users WHERE id=:id", id=user_id
            ).scalar_one() == 0
            assert execute(
                conn, "SELECT count(*) FROM workspaces WHERE id=:id", id=owned
            ).scalar_one() == 0
            assert execute(
                conn, "SELECT count(*) FROM workspaces WHERE id=:id", id=shared
            ).scalar_one() == 1
            assert execute(
                conn, "SELECT count(*) FROM memberships WHERE user_id=:id", id=user_id
            ).scalar_one() == 0
    finally:
        if deletion_id is not None:
            with engine.begin() as conn:
                execute(
                    conn,
                    "DELETE FROM account_deletions WHERE id=:id",
                    id=deletion_id,
                )