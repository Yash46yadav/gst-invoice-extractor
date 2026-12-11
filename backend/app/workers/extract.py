"""Consume scanned invoices, run extraction, and save the original result."""

import io
import json
import logging
import os
import socket
import struct
import subprocess
import time
import zipfile
from contextlib import closing
from dataclasses import asdict
from uuid import uuid4

import httpx
from botocore.exceptions import BotoCoreError, ClientError
from celery import Celery

from backend.app.config import settings
from backend.app.models.db import engine, execute
from backend.app.services.extraction import ExtractionError, assemble, parse, predict
from backend.app.services.render_client import MAX_PAGE, PNG_SIGNATURE, render_archive
from backend.app.services.storage import MAX_FILE, storage
from backend.app.services.validation import validate_for_invoice

cfg = settings()
app = Celery("gst-extraction", broker=cfg.redis_url)
app.conf.update(
    task_default_queue="gst-extraction",
    task_ignore_result=True,
    worker_prefetch_multiplier=1,
    beat_schedule={
        "extract-next": {
            "task": "gst.extract_next",
            "schedule": 10.0,
            "options": {"queue": "gst-extraction", "expires": 10},
        }
    },
)
RETRYABLE = {
    "MODEL_TIMEOUT", "MODEL_OUT_OF_MEMORY", "MODEL_UNAVAILABLE",
    "STORAGE_UNAVAILABLE", "RENDERER_UNAVAILABLE",
}
MAX_ATTEMPTS = 3
LOG = logging.getLogger(__name__)


def claim() -> dict | None:
    """Claim a queued or abandoned extraction using a unique lease."""
    with engine.begin() as conn:
        row = execute(conn, """
            SELECT j.id,j.workspace_id,j.invoice_id,j.extraction_attempts,i.source_key
            FROM jobs j JOIN invoices i ON i.workspace_id=j.workspace_id AND i.id=j.invoice_id
            JOIN workspaces w ON w.id=j.workspace_id
            WHERE j.stage='awaiting_extraction' AND i.deleting_at IS NULL AND w.deleting_at IS NULL
              AND ((j.status='queued' AND j.next_attempt_at<=now())
                OR (j.status='processing' AND j.lease_until<now()))
            ORDER BY j.next_attempt_at,j.id LIMIT 1 FOR UPDATE OF j SKIP LOCKED
        """).mappings().first()
        if not row:
            return None
        job = dict(row)
        job["lease"] = uuid4()
        execute(conn, """
            UPDATE jobs SET status='processing',lease_token=:lease,
              lease_until=now()+interval '12 minutes',extraction_attempts=extraction_attempts+1,
              failure_code=NULL,updated_at=now()
            WHERE workspace_id=:workspace_id AND id=:id
        """, **job)
        return job


def renew(job: dict) -> None:
    """Extend a live lease before each slow operation."""
    with engine.begin() as conn:
        active = execute(conn, """
            UPDATE jobs SET lease_until=now()+interval '12 minutes'
            WHERE workspace_id=:workspace_id AND id=:id AND lease_token=:lease RETURNING id
        """, **job).scalar()
    if not active:
        raise ExtractionError("LEASE_LOST")


def _local_archive(raw: bytes) -> bytes:
    """Run the existing short-lived renderer from the Windows host."""
    name = f"gst-render-{uuid4().hex}"
    command = [
        "docker", "run", "--rm", "--pull=never", "--name", name, "-i",
        "--network=none", "--read-only", "--cap-drop=ALL",
        "--security-opt=no-new-privileges", "--pids-limit=64",
        "--memory=512m", "--cpus=1", "--log-driver=none",
        "gst-renderer:phase4",
    ]
    try:
        result = subprocess.run(command, input=raw, capture_output=True, timeout=75)
    except subprocess.TimeoutExpired:
        try:
            subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired):
            pass
        raise ExtractionError("DOCUMENT_LIMIT") from None
    except OSError:
        raise ExtractionError("RENDERER_UNAVAILABLE") from None

    if result.returncode:
        code = result.stderr.decode(errors="ignore").strip()
        if code in {"CORRUPT_FILE", "PASSWORD_PROTECTED", "DOCUMENT_LIMIT", "MULTIPLE_INVOICES"}:
            raise ExtractionError(code)
        if result.returncode == 137:
            raise ExtractionError("DOCUMENT_LIMIT")
        raise ExtractionError("RENDERER_UNAVAILABLE")
    return result.stdout


