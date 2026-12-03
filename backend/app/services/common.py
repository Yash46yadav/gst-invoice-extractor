"""Shared errors, cache access and request limits."""

import hashlib
import hmac
from functools import lru_cache

from redis import Redis

from backend.app.config import settings


class Problem(Exception):
    """Public error containing only safe display text."""

    def __init__(self, status: int, code: str, message: str, details: dict | None = None) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.message = message
        self.details = details or {}

    def body(self) -> dict:
        """Return the standard error envelope."""
        return {"code": self.code, "message": self.message, "details": self.details}


@lru_cache
def cache() -> Redis:
    """Create a bounded-time Redis client."""
    return Redis.from_url(
        settings().redis_url, socket_connect_timeout=3, socket_timeout=3
    )


def digest(purpose: str, value: str) -> bytes:
    """Compute a domain-separated keyed digest."""
    return hmac.digest(
        settings().jwt_secret.encode(), f"{purpose}:{value}".encode(), "sha256"
    )


def limit(scope: str, identity: str, maximum: int, seconds: int) -> None:
    """Apply an atomic fixed-window limit without storing raw identifiers."""
    key = hashlib.sha256(digest(scope, identity)).hexdigest()
    count = cache().eval(
        """local n=redis.call('INCR',KEYS[1])
           if n==1 then redis.call('EXPIRE',KEYS[1],ARGV[1]) end
           return n""",
        1, f"limit:{scope}:{key}", seconds,
    )
    if int(count) > maximum:
        raise Problem(429, "RATE_LIMITED", "Too many requests. Try again later.")


def unavailable() -> Problem:
    """Return a retryable dependency error."""
    return Problem(503, "DEPENDENCY_UNAVAILABLE", "Service temporarily unavailable. Please retry.")


def missing() -> Problem:
    """Hide inaccessible and absent resources behind the same response."""
    return Problem(404, "NOT_FOUND", "This item could not be found.")
