"""Check extraction assembly, retry behavior, job persistence and evaluation."""

import ast
import json
import os
import logging
from pathlib import Path
import re
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
from renderer.fields import labeled_fields


def test_printed_total_without_taxes():
    result = labeled_fields("Invoice No: ALT-42\nSubtotal: 85\nTotal: INR 100")
    assert result["invoice_no"] == "ALT-42"
    assert result["totals"] == {"grand_total": "100"}


@pytest.mark.parametrize("lines", ["Subtotal: 100", "Total: 100\nGrand Total: 101"])
def test_missing_or_ambiguous_final_total(lines):
    assert labeled_fields("Invoice No: ALT-42\n" + lines) is None
from jsonschema import Draft202012Validator

from backend.app.services import extraction
from backend.app.services.extraction import ExtractionError, assemble, predict
from backend.app.workers import extract
from evaluation.score import score


def test_partial_and_conflict() -> None:
    doc, issues, reason = assemble([
        {"quality": "readable", "invoice_no": "A1", "currency": "INR", "items": [{"description": "कागज़"}]},
        {"quality": "partial", "invoice_no": "A1", "currency": "USD", "totals": {"grand_total": "118"}},
    ])
    assert doc["currency"]["value"] is None
    assert doc["items"][0]["row_id"] == "p1-r1"
    assert doc["totals"]["grand_total"] == {"value": "118", "confidence": None, "page": 2}
    assert issues[0]["rule_id"] == "PAGE_CONFLICT"
    assert reason == "PARTIAL_EXTRACTION"


def test_unreadable_never_uses_guessed_values() -> None:
    doc, _, reason = assemble([{"quality": "unreadable", "invoice_no": "invented"}])
    assert doc["invoice_no"]["value"] is None
    assert doc["items"] == []
    assert reason == "MANUAL_ENTRY_REQUIRED"


def test_retry_then_repair() -> None:
    generate = Mock(side_effect=[
        ("fixture", "broken"),
        ("fixture", '```json\n{"quality":"partial","invoice_no":"A1"}\n```'),
    ])
    assert predict(generate)[1]["invoice_no"] == "A1"
    assert [call.args[0] for call in generate.call_args_list] == [False, True]


def test_invalid_after_retry() -> None:
    with pytest.raises(ExtractionError, match="MODEL_INVALID_OUTPUT"):
        predict(lambda retry: ("fixture", '{"quality":"partial","extra":1}'))


@pytest.mark.parametrize(
    ("output", "code", "path"),
    [
        ('{"quality":', "JSON_PARSING", "/"),
        ('{"quality":"partial","quality":"readable"}', "DUPLICATE_KEYS", "/quality"),
        ('{"quality":"partial","extra":1}', "PAGE_SCHEMA_VALIDATION", "/extra"),
    ],
)
def test_sanitized_parse_diagnostics(
    caplog: pytest.LogCaptureFixture, output: str, code: str, path: str,
) -> None:
    caplog.set_level(logging.WARNING, logger="backend.app.services.extraction")
    with pytest.raises(ExtractionError, match="MODEL_INVALID_OUTPUT"):
        predict(lambda retry: ("fixture", output))
    assert f"code={code}" in caplog.text
    assert f"paths={path}" in caplog.text
    assert output not in caplog.text


def test_sanitized_assembled_invoice_diagnostic(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch,
) -> None:
    validator = Draft202012Validator({
        "type": "object", "properties": {"invoice_no": {"type": "string"}}
    })
    monkeypatch.setattr(extraction, "contract", lambda: validator)
    caplog.set_level(logging.WARNING, logger="backend.app.services.extraction")
    with pytest.raises(ExtractionError, match="MODEL_INVALID_OUTPUT"):
        assemble([{"quality": "readable", "invoice_no": "TEST-001"}])
    assert "code=ASSEMBLED_INVOICE_VALIDATION" in caplog.text
    assert "paths=/invoice_no" in caplog.text
    assert "TEST-001" not in caplog.text


