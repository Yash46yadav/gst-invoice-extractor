import re
import unicodedata
from datetime import date

MONTHS = (
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
)
TOTAL_LABEL = r"(?:Grand Total|Total|Final Total)"
TOTAL_VALUE = re.compile(
    r"(?:(?P<currency>INR|\u20b9)\s*)?"
    r"(?P<amount>-?(?:0|[1-9][0-9]{0,15})(?:\.[0-9]{1,6})?)",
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


def _party_name(values: list[str]) -> str | None:
    if len(values) != 1:
        return None

    name = " ".join(values[0].split())
    if not 1 <= len(name) <= 128 or not any(char.isalpha() for char in name):
        return None

    if all(
        char.isalnum()
        or unicodedata.category(char).startswith("M")
        or char in " &'’.,()/+-"
        for char in name
    ):
        return name
    return None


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
        name = _party_name(labeled_values(rf"{role}(?:\s+Name)?"))
        if name:
            result[role] = {"name": name}

    return result