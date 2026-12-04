import pytest

from renderer.fields import labeled_fields

INVOICE = "Invoice No: PARTIES-001\nTotal: INR 100"


def test_reads_printed_buyer_and_seller_names() -> None:
    result = labeled_fields(
        f"{INVOICE}\nSeller Name: शर्मा Office Supplies\nBuyer: Demo Office"
    )

    assert result is not None
    assert result["seller"] == {"name": "शर्मा Office Supplies"}
    assert result["buyer"] == {"name": "Demo Office"}


@pytest.mark.parametrize(
    ("lines", "role"),
    [
        ("Seller: Demo Stationery\nSeller Name: Another Shop", "seller"),
        ("Buyer:", "buyer"),
        ("Buyer: 12345", "buyer"),
        ("Seller: Demo Supplies GSTIN: 27AAPFU0939F1ZV", "seller"),
        ("Buyer GSTIN: 27AAPFU0939F1ZV", "buyer"),
    ],
)
def test_omits_unusable_or_ambiguous_party_name(lines: str, role: str) -> None:
    result = labeled_fields(f"{INVOICE}\n{lines}")

    assert result is not None
    assert role not in result