def test_prompt_example_matches_strict_page_schema() -> None:
    source = (Path(__file__).parents[2] / "model_service" / "main.py").read_text("utf-8")
    tree = ast.parse(source)
    prompt = next(
        ast.literal_eval(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "PROMPT" for target in node.targets)
    )
    match = re.search(r"Schema-valid example with unrelated dummy values:\n({.*})\n", prompt)
    assert match is not None
    example = json.loads(match.group(1))
    assert extraction.parse(match.group(1)) == example
    assert not any(tax in example["items"][0] for tax in extraction.TAXES)
    assert not any(tax in example["totals"] for tax in extraction.TAXES)
    assert "copy its printed amount verbatim" in prompt
    assert "Never calculate or\nadjust grand_total" in prompt
    assert "If the printed final total is absent or unclear, omit grand_total" in prompt
    assert "Never use a taxes wrapper" in prompt
    assert "Never put\ngrand_total, totals, other_charges or round_off inside an item" in prompt


@pytest.mark.parametrize(("quantity", "expected"), [("2", "2"), ("2.5", "2.5")])
def test_numeric_quantity_is_normalized_lexically(quantity: str, expected: str) -> None:
    page = extraction.parse(
        '{"quality":"readable","items":[{"quantity":' + quantity + "}]}"
    )
    assert page["items"][0]["quantity"] == expected


def test_boolean_quantity_remains_invalid() -> None:
    with pytest.raises(ValueError):
        extraction.parse('{"quality":"readable","items":[{"quantity":true}]}')


def test_other_numeric_decimal_field_remains_invalid() -> None:
    with pytest.raises(ValueError):
        extraction.parse('{"quality":"readable","items":[{"unit_price":2.5}]}')


def test_recovers_plain_party_names_and_explicit_inr_amounts() -> None:
    page = extraction.parse(json.dumps({
        "quality": "partial",
        "seller": "Example Seller Pvt. Ltd.",
        "buyer": "Sample Buyer",
        "items": [{
            "description": "Printed item",
            "unit_price": "INR 12.50",
            "taxable_value": "inr 25",
            "cgst": {"rate_pct": "9", "amount": "INR 2.25"},
        }],
        "totals": {"taxable_value": "INR 25", "grand_total": "INR 29.50"},
    }))

    assert page["seller"] == {"name": "Example Seller Pvt. Ltd."}
    assert page["buyer"] == {"name": "Sample Buyer"}
    assert page["items"][0]["unit_price"] == "12.50"
    assert page["items"][0]["taxable_value"] == "25"
    assert page["items"][0]["cgst"] == {"rate_pct": "9", "amount": "2.25"}
    assert page["totals"] == {"taxable_value": "25", "grand_total": "29.50"}


@pytest.mark.parametrize(
    "value", ["USD 10", "₹10", "INR 1,000", "INR about 10", "10 INR", "INR 01"],
)
def test_rejects_unsupported_or_ambiguous_amounts(value: str) -> None:
    with pytest.raises(ValueError):
        extraction.parse(json.dumps({
            "quality": "partial", "totals": {"grand_total": value},
        }))


def test_scalar_tax_value_remains_invalid() -> None:
    with pytest.raises(ValueError):
        extraction.parse(json.dumps({
            "quality": "partial", "items": [{"cgst": "INR 9"}],
        }))


def test_identifier_like_party_scalar_remains_invalid() -> None:
    with pytest.raises(ValueError):
        extraction.parse(json.dumps({
            "quality": "partial", "seller": "29ABCDE1234F1Z5",
        }))


def test_misplaced_item_totals_are_removed_with_finding() -> None:
    page = extraction.parse('{"quality":"readable","items":[{"description":"x","grand_total":"100","other_charges":"2","taxes":{"cgst":"9"}}]}')
    assert "grand_total" not in page["items"][0]
    assert page["_review_findings"][0]["path"] == "/items/0"


