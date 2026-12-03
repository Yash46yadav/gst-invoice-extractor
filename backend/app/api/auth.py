"""Authentication, membership and verification endpoints."""

import secrets
from email.message import EmailMessage
from hmac import compare_digest
from smtplib import SMTP, SMTPException
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.engine import Connection

from backend.app.config import settings
from backend.app.models.db import audit, engine, execute
from backend.app.schemas.core import Code, EmailBody, InviteToken, Login, Principal, Signup
from backend.app.services.auth import (
    DUMMY_HASH, HASHER, membership, principal, rotate_or_logout, start_session,
    valid_password,
)
from backend.app.services.common import Problem, digest, limit, missing, unavailable

router = APIRouter(prefix="/api/v1")
W = "/workspaces/{workspace_id}"


def workspaces(conn: Connection, user: UUID) -> list[dict]:
    """List active workspaces visible to a user."""
    rows = execute(
        conn,
        """SELECT w.id,w.name,m.role FROM workspaces w JOIN memberships m
           ON m.workspace_id=w.id WHERE m.user_id=:user AND w.deleting_at IS NULL
           ORDER BY w.name,w.id""",
        user=user,
    ).mappings()
    return [dict(row) for row in rows]


def ip(request: Request) -> str:
    """Use the direct peer address for local rate limiting."""
    return request.client.host if request.client else "unknown"


@router.post("/auth/signup", status_code=201)
def signup(body: Signup, request: Request, response: Response) -> dict:
    """Create the owner, workspace and first session atomically."""
    limit("signup", ip(request), 10, 3600)
    password_hash = HASHER.hash(body.password)
    with engine.begin() as conn:
        user = execute(
            conn, """INSERT INTO users(email,password_hash) VALUES (:email,:password)
                     ON CONFLICT(email) DO NOTHING RETURNING id""",
            email=body.email, password=password_hash,
        ).scalar()
        if user is None:
            raise Problem(409, "SIGNUP_UNAVAILABLE", "This account could not be created.")
        workspace = execute(
            conn, "INSERT INTO workspaces(name) VALUES (:name) RETURNING id",
            name=body.workspace_name.strip(),
        ).scalar_one()
        execute(conn, "INSERT INTO memberships VALUES (:workspace,:user,'owner')",
                workspace=workspace, user=user)
        audit(conn, "signup", request.state.rid, user, workspace)
        return {"user_id": user, "workspace_id": workspace, **start_session(conn, response, user)}


@router.post("/auth/login")
def login(body: Login, request: Request, response: Response) -> dict:
    """Authenticate and create a fresh session family."""
    limit("login-ip", ip(request), 60, 900)
    limit("login-email", body.email, 12, 900)
    with engine.begin() as conn:
        row = execute(conn, "SELECT id,password_hash FROM users WHERE email=:email",
                      email=body.email).mappings().first()
        verified = valid_password(row["password_hash"] if row else DUMMY_HASH, body.password)
        if row and verified:
            user = row["id"]
            audit(conn, "login", request.state.rid, user)
            return {"user_id": user, "workspaces": workspaces(conn, user),
                    **start_session(conn, response, user)}
        audit(conn, "login_failed", request.state.rid)
    raise Problem(401, "INVALID_CREDENTIALS", "Email or password is incorrect.")


@router.post("/auth/refresh")
def refresh(request: Request, response: Response) -> dict:
    """Rotate an active session."""
    return rotate_or_logout(request, response, False)


@router.post("/auth/logout", status_code=204)
def logout(request: Request) -> Response:
    """Revoke the current session family."""
    response = Response(status_code=204)
    rotate_or_logout(request, response, True)
    return response


@router.get("/me")
def me(user: Principal = Depends(principal)) -> dict:
    """Return the signed-in user's profile."""
    with engine.connect() as conn:
        email = execute(conn, "SELECT email FROM users WHERE id=:id", id=user.user_id).scalar_one()
        return {"id": user.user_id, "email": email, "workspaces": workspaces(conn, user.user_id)}


