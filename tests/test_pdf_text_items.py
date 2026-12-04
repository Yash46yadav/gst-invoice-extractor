import json

import pytest

from backend.app.services import extraction
from renderer.fields import labeled_fields

INVOICE = "Invoice No: ITEM-001\nTotal: INR 100"


@pytest.mark.parametrize(
    ("quantity", "unit_price", "expected_price"),
    [
        ("2", "INR 50", "50"),
        ("1.5", "\u20b912.50", "12.50"),
        ("1", "0", "0"),
    ],
)
def test_reads_single_printed_row(
    quantity: str, unit_price: str, expected_price: str
) -> None:
    result = labeled_fields(
        f"{INVOICE}\nItem: Notebook\nQuantity: {quantity}\nUnit price: {unit_price}"
    )

    assert result is not None
    assert result["items"] == [{
        "description": "Notebook",
        "quantity": quantity,
        "unit_price": expected_price,
    }]
    parsed = extraction.parse(json.dumps(result))
    assert parsed["items"][0]["unit_price"] == expected_price
    assert parsed["totals"]["grand_total"] == "100"


def test_reads_multiple_adjacent_printed_rows_in_source_order() -> None:
    result = labeled_fields(
        f"{INVOICE}\n"
        "Item: Blue Pen\nQuantity: 2\nUnit price: 10\n"
        "Item: Desk File\nQuantity: 3\nUnit price: INR 20"
    )

    assert result is not None
    assert result["items"] == [
        {"description": "Blue Pen", "quantity": "2", "unit_price": "10"},
        {"description": "Desk File", "quantity": "3", "unit_price": "20"},
    ]


def test_omits_all_rows_when_a_multi_row_block_is_incomplete() -> None:
    result = labeled_fields(
        f"{INVOICE}\n"
        "Item: Blue Pen\nQuantity: 2\nUnit price: 10\n"
        "Item: Desk File\nQuantity: 3"
    )

    assert result is not None
    assert "items" not in result


@pytest.mark.parametrize(
    "lines",
    [
        "Item: Notebook\nQuantity: 2",
        "Item: Notebook\nQuantity: 2\nQuantity: 3\nUnit price: 50",
        "Item: Notebook\nItem: Pen\nQuantity: 2\nUnit price: 50",
        "Item: Notebook\nQuantity: 2\nUnit price: 50\nUnit price: 60",
        "Item: Notebook\nQuantity: 2 pcs\nUnit price: 50",
        "Item: Notebook\nQuantity: 0\nUnit price: 50",
        "Item: Notebook\nQuantity: 2\nUnit price: -50",
        "Item: Notebook\nQuantity: 2\nUnit price: USD 50",
    ],
)
def test_omits_incomplete_or_ambiguous_row(lines: str) -> None:
    result = labeled_fields(f"{INVOICE}\n{lines}")

    assert result is not None
    assert "items" not in result