def render(raw: bytes, evidence: list[dict] | None = None) -> list[bytes]:
    """Read rendered pages and optional text evidence from either renderer."""
    socket_path = os.environ.get("GST_RENDER_SOCKET")
    content = render_archive(socket_path, raw) if socket_path else _local_archive(raw)

    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            names = archive.namelist()
            if len(names) != len(set(names)):
                raise ExtractionError("RENDERER_UNAVAILABLE")

            page_count = len(names) - int("fields.json" in names)
            if not 1 <= page_count <= 8:
                raise ExtractionError("DOCUMENT_LIMIT")

            images = []
            for page_no in range(1, page_count + 1):
                info = archive.getinfo(f"{page_no}.png")
                if not 24 <= info.file_size <= MAX_PAGE:
                    raise ExtractionError("DOCUMENT_LIMIT")
                png = archive.read(info)
                if not png.startswith(PNG_SIGNATURE):
                    raise ExtractionError("RENDERER_UNAVAILABLE")
                images.append(png)

            if evidence is not None and page_count == 1 and "fields.json" in names:
                fields = archive.getinfo("fields.json")
                if fields.file_size > 160_000:
                    raise ExtractionError("DOCUMENT_LIMIT")
                evidence.append(parse(archive.read(fields).decode("utf-8")))

            return images
    except (KeyError, ValueError, OSError, zipfile.BadZipFile):
        raise ExtractionError("RENDERER_UNAVAILABLE") from None


def _model_client() -> httpx.Client:
    """Open the configured Qwen endpoint when image inference is needed."""
    token = os.environ.get("MODEL_SERVICE_TOKEN", "")
    if len(token) < 32:
        raise ExtractionError("MODEL_UNAVAILABLE")

    return httpx.Client(
        base_url=os.environ.get("MODEL_SERVICE_URL", "http://127.0.0.1:8100"),
        headers={"Authorization": f"Bearer {token}"},
        timeout=httpx.Timeout(660, connect=5),
        trust_env=False,
    )


def _model_failure(job_id: object, attempt: int, started: float, reason: str) -> None:
    """Log bounded model-call diagnostics without request or response content."""
    LOG.warning(
        "model_call_failed job_id=%s attempt=%d elapsed_seconds=%.3f reason=%s",
        job_id, attempt, time.monotonic() - started, reason,
    )


