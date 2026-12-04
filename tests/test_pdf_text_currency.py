import pytest

from renderer.fields import labeled_fields


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        ("Total: INR 100", "INR"),
        ("Grand Total: \u20b9125.50", "INR"),
        ("Currency: inr\nTotal: 100", "INR"),
        ("Currency: INR\nTotal: INR 100", "INR"),
        ("Total: 100", None),
        ("Unit price: INR 50\nTotal: 100", None),
        ("Currency: USD\nTotal: INR 100", None),
        ("Currency: INR\nCurrency: USD\nTotal: 100", None),
        ("Currency:\nTotal: INR 100", None),
    ],
)
def test_pdf_currency_requires_consistent_printed_evidence(
    lines: str, expected: str | None
) -> None:
    result = labeled_fields(f"Invoice No: CUR-001\n{lines}")
    assert result is not None
    assert result.get("currency") == expected
    assert result["totals"]["grand_total"] == (
        "125.50" if "125.50" in lines else "100"
    )