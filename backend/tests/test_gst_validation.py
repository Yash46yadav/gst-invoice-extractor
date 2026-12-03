"""Phase 3 rule tests and a rollback-only PostgreSQL integration test."""

from copy import deepcopy
from hashlib import sha256
from typing import Any
from uuid import uuid4

import pytest

from backend.app.validators.engine import InvalidDocument, checksum, validate


def evidence(value: str | None) -> dict[str, Any]:
    """Create a Phase 1 scalar with synthetic evidence."""
    return {
        "value": value,
        "confidence": 0.99 if value is not None else None,
        "page": 1 if value is not None else None,
    }


def party(state: str) -> dict[str, Any]:
    """Create a synthetic party with a valid regular GSTIN."""
    prefix = state + "AAPFU0939F1Z"
    return {
        "name": evidence("Demo Supplies"),
        "gstin": evidence(prefix + checksum(prefix)),
        "state_code": evidence(state),
    }


@pytest.fixture
def invoice() -> dict[str, Any]:
    """Build a complete ordinary domestic B2B invoice."""
    row = {
        "row_id": "r1",
        "description": evidence("कागज़ A4"),
        "hsn_sac": evidence("4802"),
        "quantity": evidence("2"),
        "unit": evidence("pack"),
        "unit_price": evidence("50"),
        "discount_amount": evidence("0"),
        "taxable_value": evidence("100"),
        "cess_amount": evidence("0"),
    }
    for tax in ("cgst", "sgst", "utgst", "igst"):
        amount = "9" if tax in ("cgst", "sgst") else "0"
        row[tax] = {"rate_pct": evidence(amount), "amount": evidence(amount)}
    totals = {
        key: evidence(value)
        for key, value in {
            "taxable_value": "100", "cgst": "9", "sgst": "9", "utgst": "0",
            "igst": "0", "cess": "0", "other_charges": "0", "round_off": "0",
            "grand_total": "118",
        }.items()
    }
    return {
        "schema_version": "1.0",
        "invoice_no": evidence("INV/26-01"),
        "invoice_date": evidence("2026-04-01"),
        "currency": evidence("INR"),
        "seller": party("27"),
        "buyer": party("27"),
        "place_of_supply_state_code": evidence("27"),
        "supply_context": evidence("ordinary_domestic"),
        "items": [row],
        "totals": totals,
    }


def change(doc: dict, path: str, value: str | None) -> None:
    """Replace one evidence field using its pointer."""
    parts = path.strip("/").split("/")
    node: Any = doc
    for part in parts[:-1]:
        node = node[int(part)] if isinstance(node, list) else node[part]
    node[parts[-1]] = evidence(value)


def findings(doc: dict) -> set[tuple[str, str]]:
    """Return rule IDs and field locations for assertions."""
    return {(finding.rule_id, finding.path) for finding in validate(doc).findings}


def test_clean_copy_and_checksum(invoice: dict) -> None:
    original = deepcopy(invoice)
    assert checksum("27AAPFU0939F1Z") == "V"
    report = validate(invoice)
    assert not report.requires_review
    assert report.identity == ("27AAPFU0939F1ZV", "INV/26-01", 2026)
    assert invoice == original


@pytest.mark.parametrize(
    ("path", "value", "code"),
    [
        ("/seller/name", None, "REQUIRED"),
        ("/buyer/gstin", None, "REQUIRED"),
        ("/seller/gstin", "27ABC", "GSTIN_LENGTH"),
        ("/seller/gstin", "00AAPFU0939F1ZV", "GSTIN_STATE"),
        ("/seller/gstin", "27A1PFU0939F1ZV", "GSTIN_PAN"),
        ("/seller/gstin", "27AAPFU0939F0ZV", "GSTIN_SUFFIX"),
        ("/buyer/gstin", "27AAPFU0939F1ZW", "GSTIN_CHECKSUM"),
        ("/seller/state_code", "09", "SELLER_STATE"),
        ("/place_of_supply_state_code", "00", "STATE"),
        ("/invoice_no", "INV 123", "NUMBER"),
        ("/invoice_date", "2025-02-29", "DATE"),
        ("/invoice_date", "03/04/2026", "DATE"),
        ("/invoice_date", "2020-03-31", "PERIOD"),
        ("/currency", "USD", "SCOPE"),
        ("/supply_context", "SEZ", "SCOPE"),
        ("/items/0/quantity", "-1", "VALUE"),
        ("/items/0/quantity", "0", "VALUE"),
        ("/items/0/cgst/rate_pct", "101", "VALUE"),
        ("/items/0/taxable_value", "101", "LINE"),
        ("/items/0/cgst/amount", "9.02", "TAX"),
        ("/items/0/sgst/rate_pct", "8", "SPLIT"),
        ("/totals/cgst", "10", "TOTAL"),
        ("/totals/igst", "18", "ROUTE"),
        ("/totals/grand_total", "120", "GRAND"),
        ("/totals/other_charges", None, "ADJUSTMENT"),
        ("/totals/other_charges", "15", "SPECIAL_AMOUNT"),
        ("/items/0/cess_amount", "1", "SPECIAL_AMOUNT"),
    ],
)
def test_rule(invoice: dict, path: str, value: str | None, code: str) -> None:
    change(invoice, path, value)
    assert (code, path) in findings(invoice)


