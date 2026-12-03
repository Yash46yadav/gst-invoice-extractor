"""FastAPI entry point and HTTP boundary."""

import json
import logging
from uuid import uuid4

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from redis.exceptions import RedisError
from sqlalchemy.exc import OperationalError, TimeoutError as PoolTimeout
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from backend.app.api.auth import router as auth_router
from backend.app.api.invoices import router as invoice_router
from backend.app.config import settings
from backend.app.models.db import engine, execute
from backend.app.services.common import Problem, cache, unavailable
from backend.app.services.storage import storage

LOG = logging.getLogger("uvicorn.error")
MAX_BODY = 101_000_000
DEPENDENCIES = (OperationalError, PoolTimeout, RedisError, BotoCoreError, ClientError)


class RequestBoundary:
    """Bound body bytes, set response headers and log safe request metadata."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        rid = uuid4()
        scope.setdefault("state", {})["rid"] = rid
        used = 0
        started = False
        over = False
        upload = scope["method"] == "POST" and scope["path"].endswith("/invoices")
        maximum = MAX_BODY if upload else 64 * 1024

        async def bounded() -> Message:
            nonlocal used, over
            message = await receive()
            used += len(message.get("body", b""))
            if used > maximum:
                over = True
                raise Problem(413, "FILE_TOO_LARGE", "The request exceeds the upload limit.")
            return message

        async def output(message: Message) -> None:
            nonlocal started
            if over and not started:
                if message["type"] != "http.response.start":
                    return
                response = JSONResponse(
                    Problem(413, "FILE_TOO_LARGE", "The request exceeds the upload limit.").body(),
                    status_code=413,
                )
                over_headers = list(response.raw_headers)
                over_headers.append((b"x-request-id", str(rid).encode()))
                await send({
                    "type": "http.response.start",
                    "status": 413,
                    "headers": over_headers,
                })
                await send({"type": "http.response.body", "body": response.body})
                started = True
                return

            if over and started:
                return

            if message["type"] == "http.response.start":
                started = True
                headers = list(message.get("headers", []))
                headers.extend([
                    (b"x-request-id", str(rid).encode()),
                    (b"x-content-type-options", b"nosniff"),
                    (b"x-frame-options", b"DENY"),
                    (b"cache-control", b"no-store"),
                    (b"referrer-policy", b"no-referrer"),
                ])
                message["headers"] = headers
                LOG.info(json.dumps({
                    "request_id": str(rid),
                    "status": message["status"],
                }))
            await send(message)

        try:
            raw = dict(scope["headers"]).get(b"content-length")
            if raw is not None and (not raw.isdigit() or len(raw) > 12):
                raise Problem(400, "INVALID_REQUEST", "Invalid content length.")
            if raw and int(raw) > maximum:
                raise Problem(413, "FILE_TOO_LARGE", "The request exceeds the upload limit.")
            await self.app(scope, bounded, output)
        except Exception as exc:
            if started or not isinstance(exc, Problem):
                LOG.error(json.dumps({
                    "event": "request_failed",
                    "request_id": str(rid),
                    "exception_type": type(exc).__name__,
                    "response_started": started,
                }))

            if started:
                raise RuntimeError("HTTP response interrupted.") from None

            error = exc if isinstance(exc, Problem) else Problem(
                500,
                "INTERNAL_ERROR",
                "Something went wrong. Use the request ID when contacting support.",
            )
            await JSONResponse(error.body(), status_code=error.status)(
                scope, receive, output
            )


app = FastAPI(title="GST Invoice API", version="0.2.0", debug=False)
app.include_router(auth_router)
app.include_router(invoice_router)


@app.exception_handler(Problem)
async def public_error(request: Request, exc: Problem) -> JSONResponse:
    """Return a safe domain error."""
    return JSONResponse(exc.body(), status_code=exc.status)


@app.exception_handler(RequestValidationError)
async def invalid_input(request: Request, exc: RequestValidationError) -> JSONResponse:
    """Avoid exposing rejected values in validation errors."""
    return JSONResponse(
        Problem(422, "INVALID_REQUEST", "Check the request fields.").body(),
        status_code=422,
    )


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
    """Normalize routing and malformed multipart errors."""
    code = "NOT_FOUND" if exc.status_code == 404 else "INVALID_REQUEST"
    message = "This item could not be found." if exc.status_code == 404 else "Check the request format."
    return JSONResponse(Problem(exc.status_code, code, message).body(), status_code=exc.status_code)


async def dependency_error(request: Request, exc: Exception) -> JSONResponse:
    """Return a retriable dependency failure without provider details."""
    return JSONResponse(unavailable().body(), status_code=503)


for dependency_type in DEPENDENCIES:
    app.add_exception_handler(dependency_type, dependency_error)


@app.get("/health")
def health() -> dict:
    """Report process liveness."""
    return {"status": "alive"}


@app.get("/ready")
def ready() -> dict:
    """Check schema availability, Redis and access to the private bucket."""
    with engine.connect() as conn:
        execute(conn, "SELECT id FROM jobs LIMIT 0")
    cache().ping()
    storage().head_bucket(Bucket=settings().s3_bucket)
    return {"status": "ready"}


app.add_middleware(RequestBoundary)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings().web_origin],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "X-CSRF-Token"],
    expose_headers=["X-Request-ID"],
)