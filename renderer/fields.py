import re
import unicodedata
from datetime import date
from decimal import Decimal

MONTHS = (
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
)
TOTAL_LABEL = r"(?:Grand Total|Total|Final Total)"
UNSIGNED_DECIMAL = r"(?:0|[1-9][0-9]{0,15})(?:\.[0-9]{1,6})?"
TOTAL_VALUE = re.compile(
    rf"(?:(?P<currency>INR|\u20b9)\s*)?(?P<amount>-?{UNSIGNED_DECIMAL})",
    re.I,
)


def _iso_invoice_date(value: str) -> str | None:
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError:
            return None

    match = re.fullmatch(r"([0-9]{1,2})\s+([A-Za-z]+)\s+([0-9]{4})", value)
    if match is None:
        return None

    day, month, year = match.groups()
    try:
        return date(int(year), MONTHS.index(month.lower()) + 1, int(day)).isoformat()
    except ValueError:
        return None


def _single_text_value(values: list[str]) -> str | None:
    if len(values) != 1:
        return None

    text = " ".join(values[0].split())
    if not 1 <= len(text) <= 128 or not any(char.isalpha() for char in text):
        return None

    if all(
        char.isalnum()
        or unicodedata.category(char).startswith("M")
        or char in " &'’.,()/+-"
        for char in text
    ):
        return text
    return None


def _line_items(lines: list[str]) -> list[dict]:
    """Read only adjacent, complete labeled row triplets in source order."""
    items = []
    index = 0
    while index < len(lines):
        item = re.fullmatch(r"Item\s*:\s*(.*)", lines[index], re.I)
        if item is None:
            if re.fullmatch(r"(?:Quantity|Unit\s+Price)\s*:\s*.*", lines[index], re.I):
                return []
            index += 1
            continue
        if index + 2 >= len(lines):
            return []
        quantity = re.fullmatch(r"Quantity\s*:\s*(.*)", lines[index + 1], re.I)
        price = re.fullmatch(r"Unit\s+Price\s*:\s*(.*)", lines[index + 2], re.I)
        description = _single_text_value([item.group(1)])
        parsed_price = TOTAL_VALUE.fullmatch(price.group(1).strip()) if price else None
        raw_quantity = quantity.group(1).strip() if quantity else ""
        if (
            description is None
            or not re.fullmatch(UNSIGNED_DECIMAL, raw_quantity)
            or Decimal(raw_quantity) <= 0
            or parsed_price is None
            or parsed_price.group("amount").startswith("-")
            or (
                parsed_price.group("currency") is not None
                and parsed_price.group("currency").upper() != "INR"
                and parsed_price.group("currency") != "₹"
            )
        ):
            return []
        items.append({
            "description": description,
            "quantity": raw_quantity,
            "unit_price": parsed_price.group("amount"),
        })
        index += 3
        # Optional row evidence must be explicitly labeled. Never derive tax or
        # unit price from MRP, a percentage, or the printed line total.
        end = index
        while end < len(lines) and not re.match(r"Item\s*:", lines[end], re.I):
            end += 1
        optional = lines[index:end]

        def one(label):
            values = [m.group(1).strip() for line in optional
                      if (m := re.fullmatch(label + r"\s*:\s*(.*)", line, re.I))]
            return values[0] if len(values) == 1 else None

        hsn = one(r"HSN(?:\s*/\s*SAC)?")
        if hsn and re.fullmatch(r"(?:[0-9]{4}|[0-9]{6}|[0-9]{8})", hsn):
            items[-1]["hsn_sac"] = hsn
        taxable = one("Taxable value")
        if taxable and re.fullmatch(UNSIGNED_DECIMAL, taxable):
            items[-1]["taxable_value"] = taxable
        for tax in ("cgst", "sgst", "igst", "utgst"):
            values = {}
            for suffix, key in ((r"rate(?:\s*\(%\))?", "rate_pct"), ("amount", "amount")):
                value = one(tax + r"\s+" + suffix)
                if value and re.fullmatch(UNSIGNED_DECIMAL, value):
                    values[key] = value
            if values:
                items[-1][tax] = values
    return items


def labeled_fields(text: str) -> dict | None:
    """Read explicitly labeled fields from a supported invoice text layer."""
    lines = [line.strip() for line in text.splitlines()]

    def labeled_values(label: str) -> list[str]:
        return [
            match.group(1).strip()
            for line in lines
            if (match := re.fullmatch(label + r"\s*:\s*(.*)", line, re.I))
        ]

    numbers = labeled_values(r"Invoice (?:No\.?|Number)")
    totals = labeled_values(TOTAL_LABEL)
    if len(numbers) != 1 or len(totals) != 1:
        return None

    number = numbers[0]
    total = TOTAL_VALUE.fullmatch(totals[0])
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9./_-]{0,127}", number) or total is None:
        return None

    result = {
        "quality": "partial",
        "invoice_no": number,
        "totals": {"grand_total": total.group("amount")},
    }

    dates = labeled_values(r"(?:Invoice\s+)?Date")
    if len(dates) == 1:
        invoice_date = _iso_invoice_date(dates[0])
        if invoice_date:
            result["invoice_date"] = invoice_date

    currencies = [value.upper() for value in labeled_values("Currency")]
    if currencies == ["INR"] or (not currencies and total.group("currency")):
        result["currency"] = "INR"

    for role in ("seller", "buyer"):
        name = _single_text_value(labeled_values(rf"{role}(?:\s+Name)?"))
        if name:
            result[role] = {"name": name}

    items = _line_items(lines)
    if items:
        result["items"] = items

    for tax in ("cgst", "sgst", "igst", "utgst", "taxable_value"):
        values = labeled_values("Total " + tax.replace("_", " "))
        if len(values) == 1 and re.fullmatch(UNSIGNED_DECIMAL, values[0]):
            result["totals"][tax] = values[0]

    return result
