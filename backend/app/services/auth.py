"""Password hashing, JWTs, refresh rotation and workspace authorization."""

import secrets
from datetime import datetime, timedelta, timezone
from hmac import compare_digest
from uuid import UUID, uuid4

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Request, Response
from sqlalchemy.engine import Connection

from backend.app.config import settings
from backend.app.models.db import engine, execute
from backend.app.schemas.core import Principal
from backend.app.services.common import Problem, digest, missing

HASHER = PasswordHasher()
DUMMY_HASH = HASHER.hash(secrets.token_urlsafe(32))
COOKIE = "gst_refresh"
COOKIE_PATH = "/api/v1/auth"
ISSUER = "gst-invoice-api"
AUDIENCE = "gst-web"


def denied() -> Problem:
    """Return a generic session error."""
    return Problem(401, "SESSION_EXPIRED", "Your session expired. Sign in again.")


def valid_password(stored: str, password: str) -> bool:
    """Verify an Argon2id password hash."""
    try:
        return HASHER.verify(stored, password)
    except (VerificationError, InvalidHashError):
        return False


def lock_active_user(conn: Connection, user_id: UUID) -> None:
    """Coordinate session and workspace operations with account deletion."""
    active = execute(
        conn,
        """
        SELECT id FROM users
        WHERE id=:user AND deleting_at IS NULL
        FOR SHARE
        """,
        user=user_id,
    ).scalar_one_or_none()
    if active is None:
        raise denied()


def principal(request: Request) -> Principal:
    """Check the access token and its live session family."""
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer":
        raise denied()
    try:
        claims = jwt.decode(
            token, settings().jwt_secret, algorithms=["HS256"],
            audience=AUDIENCE, issuer=ISSUER,
            options={"require": ["exp", "iat", "sub", "sid", "jti"]},
        )
        user = Principal(user_id=UUID(claims["sub"]), family_id=UUID(claims["sid"]))
    except (jwt.PyJWTError, ValueError, TypeError, AttributeError):
        raise denied() from None

    with engine.connect() as conn:
        active = execute(
            conn,
            """
            SELECT 1 FROM session_families f
            JOIN users u ON u.id=f.user_id
            WHERE f.id=:family AND f.user_id=:user AND u.deleting_at IS NULL
              AND f.revoked_at IS NULL AND f.expires_at>now()
            """,
            family=user.family_id, user=user.user_id,
        ).scalar()
    if not active:
        raise denied()
    return user


def membership(conn: Connection, workspace: UUID, user: UUID, owner: bool = False) -> str:
    """Check active membership within the protected operation's transaction."""
    lock_active_user(conn, user)
    role = execute(
        conn,
        """
        SELECT m.role FROM memberships m JOIN workspaces w ON w.id=m.workspace_id
        WHERE m.workspace_id=:workspace AND m.user_id=:user AND w.deleting_at IS NULL
        FOR SHARE OF m,w
        """,
        workspace=workspace, user=user,
    ).scalar()
    if role is None:
        raise missing()
    if owner and role != "owner":
        raise Problem(403, "FORBIDDEN", "Only the workspace owner can perform this action.")
    return str(role)


def issue(conn: Connection, response: Response, user: UUID, family: UUID) -> dict:
    """Issue access, refresh and CSRF credentials for one family."""
    now = datetime.now(timezone.utc)
    refresh = secrets.token_urlsafe(48)
    execute(
        conn,
        "INSERT INTO refresh_sessions(token_hash,family_id) VALUES (:token,:family)",
        token=digest("refresh", refresh), family=family,
    )
    access = jwt.encode(
        {
            "sub": str(user), "sid": str(family), "jti": str(uuid4()),
            "iss": ISSUER, "aud": AUDIENCE, "iat": now,
            "exp": now + timedelta(minutes=10),
        },
        settings().jwt_secret, algorithm="HS256",
    )
    response.set_cookie(
        COOKIE, refresh, max_age=14 * 86400, httponly=True,
        secure=settings().cookie_secure, samesite="strict", path=COOKIE_PATH,
    )
    return {
        "access_token": access,
        "expires_in": 600,
        "csrf_token": digest("csrf", refresh).hex(),
    }


def start_session(conn: Connection, response: Response, user: UUID) -> dict:
    """Create a session family for an account that is active at issuance."""
    lock_active_user(conn, user)
    family = execute(
        conn,
        "INSERT INTO session_families(user_id) VALUES (:user) RETURNING id",
        user=user,
    ).scalar_one()
    return issue(conn, response, user, family)


def rotate_or_logout(request: Request, response: Response, logout: bool) -> dict:
    """Serialize refresh rotation and commit revocation before reporting replay."""
    refresh = request.cookies.get(COOKIE, "")
    csrf = request.headers.get("x-csrf-token", "")
    if not refresh or len(refresh) > 128:
        raise denied()
    if request.headers.get("origin") != settings().web_origin or not compare_digest(
        csrf.encode(), digest("csrf", refresh).hex().encode()
    ):
        raise Problem(403, "FORBIDDEN", "The session security check failed.")

    token_hash = digest("refresh", refresh)
    replay = False
    result = {}

    with engine.begin() as conn:
        user_id = execute(
            conn,
            """
            SELECT f.user_id FROM session_families f JOIN refresh_sessions r
              ON r.family_id=f.id
            WHERE r.token_hash=:token AND f.revoked_at IS NULL AND f.expires_at>now()
            """,
            token=token_hash,
        ).scalar_one_or_none()
        if user_id is None:
            raise denied()

        lock_active_user(conn, user_id)
        family_id = execute(
            conn,
            """
            SELECT f.id FROM session_families f JOIN refresh_sessions r
              ON r.family_id=f.id
            WHERE r.token_hash=:token AND f.user_id=:user AND f.revoked_at IS NULL
              AND f.expires_at>now()
            FOR UPDATE OF f
            """,
            token=token_hash, user=user_id,
        ).scalar_one_or_none()
        if family_id is None:
            raise denied()

        consumed = execute(
            conn,
            "SELECT consumed_at FROM refresh_sessions WHERE token_hash=:token",
            token=token_hash,
        ).scalar_one()
        replay = consumed is not None
        if replay or logout:
            execute(
                conn,
                "UPDATE session_families SET revoked_at=now() WHERE id=:id",
                id=family_id,
            )
        else:
            execute(
                conn,
                "UPDATE refresh_sessions SET consumed_at=now() WHERE token_hash=:token",
                token=token_hash,
            )
            result = issue(conn, response, user_id, family_id)

    if replay:
        raise denied()
    if logout:
        response.delete_cookie(COOKIE, path=COOKIE_PATH)
    return result