@pytest.mark.parametrize("confidence", [None, 0.899])
def test_confidence(invoice: dict, confidence: float | None) -> None:
    invoice["invoice_no"]["confidence"] = confidence
    assert ("CONFIDENCE", "/invoice_no") in findings(invoice)
    invoice["invoice_no"]["confidence"] = 0.90
    assert ("CONFIDENCE", "/invoice_no") not in findings(invoice)


def test_financial_year_and_discount(invoice: dict) -> None:
    change(invoice, "/invoice_date", "2026-03-31")
    change(invoice, "/items/0/unit_price", "55")
    change(invoice, "/items/0/discount_amount", "10")
    report = validate(invoice)
    assert not report.requires_review
    assert report.identity is not None and report.identity[2] == 2025


def test_interstate_uses_place_of_supply(invoice: dict) -> None:
    change(invoice, "/place_of_supply_state_code", "09")
    for tax, value in (("cgst", "0"), ("sgst", "0"), ("igst", "18")):
        change(invoice, f"/items/0/{tax}/rate_pct", value)
        change(invoice, f"/items/0/{tax}/amount", value)
        change(invoice, f"/totals/{tax}", value)
    assert not validate(invoice).requires_review
    change(invoice, "/items/0/cgst/amount", "1")
    assert ("ROUTE", "/items/0/cgst") in findings(invoice)


def test_utgst(invoice: dict) -> None:
    invoice["seller"] = party("04")
    change(invoice, "/place_of_supply_state_code", "04")
    for tax, value in (("sgst", "0"), ("utgst", "9")):
        change(invoice, f"/items/0/{tax}/rate_pct", value)
        change(invoice, f"/items/0/{tax}/amount", value)
        change(invoice, f"/totals/{tax}", value)
    assert not validate(invoice).requires_review


def test_partial_empty_and_duplicate_rows(invoice: dict) -> None:
    invoice["items"].append(deepcopy(invoice["items"][0]))
    issues = findings(invoice)
    assert ("ROW_ID", "/items/1/row_id") in issues
    assert ("TOTAL", "/totals/taxable_value") in issues
    invoice["items"].clear()
    assert ("ROWS", "/items") in findings(invoice)


def test_zero_tax_and_tolerance(invoice: dict) -> None:
    change(invoice, "/items/0/cgst/amount", "9.01")
    assert ("TAX", "/items/0/cgst/amount") not in findings(invoice)
    for tax in ("cgst", "sgst"):
        change(invoice, f"/items/0/{tax}/rate_pct", "0")
        change(invoice, f"/items/0/{tax}/amount", "0")
    assert ("ZERO_TAX", "/items/0") in findings(invoice)


def test_round_off_and_missing_required_tax(invoice: dict) -> None:
    change(invoice, "/totals/round_off", "-0.25")
    change(invoice, "/totals/grand_total", "117.75")
    assert not validate(invoice).requires_review
    change(invoice, "/items/0/cgst/amount", None)
    assert ("REQUIRED", "/items/0/cgst/amount") in findings(invoice)


def test_structural_error_omits_private_values(invoice: dict) -> None:
    invoice["unexpected"] = "private-marker"
    with pytest.raises(InvalidDocument) as exc:
        validate(invoice)
    assert "private-marker" not in str(exc.value)


def test_workspace_duplicates(invoice: dict) -> None:
    from backend.app.models.db import engine, execute
    from backend.app.services.common import Problem
    from backend.app.services.validation import validate_for_invoice

    with engine.connect() as conn:
        tx = conn.begin()
        try:
            def workspace() -> Any:
                return execute(
                    conn, "INSERT INTO workspaces(name) VALUES ('phase3-test') RETURNING id"
                ).scalar_one()

            def invoice_id(w: Any) -> Any:
                key = uuid4().hex
                return execute(
                    conn,
                    """INSERT INTO invoices(workspace_id,file_sha256,media_type,byte_size,source_key)
                       VALUES (:w,:sha,'application/pdf',1,:key) RETURNING id""",
                    w=w, sha=sha256(key.encode()).digest(), key=key,
                ).scalar_one()

            w1, w2 = workspace(), workspace()
            first, second, other = invoice_id(w1), invoice_id(w1), invoice_id(w2)
            assert not validate_for_invoice(conn, w1, first, invoice).requires_review
            assert not validate_for_invoice(conn, w1, first, invoice).requires_review
            assert not validate_for_invoice(conn, w2, other, invoice).requires_review
            duplicate = validate_for_invoice(conn, w1, second, invoice)
            assert any(f.rule_id == "DUPLICATE" for f in duplicate.findings)

            change(invoice, "/invoice_date", "2027-04-01")
            assert not validate_for_invoice(conn, w1, second, invoice).requires_review
            with pytest.raises(Problem) as exc:
                validate_for_invoice(conn, w2, first, invoice)
            assert exc.value.status == 404
        finally:
            tx.rollback()