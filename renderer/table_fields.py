"""Read a supported single-page invoice table from positioned PDF text."""

import re
from collections import defaultdict
from decimal import Decimal

from pypdfium2 import raw

AMOUNT = re.compile(r"(?:0|[1-9][0-9]{0,15})(?:\.[0-9]{1,6})?")
INVOICE_NUMBER = re.compile(
    r"\bInvoice\s+(?:Number|No\.?)\s*:\s*([A-Za-z0-9][A-Za-z0-9./_-]{0,127})",
    re.I,
)


def _positions(layer, label):
    search = layer.search(label)
    try:
        while (match := search.get_next()) is not None:
            left, bottom, _, top = layer.get_charbox(match[0])
            yield left, (bottom + top) / 2
    finally:
        search.close()


def _one(matches):
    matches = list(matches)
    if len(matches) != 1:
        raise ValueError("Missing or ambiguous table label.")
    return matches[0]


def _amount(layer, x, y, right=None):
    value = layer.get_text_bounded(
        left=x,
        bottom=y - 4,
        right=right,
        top=y + 4,
    ).strip()
    if not AMOUNT.fullmatch(value):
        raise ValueError("Missing or ambiguous printed amount.")
    return value


def _quantity_rows(layer, left, right, bottom, top):
    digits = defaultdict(list)
    for index in range(layer.count_chars()):
        code = raw.FPDFText_GetUnicode(layer.raw, index)
        if not ord("0") <= code <= ord("9"):
            continue

        x1, y1, x2, y2 = layer.get_charbox(index)
        x, y = (x1 + x2) / 2, (y1 + y2) / 2
        if left <= x < right and bottom < y < top:
            digits[round(y)].append((x, chr(code)))

    rows = []
    for y, cell in sorted(digits.items(), reverse=True):
        quantity = layer.get_text_bounded(
            left=left, bottom=y - 4, right=right, top=y + 4,
        ).strip()
        if not re.fullmatch(r"[1-9][0-9]{0,15}", quantity):
            raise ValueError("Unsupported quantity.")
        rows.append((y, quantity))

    return rows


def read_invoice_table(layer):
    """Return partial page evidence when the visible table can be read."""
    try:
        invoice_number = _one(INVOICE_NUMBER.findall(layer.get_text_bounded()))
        description_x, header_y = _one(_positions(layer, "Item Description"))

        def column(label, after_x):
            x, _ = _one(
                (x, y) for x, y in _positions(layer, label)
                if x > after_x and abs(y - header_y) <= 8
            )
            return x

        mrp_x = column("MRP", description_x)
        quantity_x = column("Qty", mrp_x)
        taxable_x = column("Taxable Value", quantity_x)

        cgst_columns = [
            x for x, y in _positions(layer, "CGST")
            if x > taxable_x and abs(y - header_y) <= 8
        ]
        if not cgst_columns:
            raise ValueError("Missing CGST header.")
        cgst_x = min(cgst_columns)

        total_x = column("Total", cgst_x)
        _, footer_y = _one(
            (x, y) for x, y in _positions(layer, "Total")
            if x < description_x and y < header_y - 8
        )

        rows = _quantity_rows(
            layer,
            left=quantity_x - 2.5,
            right=taxable_x - 2.5,
            bottom=footer_y + 5,
            top=header_y - 5,
        )
        if not rows:
            raise ValueError("No readable item rows.")

        items = []
        printed_line_totals = []

        for index, (y, quantity) in enumerate(rows):
            lower_y = rows[index + 1][0] if index + 1 < len(rows) else footer_y
            description = " ".join(
                layer.get_text_bounded(
                    left=description_x - 2.5,
                    bottom=lower_y + 5,
                    right=mrp_x - 2.5,
                    top=y + 5,
                ).split()
            )
            if not description:
                raise ValueError("Missing item description.")

            taxable_value = _amount(layer, taxable_x - 2.5, y, cgst_x - 2.5)
            line_total = _amount(layer, total_x - 3, y)
            printed_line_totals.append(Decimal(line_total))

            items.append({
                "description": description,
                "quantity": quantity,
                "taxable_value": taxable_value,
            })

        grand_total = _amount(layer, total_x - 3, footer_y)
        if sum(printed_line_totals) != Decimal(grand_total):
            raise ValueError("Printed line totals do not match the printed grand total.")

    except ValueError:
        return None

    return {
        "quality": "partial",
        "invoice_no": invoice_number,
        "items": items,
        "totals": {"grand_total": grand_total},
    }