def test_unrelated_item_unknown_key_is_rejected() -> None:
    with pytest.raises(ValueError):
        extraction.parse('{"quality":"readable","items":[{"description":"x","mystery":"1"}]}')


def test_missing_invoice_total_stays_blank() -> None:
    page = extraction.parse('{"quality":"readable","items":[{"description":"x"}]}')
    assert page.get("totals") is None


@pytest.mark.parametrize(
    ("response", "code"),
    [(503, "MODEL_OUT_OF_MEMORY"), (503, "MODEL_UNAVAILABLE"), (413, "DOCUMENT_LIMIT")],
)
def test_model_errors(response: int, code: str) -> None:
    client = httpx.Client(
        base_url="http://fixture",
        transport=httpx.MockTransport(lambda req: httpx.Response(response, json={"code": code})),
    )
    with client, pytest.raises(ExtractionError, match=code):
        extract.model_page(client, b"fixture", False)


def test_model_timeout() -> None:
    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("fixture")

    with httpx.Client(base_url="http://fixture", transport=httpx.MockTransport(timeout)) as client:
        with pytest.raises(ExtractionError, match="MODEL_TIMEOUT"):
            extract.model_page(client, b"fixture", False)


@pytest.mark.parametrize(
    ("response", "reason", "code"),
    [
        (httpx.Response(503, json={"code": "MODEL_BUSY"}), "MODEL_BUSY", "MODEL_UNAVAILABLE"),
        (httpx.Response(503, json={"code": "PRIVATE_DETAIL"}),
         "SERVICE_RESPONSE_UNKNOWN", "MODEL_UNAVAILABLE"),
    ],
)
def test_model_service_failure_diagnostics_are_bounded(
    response: httpx.Response, reason: str, code: str,
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = iter((10.0, 12.5))
    monkeypatch.setattr(extract.time, "monotonic", lambda: next(clock))
    caplog.set_level(logging.WARNING, logger=extract.__name__)
    with httpx.Client(
        base_url="http://fixture",
        transport=httpx.MockTransport(lambda request: response),
    ) as client, pytest.raises(ExtractionError, match=code):
        extract.model_page(client, b"private image bytes", False, "job-safe", 2)

    assert (
        f"model_call_failed job_id=job-safe attempt=2 elapsed_seconds=2.500 reason={reason}"
        in caplog.text
    )
    assert "PRIVATE_DETAIL" not in caplog.text
    assert "private image bytes" not in caplog.text
    assert caplog.text.count("model_call_failed") == 1


def test_http_timeout_diagnostic_preserves_failure_code(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch,
) -> None:
    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("private timeout detail")

    clock = iter((20.0, 21.25))
    monkeypatch.setattr(extract.time, "monotonic", lambda: next(clock))
    caplog.set_level(logging.WARNING, logger=extract.__name__)
    with httpx.Client(
        base_url="http://fixture", transport=httpx.MockTransport(timeout)
    ) as client, pytest.raises(ExtractionError, match="MODEL_TIMEOUT"):
        extract.model_page(client, b"private image bytes", False, "job-timeout", 1)

    assert "job_id=job-timeout attempt=1 elapsed_seconds=1.250 reason=HTTP_TIMEOUT" in caplog.text
    assert "private timeout detail" not in caplog.text
    assert caplog.text.count("model_call_failed") == 1


@pytest.mark.parametrize(
    ("limit", "reason"),
    [("token_limit_hit", "GENERATION_TOKEN_LIMIT"),
     ("time_limit_hit", "GENERATION_TIME_LIMIT")],
)
def test_truncated_model_output_is_timeout(
    limit: str, reason: str, caplog: pytest.LogCaptureFixture,
) -> None:
    payload = {"model_version": "fixture", "text": "partial", limit: True}
    caplog.set_level(logging.WARNING, logger=extract.__name__)
    with httpx.Client(
        base_url="http://fixture",
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json=payload)),
    ) as client:
        with pytest.raises(ExtractionError, match="MODEL_TIMEOUT"):
            extract.model_page(client, b"fixture", False, "job-limit", 3)
    assert f"job_id=job-limit attempt=3" in caplog.text
    assert f"reason={reason}" in caplog.text
    assert caplog.text.count("model_call_failed") == 1


