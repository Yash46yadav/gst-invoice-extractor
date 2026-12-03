"""Check readiness errors and ensure scanner outages block extraction."""

from contextlib import nullcontext
from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError
from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy.exc import OperationalError

from backend.app import main
from backend.app.models.db import engine, execute
from backend.app.workers import tasks
from test_access_boundaries import access_context  # noqa: F401


@pytest.mark.parametrize("dependency", ["postgres", "redis", "storage"])
def test_ready_reports_dependency_failure_without_exposing_provider_details(
    dependency, monkeypatch,
):
    marker = "synthetic-private-provider-detail"
    database = Mock()
    database.connect.return_value = nullcontext(Mock())
    redis_client = Mock()
    storage_client = Mock()

    monkeypatch.setattr(main, "engine", database)
    monkeypatch.setattr(main, "execute", Mock())
    monkeypatch.setattr(main, "cache", lambda: redis_client)
    monkeypatch.setattr(main, "storage", lambda: storage_client)

    if dependency == "postgres":
        database.connect.side_effect = OperationalError(
            None, None, RuntimeError(marker)
        )
    elif dependency == "redis":
        redis_client.ping.side_effect = RedisConnectionError(marker)
    else:
        storage_client.head_bucket.side_effect = ClientError(
            {"Error": {"Code": "ServiceUnavailable", "Message": marker}},
            "HeadBucket",
        )

    with TestClient(main.app) as client:
        readiness = client.get("/ready")
        liveness = client.get("/health")

    assert readiness.status_code == 503, readiness.text
    assert readiness.json()["code"] == "DEPENDENCY_UNAVAILABLE"
    assert marker not in readiness.text
    assert readiness.headers.get("x-request-id")
    assert liveness.status_code == 200
    assert liveness.json() == {"status": "alive"}


def test_scanner_outage_requeues_scan_without_releasing_invoice(
    access_context, monkeypatch,
):
    workspace_id = access_context["workspace"]
    invoice_id = access_context["invoice"]

    with engine.begin() as conn:
        job_id = execute(
            conn,
            """
            UPDATE jobs SET status='queued', stage='scan', next_attempt_at=now()
            WHERE workspace_id=:workspace AND invoice_id=:invoice
            RETURNING id
            """,
            workspace=workspace_id,
            invoice=invoice_id,
        ).scalar_one()
        execute(
            conn,
            "INSERT INTO outbox(workspace_id,job_id) VALUES (:workspace,:job)",
            workspace=workspace_id,
            job=job_id,
        )

    def scanner_offline(_key):
        raise OSError("synthetic scanner outage")

    monkeypatch.setattr(tasks, "scan_object", scanner_offline)
    tasks.scan.run(str(workspace_id), str(job_id))

    with engine.connect() as conn:
        row = execute(
            conn,
            """
            SELECT j.status, j.stage, j.attempt_count, j.lease_token,
                   j.next_attempt_at > now() AS retry_scheduled,
                   o.available_at = j.next_attempt_at AS outbox_scheduled
            FROM jobs j
            JOIN outbox o ON o.workspace_id=j.workspace_id AND o.job_id=j.id
            WHERE j.workspace_id=:workspace AND j.id=:job
            """,
            workspace=workspace_id,
            job=job_id,
        ).mappings().one()

    assert row["status"] == "queued"
    assert row["stage"] == "scan"
    assert row["attempt_count"] == 1
    assert row["lease_token"] is None
    assert row["retry_scheduled"]
    assert row["outbox_scheduled"]