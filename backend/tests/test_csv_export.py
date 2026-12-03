"""CSV export checks that require only the synthetic invoice fixture."""

import csv
import io
from copy import deepcopy

import pytest

from backend.app.services.csv_export import invoice_csv
from test_gst_validation import invoice as invoice_fixture


pytestmark = pytest.mark.usefixtures("invoice_fixture")


def read_rows(data: bytes) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline="")))


def test_exports_unicode_and_only_one_copy_of_invoice_totals(
    invoice_fixture: dict,
) -> None:
    document = invoice_fixture
    second_item = deepcopy(document["items"][0])
    second_item["row_id"] = "r2"
    document["items"].append(second_item)
    document["totals"]["round_off"]["value"] = "-0.25"

    data = invoice_csv(document)
    first, second = read_rows(data)

    assert data.startswith(b"\xef\xbb\xbf")
    assert first["description"] == "कागज़ A4"
    assert first["line_number"] == "1"
    assert second["line_number"] == "2"
    assert first["invoice_grand_total"] == "118"
    assert second["invoice_grand_total"] == ""
    assert first["invoice_round_off"] == "-0.25"


def test_preserves_blank_and_explicit_zero(invoice_fixture: dict) -> None:
    document = invoice_fixture
    document["totals"]["cgst"]["value"] = None
    document["totals"]["sgst"]["value"] = "0.00"

    [row] = read_rows(invoice_csv(document))

    assert row["invoice_cgst"] == ""
    assert row["invoice_sgst"] == "0.00"


@pytest.mark.parametrize("text", ["=1+1", "  +1", "@SUM(A1)", "＝1+1", "\ttext"])
def test_escapes_formula_like_text(invoice_fixture: dict, text: str) -> None:
    invoice_fixture["seller"]["name"]["value"] = text

    [row] = read_rows(invoice_csv(invoice_fixture))

    assert row["supplier_name"] == "'" + text


def test_quotes_commas_and_newlines(invoice_fixture: dict) -> None:
    text = 'Paper, "A4"\nSecond line'
    invoice_fixture["items"][0]["description"]["value"] = text

    [row] = read_rows(invoice_csv(invoice_fixture))

    assert row["description"] == text


def test_rejects_non_decimal_amount(invoice_fixture: dict) -> None:
    invoice_fixture["totals"]["grand_total"]["value"] = "=1+1"

    with pytest.raises(ValueError, match="invoice_grand_total"):
        invoice_csv(invoice_fixture)


def test_rejects_invoice_without_line_items(invoice_fixture: dict) -> None:
    invoice_fixture["items"] = []

    with pytest.raises(ValueError, match="at least one line item"):
        invoice_csv(invoice_fixture)