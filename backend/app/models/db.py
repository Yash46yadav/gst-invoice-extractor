"""Database access and ID-only audit writes."""

from typing import Any
from uuid import UUID

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection

from backend.app.config import settings

engine = create_engine(
    settings().database_url.get_secret_value(),
    pool_pre_ping=True,
    pool_timeout=5,
    hide_parameters=True,
    connect_args={"connect_timeout": 4, "options": "-c statement_timeout=15000"},
)


def execute(conn: Connection, sql: str, **params: Any) -> Any:
    """Execute application-owned SQL with bound values."""
    return conn.execute(text(sql), params)


def audit(
    conn: Connection,
    action: str,
    request_id: UUID,
    actor: UUID | None = None,
    workspace: UUID | None = None,
    target: UUID | None = None,
) -> None:
    """Write an audit event in the same transaction as its action."""
    execute(
        conn,
        """INSERT INTO audit_events(action,request_id,actor_id,workspace_id,target_id)
           VALUES (:action,:request,:actor,:workspace,:target)""",
        action=action, request=request_id, actor=actor, workspace=workspace, target=target,
    )