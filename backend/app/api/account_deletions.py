"""Request account deletion after password confirmation."""

from hashlib import sha256
from secrets import token_urlsafe
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from backend.app.config import settings
from backend.app.models.db import audit, engine, execute
from backend.app.schemas.core import Principal
from backend.app.services.auth import COOKIE, COOKIE_PATH, denied, principal, valid_password
from backend.app.services.common import Problem, limit

router = APIRouter(prefix="/api/v1")


class AccountDeletionRequest(BaseModel):
    """Require the current password before disabling the account."""

    model_config = ConfigDict(extra="forbid", strict=True)
    current_password: str = Field(min_length=1, max_length=128, repr=False)


@router.delete("/me", status_code=202)
def request_account_deletion(
    body: AccountDeletionRequest,
    request: Request,
    response: Response,
    user: Annotated[Principal, Depends(principal)],
) -> dict:
    """Disable access and record a pending account purge atomically."""
    limit("account-delete", str(user.user_id), 5, 900)
    deletion_id = uuid4()
    token = token_urlsafe(32)

    with engine.begin() as conn:
        password_hash = execute(
            conn,
            """
            SELECT password_hash FROM users
            WHERE id=:user AND deleting_at IS NULL
            FOR UPDATE
            """,
            user=user.user_id,
        ).scalar_one_or_none()
        if password_hash is None:
            raise denied()
        if not valid_password(password_hash, body.current_password):
            raise Problem(401, "INVALID_CREDENTIALS", "The current password is incorrect.")

        execute(
            conn,
            "UPDATE users SET deleting_at=now() WHERE id=:user",
            user=user.user_id,
        )
        execute(
            conn,
            """
            UPDATE workspaces w SET deleting_at=now()
            WHERE w.deleting_at IS NULL AND EXISTS (
                SELECT 1 FROM memberships m
                WHERE m.workspace_id=w.id AND m.user_id=:user AND m.role='owner'
            )
            """,
            user=user.user_id,
        )
        execute(
            conn,
            """
            UPDATE session_families SET revoked_at=now()
            WHERE user_id=:user AND revoked_at IS NULL
            """,
            user=user.user_id,
        )
        execute(
            conn,
            """
            INSERT INTO account_deletions(id,user_id,receipt_hash,receipt_expires_at)
            VALUES (:id,:user,:digest,now()+interval '24 hours')
            """,
            id=deletion_id, user=user.user_id,
            digest=sha256(token.encode()).digest(),
        )
        audit(conn, "delete", request.state.rid, user.user_id, target=user.user_id)

    response.delete_cookie(
        COOKIE,
        path=COOKIE_PATH,
        secure=settings().cookie_secure,
        httponly=True,
        samesite="strict",
    )
    return {"deletion_id": deletion_id, "receipt_token": token}