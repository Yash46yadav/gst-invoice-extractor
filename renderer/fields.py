import re
from datetime import date

MONTHS = (
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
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


def labeled_fields(text: str) -> dict | None:
    """Read explicitly labeled fields from a supported invoice text layer."""
    lines = [line.strip() for line in text.splitlines()]

    def single(label: str, value: str) -> str | None:
        matches = [
            match.group(1).strip()
            for line in lines
            if (match := re.fullmatch(label + r"\s*:\s*(.*)", line, re.I))
        ]
        if len(matches) == 1:
            match = re.fullmatch(value, matches[0])
            if match:
                return match.group(1)
        return None

    number = single(
        r"Invoice (?:No\.?|Number)",
        r"([A-Za-z0-9][A-Za-z0-9./_-]{0,127})",
    )
    total = single(
        r"(?:Grand Total|Total|Final Total)",
        r"(?:INR\s+|\u20b9\s*)?(-?(?:0|[1-9][0-9]{0,15})(?:\.[0-9]{1,6})?)",
    )
    if not number or not total:
        return None

    result = {
        "quality": "partial",
        "invoice_no": number,
        "totals": {"grand_total": total},
    }
    raw_date = single(r"(?:Invoice\s+)?Date", r"(.+)")
    if raw_date:
        invoice_date = _iso_invoice_date(raw_date)
        if invoice_date:
            result["invoice_date"] = invoice_date
    return result