def model_page(
    client: httpx.Client, png: bytes, retry: bool, job_id: object = "unknown", attempt: int = 0,
) -> tuple[str, str]:
    """Send a sanitized page to the configured inference endpoint."""
    started = time.monotonic()
    try:
        response = client.post(
            "/internal/extract-page",
            content=png,
            headers={"Content-Type": "image/png", "X-Retry": str(int(retry))},
        )
    except httpx.TimeoutException:
        _model_failure(job_id, attempt, started, "HTTP_TIMEOUT")
        raise ExtractionError("MODEL_TIMEOUT") from None
    except httpx.HTTPError:
        _model_failure(job_id, attempt, started, "HTTP_ERROR")
        raise ExtractionError("MODEL_UNAVAILABLE") from None

    if response.status_code != 200:
        try:
            payload = response.json()
        except ValueError:
            payload = None
        code = payload.get("code") if isinstance(payload, dict) else None
        if code in (
            "MODEL_OUT_OF_MEMORY", "MODEL_UNAVAILABLE", "DOCUMENT_LIMIT",
            "CORRUPT_FILE", "FORBIDDEN", "UNSUPPORTED_FILE",
        ):
            _model_failure(job_id, attempt, started, "SERVICE_REPORTED_ERROR")
            if code in ("MODEL_OUT_OF_MEMORY", "DOCUMENT_LIMIT", "CORRUPT_FILE"):
                raise ExtractionError(code)
            raise ExtractionError("MODEL_UNAVAILABLE")
        reason = "MODEL_BUSY" if code == "MODEL_BUSY" else "SERVICE_RESPONSE_UNKNOWN"
        _model_failure(job_id, attempt, started, reason)
        raise ExtractionError("MODEL_UNAVAILABLE")

    try:
        payload = response.json()
        version, text = payload["model_version"], payload["text"]
        if not isinstance(version, str) or not isinstance(text, str):
            raise ValueError
        if payload.get("token_limit_hit") is True:
            _model_failure(job_id, attempt, started, "GENERATION_TOKEN_LIMIT")
            raise ExtractionError("MODEL_TIMEOUT")
        if payload.get("time_limit_hit") is True:
            _model_failure(job_id, attempt, started, "GENERATION_TIME_LIMIT")
            raise ExtractionError("MODEL_TIMEOUT")
        return version, text
    except (KeyError, TypeError, ValueError):
        _model_failure(job_id, attempt, started, "INVALID_SERVICE_RESPONSE")
        raise ExtractionError("MODEL_INVALID_OUTPUT") from None


@app.task(name="gst.probe_job")
def probe_job(job_id: str) -> None:
    """Probe a synthetic job and log only response shape diagnostics."""
    with engine.connect() as conn:
        source_key = execute(conn, """
            SELECT i.source_key FROM jobs j JOIN invoices i
              ON i.workspace_id=j.workspace_id AND i.id=j.invoice_id
            JOIN workspaces w ON w.id=i.workspace_id
            WHERE j.id=CAST(:job AS uuid)
              AND i.deleting_at IS NULL AND w.deleting_at IS NULL
        """, job=job_id).scalar()

    if not source_key:
        LOG.warning("synthetic_probe code=JOB_NOT_FOUND")
        return

    try:
        result = storage().get_object(Bucket=cfg.s3_bucket, Key=source_key)
        with closing(result["Body"]) as stream:
            raw = stream.read(MAX_FILE + 1)
        if len(raw) > MAX_FILE:
            raise ExtractionError("DOCUMENT_LIMIT")

        images = render(raw)
        with _model_client() as client:
            response = client.post(
                "/internal/extract-page",
                content=images[0],
                headers={"Content-Type": "image/png", "X-Retry": "0"},
            )
        response.raise_for_status()
        payload = response.json()
        text = payload.get("text", "")
        if not isinstance(text, str):
            raise ExtractionError("MODEL_INVALID_OUTPUT")

        error = "NONE"
        position = -1
        try:
            json.loads(text)
        except json.JSONDecodeError as exc:
            error = "JSON_PARSING"
            position = exc.pos

        LOG.warning(
            "synthetic_probe response_length=%d generated_tokens=%d "
            "token_limit_hit=%s time_limit_hit=%s json_error=%s json_position=%d",
            len(text), int(payload.get("generated_tokens", -1)),
            bool(payload.get("token_limit_hit")), bool(payload.get("time_limit_hit")),
            error, position,
        )
    except Exception as exc:
        LOG.warning("synthetic_probe code=PROBE_FAILED error_type=%s", type(exc).__name__)


def fail(job: dict, code: str) -> None:
    """Record a delayed retry or a terminal dead letter atomically."""
    attempt = job["extraction_attempts"] + 1
    retry = code in RETRYABLE and attempt < MAX_ATTEMPTS
    with engine.begin() as conn:
        updated = execute(conn, """
            UPDATE jobs SET status=:status,failure_code=:code,lease_token=NULL,lease_until=NULL,
              next_attempt_at=now()+make_interval(secs=>:delay),updated_at=now()
            WHERE workspace_id=:workspace_id AND id=:id AND lease_token=:lease RETURNING id
        """, **job, status="queued" if retry else "failed", code=None if retry else code,
            delay=15 * 2 ** min(attempt, 4)).scalar()
        if updated and not retry:
            execute(conn, """
                INSERT INTO dead_letters(workspace_id,job_id,reason_code,attempts)
                VALUES (:workspace_id,:id,:code,:attempt)
            """, **job, code=code, attempt=attempt)


