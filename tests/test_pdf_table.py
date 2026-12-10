"""Positioned synthetic PDFs exercise the actual PDFium table route."""
import io
from contextlib import closing
import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pypdfium2 as pdfium
import pytest

from evaluation.synthetic import pdf, table_lines
from renderer.table_fields import read_invoice_table
from backend.app.services.extraction import assemble, parse, ExtractionError


def read(lines):
    with pdfium.PdfDocument(pdf([lines])) as document:
        with closing(document[0]) as page:
            with closing(page.get_textpage()) as layer:
                return read_invoice_table(layer)


def test_four_rows_keep_mrp_distinct_from_unit_price():
    result = read(table_lines())
    assert len(result["items"]) == 4
    assert [row["quantity"] for row in result["items"]] == ["2"] * 4
    assert all(row["taxable_value"] == "100.00" and "unit_price" not in row for row in result["items"])
    assert result["totals"]["grand_total"] == "472.00"
    document, _, _ = assemble([parse(json.dumps(result))])
    assert document["items"][0]["unit_price"]["value"] is None


@pytest.mark.parametrize("quantity", ["2.5", "-2", "2 pcs", "0"])
def test_unsupported_quantities_are_not_silently_concatenated(quantity):
    assert read(table_lines(quantity=quantity)) is None


@pytest.mark.parametrize("changes", [{"total": "471.00"}, {"price_label": "Rate"}])
def test_unsupported_or_inconsistent_layout_declines(changes):
    assert read(table_lines(**changes)) is None


def test_duplicate_identity_or_header_declines():
    assert read(table_lines() + [(30, 740, "Invoice Number: OTHER-002")]) is None
    assert read(table_lines() + [(80, 720, "Item Description")]) is None


def test_renderer_route_and_separate_invoice_boundary():
    command = [sys.executable, str(Path(__file__).parents[1] / "renderer/render.py")]
    good = subprocess.run(command, input=pdf([table_lines()]), capture_output=True, check=True)
    with zipfile.ZipFile(io.BytesIO(good.stdout)) as archive:
        assert len(json.loads(archive.read("fields.json"))["items"]) == 4
    bad = subprocess.run(command, input=pdf([table_lines("A-001"), table_lines("B-002")]), capture_output=True)
    assert bad.returncode == 2
    assert bad.stderr == b"MULTIPLE_INVOICES"
    assert not bad.stdout


@pytest.mark.parametrize("second,code", [("B", "MULTIPLE_INVOICES"), (None, "INVOICE_IDENTITY_UNCONFIRMED")])
def test_model_pages_cannot_merge_different_or_unconfirmed_invoices(second, code):
    with pytest.raises(ExtractionError, match=code):
        assemble([{"quality": "partial", "invoice_no": "A"}, {"quality": "partial", "invoice_no": second}])


def test_same_invoice_pages_remain_supported():
    doc, _, _ = assemble([{"quality": "partial", "invoice_no": "A"}] * 2)
    assert doc["invoice_no"]["value"] == "A"