def test_attempt_guard_has_distinct_diagnostic(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch,
) -> None:
    job = {"id": "guarded-job", "extraction_attempts": extract.MAX_ATTEMPTS}
    process = Mock()
    failed = Mock()
    monkeypatch.setattr(extract, "claim", lambda: job)
    monkeypatch.setattr(extract, "process", process)
    monkeypatch.setattr(extract, "fail", failed)
    caplog.set_level(logging.WARNING, logger=extract.__name__)

    extract.extract_next()

    process.assert_not_called()
    failed.assert_called_once_with(job, "MODEL_TIMEOUT")
    assert "model_call_skipped job_id=guarded-job attempt=4 reason=ATTEMPT_GUARD" in caplog.text
    assert "model_call_failed" not in caplog.text


def test_evaluation_counts_partial_predictions() -> None:
    truth, _, _ = assemble([{"quality": "readable", "invoice_no": "A1",
                              "items": [{"description": "Paper"}]}])
    pred, _, _ = assemble([{"quality": "partial", "invoice_no": "A1"}])
    result = score([{"expected": truth, "predicted": pred}])
    assert result["field_accuracy"] == 0.5
    assert result["missing_rows"] == 1
    assert result["zero_edit_rate"] == 0


def test_database_result_and_idempotency(monkeypatch: pytest.MonkeyPatch) -> None:
    from io import BytesIO

    from backend.app.models.db import engine, execute

    w, i, j, lease = (uuid4() for _ in range(4))
    args = {"w": w, "i": i, "j": j, "lease": lease}
    with engine.begin() as conn:
        execute(conn, "INSERT INTO workspaces(id,name) VALUES (:w,'phase4-test')", **args)
        execute(conn, """
            INSERT INTO invoices(id,workspace_id,file_sha256,media_type,byte_size,source_key)
            VALUES (:i,:w,:sha,'image/png',1,:key)
        """, **args, sha=os.urandom(32), key=f"test/{i}")
        execute(conn, """
            INSERT INTO jobs(id,workspace_id,invoice_id,status,stage,lease_token,lease_until)
            VALUES (:j,:w,:i,'processing','awaiting_extraction',:lease,now()+interval '12 minutes')
        """, **args)
    job = {"id": j, "workspace_id": w, "invoice_id": i, "source_key": f"test/{i}",
           "lease": lease, "extraction_attempts": 0}
    monkeypatch.setenv("MODEL_SERVICE_TOKEN", "x" * 48)
    store = Mock()
    store.get_object.side_effect = lambda **kwargs: {"Body": BytesIO(b"x")}
    monkeypatch.setattr(extract, "storage", lambda: store)
    monkeypatch.setattr(extract, "render", lambda raw, evidence: [bytes(16) + b"\0\0\0\x10" * 2])
    monkeypatch.setattr(
        extract, "model_page",
        lambda *args, **kwargs: ("fixture", '{"quality":"unreadable"}'),
    )
    try:
        extract.process(job)
        with pytest.raises(ExtractionError, match="LEASE_LOST"):
            extract.process(job)
        with engine.connect() as conn:
            row = execute(conn, """
                SELECT j.status,r.reason,r.model_version FROM jobs j JOIN extraction_results r
                ON r.workspace_id=j.workspace_id AND r.invoice_id=j.invoice_id
                WHERE j.workspace_id=:w AND j.id=:j
            """, **args).one()
            assert tuple(row) == ("needs_review", "MANUAL_ENTRY_REQUIRED", "fixture")
    finally:
        with engine.begin() as conn:
            execute(conn, "DELETE FROM workspaces WHERE id=:w", w=w)
