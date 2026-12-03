"""Verify that unexpected API errors can be traced without logging secrets."""

import logging

from fastapi.testclient import TestClient

from backend.app.api import auth as auth_api
from backend.app.main import app


def test_unexpected_error_keeps_sensitive_details_private(monkeypatch, caplog):
    marker = "synthetic-secret-in-exception-message"

    def fail_before_login(*_args, **_kwargs):
        raise RuntimeError(marker)

    monkeypatch.setattr(auth_api, "limit", fail_before_login)

    with caplog.at_level(logging.INFO), TestClient(
        app, raise_server_exceptions=False
    ) as client:
        response = client.post(
            "/api/v1/auth/login",
            json={
                "email": "error-privacy-test@example.com",
                "password": "synthetic-password-for-test",
            },
        )

    assert response.status_code == 500
    assert response.json()["code"] == "INTERNAL_ERROR"
    assert marker not in response.text

    request_id = response.headers.get("x-request-id")
    assert request_id, "The error response needs a request ID."

    assert marker not in caplog.text, "Server logs exposed the exception message."
    assert "synthetic-password-for-test" not in caplog.text
    assert request_id in caplog.text, "Server logs need the matching request ID."