def _predict_image(job: dict, client: httpx.Client, png: bytes) -> tuple[str, dict]:
    def generate(retry: bool) -> tuple[str, str]:
        renew(job)
        return model_page(
            client, png, retry, job_id=job["id"],
            attempt=job["extraction_attempts"] + 1,
        )

    return predict(generate)


def process(job: dict) -> None:
    """Save the first extraction and validation report in one transaction."""
    try:
        result = storage().get_object(Bucket=cfg.s3_bucket, Key=job["source_key"])
        with closing(result["Body"]) as stream:
            raw = stream.read(MAX_FILE + 1)
    except (BotoCoreError, ClientError, OSError):
        raise ExtractionError("STORAGE_UNAVAILABLE") from None
    if len(raw) > MAX_FILE:
        raise ExtractionError("DOCUMENT_LIMIT")

    predictions: list[dict] = []
    images = render(raw, predictions)
    metadata = []
    for page_no, png in enumerate(images, 1):
        width, height = struct.unpack(">II", png[16:24])
        metadata.append({"page_no": page_no, "width": width, "height": height})

    version = "pdf-text-v1"
    if not predictions:
        with _model_client() as client:
            for png in images:
                model_version, prediction = _predict_image(job, client, png)
                if predictions and version != model_version:
                    raise ExtractionError("MODEL_UNAVAILABLE")
                version = model_version
                predictions.append(prediction)

    document, conflicts, reason = assemble(predictions)
    with engine.begin() as conn:
        live = execute(conn, """
            SELECT id FROM jobs WHERE workspace_id=:workspace_id AND id=:id
            AND lease_token=:lease FOR UPDATE
        """, **job).scalar()
        if not live:
            return
        report = validate_for_invoice(conn, job["workspace_id"], job["invoice_id"], document)
        findings = conflicts + [asdict(f) for f in report.findings]
        if reason == "VERIFY_EXTRACTION" and any(f["rule_id"] == "REQUIRED" for f in findings):
            reason = "PARTIAL_EXTRACTION"
        execute(conn, """
            INSERT INTO extraction_results(workspace_id,invoice_id,document,findings,pages,
              reason,model_version,rules_version)
            VALUES (:workspace_id,:invoice_id,CAST(:doc AS jsonb),CAST(:issues AS jsonb),
              CAST(:pages AS jsonb),:reason,:model,:rules)
        """, **job, doc=json.dumps(document), issues=json.dumps(findings),
            pages=json.dumps(metadata), reason=reason, model=version, rules=report.rules_version)
        execute(conn, """
            UPDATE jobs SET status='needs_review',lease_until=NULL,lease_token=NULL,
              failure_code=NULL,updated_at=now()
            WHERE workspace_id=:workspace_id AND id=:id AND lease_token=:lease
        """, **job)


@app.task(name="gst.extract_next")
def extract_next() -> None:
    """Process at most one job per scheduler tick."""
    job = claim()
    if not job:
        return
    try:
        if job["extraction_attempts"] >= MAX_ATTEMPTS:
            LOG.warning(
                "model_call_skipped job_id=%s attempt=%d reason=ATTEMPT_GUARD",
                job["id"], job["extraction_attempts"] + 1,
            )
            raise ExtractionError("MODEL_TIMEOUT")
        process(job)
    except ExtractionError as exc:
        if str(exc) != "LEASE_LOST":
            fail(job, str(exc))
    except (socket.timeout, subprocess.TimeoutExpired):
        fail(job, "RENDERER_UNAVAILABLE")
