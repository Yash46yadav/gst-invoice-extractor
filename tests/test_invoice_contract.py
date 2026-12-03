"""Contract tests for partial and complete extraction responses."""

import json
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / "contracts/invoice.schema.json").read_text("utf-8"))
VALIDATOR = Draft202012Validator(SCHEMA)


def field(value=None, confidence=None, page=None):
    """Build a scalar with its review evidence."""
    return {"value": value, "confidence": confidence, "page": page}


def draft():
    """Build a blank invoice that can be completed manually."""
    return {
        "schema_version": "1.0",
        **{
            key: field()
            for key in (
                "invoice_no",
                "invoice_date",
                "currency",
                "place_of_supply_state_code",
                "supply_context",
            )
        },
        **{
            role: {key: field() for key in ("name", "gstin", "state_code")}
            for role in ("seller", "buyer")
        },
        "items": [],
        "totals": {
            key: field()
            for key in (
                "taxable_value",
                "cgst",
                "sgst",
                "utgst",
                "igst",
                "cess",
                "other_charges",
                "round_off",
                "grand_total",
            )
        },
    }


class InvoiceContractTests(unittest.TestCase):
    """Check structure separately from GST business rules."""

    def test_schema_and_manual_entry(self) -> None:
        Draft202012Validator.check_schema(SCHEMA)
        VALIDATOR.validate(draft())

    def test_mixed_language_partial_line(self) -> None:
        invoice = draft()
        invoice["seller"]["name"] = field("शर्मा Office Supplies", 0.94, 1)
        invoice["items"] = [
            {
                "row_id": "row-1",
                "description": field("कागज़ A4", 0.90, 2),
                "hsn_sac": field(),
                "quantity": field("2", 0.98, 2),
                "unit": field(),
                "unit_price": field("100.00", 0.98, 2),
                "discount_amount": field(),
                "taxable_value": field("200.00", 0.97, 2),
                "cess_amount": field(),
                **{
                    tax: {"rate_pct": field(), "amount": field()}
                    for tax in ("cgst", "sgst", "utgst", "igst")
                },
            }
        ]
        VALIDATOR.validate(invoice)

    def test_invalid_evidence(self) -> None:
        for bad in (
            field(None, 0.99),
            field("100.00", 1.01, 1),
            field("100.00", 0.9, 0),
            field(100.00, 0.9, 1),
            field("1e2", 0.9, 1),
            {"value": "100.00", "page": 1},
        ):
            with self.subTest(bad=bad):
                invoice = draft()
                invoice["totals"]["grand_total"] = bad
                self.assertFalse(VALIDATOR.is_valid(invoice))

    def test_missing_and_unknown_keys(self) -> None:
        invoice = draft()
        del invoice["buyer"]
        self.assertFalse(VALIDATOR.is_valid(invoice))
        invoice = draft()
        invoice["approved"] = True
        self.assertFalse(VALIDATOR.is_valid(invoice))


if __name__ == "__main__":
    unittest.main()