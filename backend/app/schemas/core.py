"""Request models for backend operations."""

from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


class Body(BaseModel):
    """Reject unexpected request fields."""

    model_config = ConfigDict(extra="forbid")


class EmailBody(Body):
    """Normalize account email consistently."""

    email: EmailStr

    @field_validator("email")
    @classmethod
    def normalize(cls, value: str) -> str:
        """Apply the application's case-insensitive identity policy."""
        return value.lower()


class Login(EmailBody):
    """Login credentials."""

    password: Annotated[str, Field(min_length=1, max_length=128)]


class Signup(Login):
    """New owner and workspace."""

    password: Annotated[str, Field(min_length=12, max_length=128)]
    workspace_name: Annotated[str, Field(min_length=1, max_length=100, pattern=r"\S")]


class Code(Body):
    """Single-use verification code."""

    code: Annotated[str, Field(pattern=r"^[0-9]{6}$")]


class InviteToken(Body):
    """Opaque invitation credential."""

    invite_token: Annotated[str, Field(min_length=32, max_length=128)]


class Principal(BaseModel):
    """Authenticated user and session family."""

    user_id: UUID
    family_id: UUID