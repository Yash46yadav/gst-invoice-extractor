"""Serialize a validated invoice document as a spreadsheet-readable CSV."""

import csv
import io
import re
import unicodedata
from collections.abc import Mapping
from typing import Any

Pointer = tuple[str, ...]
Column = tuple[str, Pointer, bool]

DECIMAL = re.compile(r"-?(?:0|[1-9][0-9]{0,15})(?:\.[0-9]{1,6})?")
TAXES = ("cgst", "sgst", "utgst", "igst")

INVOICE_COLUMNS: tuple[Column, ...] = (
    ("invoice_number", ("invoice_no",), False),
    ("invoice_date", ("invoice_date",), False),
    ("currency", ("currency",), False),
    ("supplier_name", ("seller", "name"), False),
    ("supplier_gstin", ("seller", "gstin"), False),
    ("buyer_name", ("buyer", "name"), False),
    ("buyer_gstin", ("buyer", "gstin"), False),
    ("place_of_supply", ("place_of_supply_state_code",), False),
)

LINE_COLUMNS: tuple[Column, ...] = (
    ("description", ("description",), False),
    ("hsn_sac", ("hsn_sac",), False),
    ("quantity", ("quantity",), True),
    ("unit", ("unit",), False),
    ("unit_price", ("unit_price",), True),
    ("discount_amount", ("discount_amount",), True),
    ("line_taxable_value", ("taxable_value",), True),
    *(
        (f"line_{tax}_{name}", (tax, name), True)
        for tax in TAXES
        for name in ("rate_pct", "amount")
    ),
    ("line_cess_amount", ("cess_amount",), True),
)

TOTAL_COLUMNS: tuple[Column, ...] = tuple(
    (f"invoice_{name}", ("totals", name), True)
    for name in (
        "taxable_value",
        *TAXES,
        "cess",
        "other_charges",
        "round_off",
        "grand_total",
    )
)


def _value(document: Mapping[str, Any], path: Pointer) -> str:
    node: Any = document
    for part in path:
        node = node[part]
    value = node["value"]
    return "" if value is None else value


def _safe_text(value: str) -> str:
    if not value:
        return value

    # Inspect normalized text for formula triggers while preserving original text.
    normalized = unicodedata.normalize("NFKC", value)
    if normalized.startswith(("\t", "\r", "\n")) or normalized.lstrip().startswith(
        ("=", "+", "-", "@")
    ):
        return "'" + value
    return value


def _cells(document: Mapping[str, Any], columns: tuple[Column, ...]) -> list[str]:
    cells = []
    for heading, path, numeric in columns:
        value = _value(document, path)
        if numeric:
            if value and not DECIMAL.fullmatch(value):
                raise ValueError(f"Invalid decimal in export column {heading}.")
            cells.append(value)
        else:
            cells.append(_safe_text(value))
    return cells


def invoice_csv(document: Mapping[str, Any]) -> bytes:
    """Export a schema-valid invoice with invoice totals on the first row only."""
    items = document["items"]
    if not items:
        raise ValueError("An invoice must have at least one line item to export.")

    output = io.StringIO(newline="")
    writer = csv.writer(output, quoting=csv.QUOTE_ALL)
    writer.writerow([
        *(heading for heading, _, _ in INVOICE_COLUMNS),
        "line_number",
        *(heading for heading, _, _ in LINE_COLUMNS),
        *(heading for heading, _, _ in TOTAL_COLUMNS),
    ])

    header = _cells(document, INVOICE_COLUMNS)
    totals = _cells(document, TOTAL_COLUMNS)
    for index, item in enumerate(items, start=1):
        writer.writerow([
            *header,
            str(index),
            *_cells(item, LINE_COLUMNS),
            *(totals if index == 1 else [""] * len(totals)),
        ])

    return output.getvalue().encode("utf-8-sig")