@router.post("/auth/email-verifications", status_code=202)
def send_code(user: Principal = Depends(principal)) -> dict:
    """Send an expiring code to the authenticated account's own email."""
    limit("verification", str(user.user_id), 3, 600)
    code = f"{secrets.randbelow(1_000_000):06d}"
    with engine.begin() as conn:
        email = execute(conn, "SELECT email FROM users WHERE id=:id FOR UPDATE",
                        id=user.user_id).scalar_one()
        execute(
            conn,
            """INSERT INTO email_challenges(user_id,code_hash,expires_at)
               VALUES (:id,:code,now()+interval '10 minutes')
               ON CONFLICT(user_id) DO UPDATE SET code_hash=excluded.code_hash,
               expires_at=excluded.expires_at,attempts=0""",
            id=user.user_id, code=digest(f"verify:{user.user_id}", code),
        )
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = settings().smtp_from, email, "GST verification"
        msg.set_content(f"Your verification code is {code}. It expires in 10 minutes.")
        try:
            with SMTP(settings().smtp_host, settings().smtp_port, timeout=5) as smtp:
                smtp.send_message(msg)
        except (OSError, SMTPException):
            raise unavailable() from None
    return {"sent": True}


@router.post("/auth/email-verifications/confirm", status_code=204)
def verify(body: Code, user: Principal = Depends(principal)) -> Response:
    """Verify a code and persist failed attempts."""
    with engine.begin() as conn:
        row = execute(
            conn, """SELECT code_hash FROM email_challenges WHERE user_id=:id
                     AND expires_at>now() AND attempts<5 FOR UPDATE""", id=user.user_id,
        ).mappings().first()
        if row and compare_digest(bytes(row["code_hash"]), digest(f"verify:{user.user_id}", body.code)):
            execute(conn, "UPDATE users SET email_verified_at=now() WHERE id=:id", id=user.user_id)
            execute(conn, "DELETE FROM email_challenges WHERE user_id=:id", id=user.user_id)
            return Response(status_code=204)
        if row:
            execute(conn, "UPDATE email_challenges SET attempts=attempts+1 WHERE user_id=:id",
                    id=user.user_id)
    raise Problem(422, "INVALID_CODE", "The code is incorrect or expired.")


@router.post(W + "/invites", status_code=201)
def invite(workspace_id: UUID, body: EmailBody, user: Principal = Depends(principal)) -> dict:
    """Issue a one-time invitation bound to an email address."""
    token = secrets.token_urlsafe(32)
    with engine.begin() as conn:
        membership(conn, workspace_id, user.user_id, owner=True)
        row = execute(
            conn, """INSERT INTO invites(workspace_id,email,token_hash,expires_at)
                     VALUES (:w,:email,:token,now()+interval '48 hours')
                     RETURNING id AS invite_id,expires_at""",
            w=workspace_id, email=body.email, token=digest("invite", token),
        ).mappings().one()
        return {**row, "invite_token": token}


@router.post("/invites/accept")
def accept(body: InviteToken, user: Principal = Depends(principal)) -> dict:
    """Accept an invitation using an account with matching verified email."""
    with engine.begin() as conn:
        w = execute(
            conn, """UPDATE invites i SET used_at=now() FROM users u,workspaces w
                     WHERE i.token_hash=:token AND i.used_at IS NULL AND i.expires_at>now()
                     AND w.id=i.workspace_id AND w.deleting_at IS NULL AND u.id=:u
                     AND u.email=i.email AND u.email_verified_at IS NOT NULL
                     RETURNING i.workspace_id""",
            token=digest("invite", body.invite_token), u=user.user_id,
        ).scalar()
        if w is None:
            raise Problem(403, "INVITE_UNAVAILABLE", "Verify the invited email or request a new invite.")
        execute(conn, """INSERT INTO memberships VALUES (:w,:u,'member')
                         ON CONFLICT(workspace_id,user_id) DO NOTHING""", w=w, u=user.user_id)
        return {"workspace_id": w, "role": membership(conn, w, user.user_id)}


@router.get(W + "/members")
def members(workspace_id: UUID, user: Principal = Depends(principal)) -> dict:
    """List members for the workspace owner."""
    with engine.begin() as conn:
        membership(conn, workspace_id, user.user_id, owner=True)
        rows = execute(conn, """SELECT u.id AS user_id,u.email,m.role FROM memberships m
                                JOIN users u ON u.id=m.user_id WHERE m.workspace_id=:w
                                ORDER BY u.email""", w=workspace_id).mappings()
        return {"items": [dict(row) for row in rows]}


@router.delete(W + "/members/{user_id}", status_code=204)
def remove(workspace_id: UUID, user_id: UUID, user: Principal = Depends(principal)) -> Response:
    """Remove a member while preserving the workspace owner."""
    with engine.begin() as conn:
        membership(conn, workspace_id, user.user_id, owner=True)
        removed = execute(conn, """DELETE FROM memberships WHERE workspace_id=:w
                                   AND user_id=:u AND role='member' RETURNING user_id""",
                          w=workspace_id, u=user_id).scalar()
        if removed is None:
            raise missing()
    return Response(status_code=204)