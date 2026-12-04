import pytest

from renderer.fields import labeled_fields

INVOICE = "Invoice No: DATE-001\nTotal: INR 100"


@pytest.mark.parametrize(
    "line",
    [
        "Date: 20 November 2026",
        "Invoice Date: 2026-11-20",
    ],
)
def test_extracts_unambiguous_invoice_date(line: str) -> None:
    result = labeled_fields(f"{INVOICE}\n{line}")
    assert result is not None
    assert result["invoice_date"] == "2026-11-20"


@pytest.mark.parametrize(
    "lines",
    [
        "Date: 03/04/2026",
        "Date: 31 February 2026",
        "Date: 2026-02-29",
        "Due Date: 20 November 2026",
        "Date: 20 November 2026\nInvoice Date: 2026-11-21",
    ],
)
def test_omits_unsupported_or_conflicting_date(lines: str) -> None:
    result = labeled_fields(f"{INVOICE}\n{lines}")
    assert result is not None
    assert "invoice_date" not in result
    assert result["totals"]["grand_total"] == "100"