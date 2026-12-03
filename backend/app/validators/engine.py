"""Validate a schema-checked GST purchase invoice draft."""

import json
import re
import tomllib
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, localcontext
from functools import lru_cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

Document = dict[str, Any]
Identity = tuple[str, str, int]
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ZERO = Decimal("0")
ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


@lru_cache
def rules() -> dict[str, Any]:
    """Load the versioned rule parameters and user-facing messages."""
    with (HERE / "gst_rules.toml").open("rb") as stream:
        return tomllib.load(stream)


@lru_cache
def contract() -> Draft202012Validator:
    """Load the shared Phase 1 extraction contract."""
    schema = json.loads((ROOT / "contracts/invoice.schema.json").read_text("utf-8-sig"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


class InvalidDocument(ValueError):
    """Signal a structural error using a safe path without rejected values."""


@dataclass(frozen=True)
class Finding:
    """One review finding tied to a document location."""

    rule_id: str
    path: str
    severity: str
    message: str


@dataclass
class Report:
    """Validated fields, duplicate identity and findings for one draft."""

    rules_version: str
    findings: list[Finding] = field(default_factory=list)
    identity: Identity | None = None

    def add(self, code: str, path: str) -> None:
        """Add a configured error or warning."""
        config = rules()
        if code in config["errors"]:
            severity, message = "error", config["errors"][code]
        else:
            severity, message = "warning", config["warnings"][code]
        self.findings.append(Finding(code, path, severity, message))

    @property
    def requires_review(self) -> bool:
        """Return whether this draft has any unresolved findings."""
        return bool(self.findings)


def checksum(prefix: str) -> str:
    """Calculate the GSTIN base-36 check character from 14 valid characters."""
    total = 0
    for index, char in enumerate(prefix):
        product = ALPHABET.index(char) * (1 + index % 2)
        quotient, remainder = divmod(product, 36)
        total += quotient + remainder
    return ALPHABET[-total % 36]


class Validator:
    """Evaluate one draft using decimal arithmetic and page-field evidence."""

    def __init__(self, document: Document) -> None:
        self.doc = document
        self.cfg = rules()
        self.report = Report(self.cfg["version"])
        self.taxes: list[str] = self.cfg["tax_components"]
        self.states = set(self.cfg["state_codes"])
        self.tolerance = Decimal(self.cfg["amount_tolerance"])
        self.quantum = Decimal(self.cfg["money_quantum"])

    def value(self, path: str, *, required: bool = True) -> str | None:
        """Read a scalar and flag missing or uncertain evidence."""
        node: Any = self.doc
        for part in path.strip("/").split("/"):
            node = node[int(part)] if isinstance(node, list) else node[part]
        value = node["value"]
        if value is None or not value.strip():
            if required:
                self.report.add("REQUIRED", path)
            return None
        confidence = node["confidence"]
        if confidence is None or Decimal(str(confidence)) < Decimal(self.cfg["minimum_confidence"]):
            self.report.add("CONFIDENCE", path)
        return str(value)

    def amount(self, path: str, *, required: bool = True, signed: bool = False) -> Decimal | None:
        """Read an exact decimal, preserving missing values."""
        raw = self.value(path, required=required)
        if raw is None:
            return None
        number = Decimal(raw)
        if number < ZERO and not signed:
            self.report.add("VALUE", path)
        return number

    def compare(self, actual: Decimal | None, expected: Decimal, code: str, path: str) -> None:
        """Compare a printed amount to the rounded calculation."""
        rounded = expected.quantize(self.quantum, rounding=ROUND_HALF_UP)
        if actual is not None and abs(actual - rounded) > self.tolerance:
            self.report.add(code, path)

    def gstin(self, party: str) -> str | None:
        """Validate a regular PAN-based GSTIN and return its canonical identity."""
        path = f"/{party}/gstin"
        raw = self.value(path)
        if raw is None:
            return None
        if len(raw) != self.cfg["gstin_length"]:
            self.report.add("GSTIN_LENGTH", path)
            return None
        valid = True
        for condition, code in (
            (raw[:2] in self.states, "GSTIN_STATE"),
            (re.fullmatch(self.cfg["pan_pattern"], raw[2:12]), "GSTIN_PAN"),
            (re.fullmatch(self.cfg["registration_suffix_pattern"], raw[12:]), "GSTIN_SUFFIX"),
        ):
            if not condition:
                self.report.add(code, path)
                valid = False
        if valid and checksum(raw[:14]) != raw[-1]:
            self.report.add("GSTIN_CHECKSUM", path)
            valid = False
        return raw if valid else None

    def header(self) -> set[str] | None:
        """Validate invoice identity and derive the supported tax route."""
        number = self.value("/invoice_no")
        if number and not re.fullmatch(self.cfg["invoice_pattern"], number):
            self.report.add("NUMBER", "/invoice_no")
            number = None

        raw_date = self.value("/invoice_date")
        issued = None
        if raw_date:
            try:
                issued = date.fromisoformat(raw_date)
                if issued.isoformat() != raw_date:
                    raise ValueError
            except ValueError:
                issued = None
                self.report.add("DATE", "/invoice_date")
        if issued and issued < self.cfg["effective_from"]:
            self.report.add("PERIOD", "/invoice_date")

        self.value("/seller/name")
        self.value("/buyer/name")
        seller = self.gstin("seller")
        self.gstin("buyer")
        if seller and number and issued:
            year = issued.year - int(issued.month < self.cfg["financial_year_start_month"])
            self.report.identity = (seller, number.upper(), year)

        location = self.value("/seller/state_code")
        place = self.value("/place_of_supply_state_code")
        buyer_state = self.value("/buyer/state_code", required=False)
        for path, code in (
            ("/seller/state_code", location),
            ("/place_of_supply_state_code", place),
            ("/buyer/state_code", buyer_state),
        ):
            if code is not None and code not in self.states:
                self.report.add("STATE", path)
        if seller and location and location != seller[:2]:
            self.report.add("SELLER_STATE", "/seller/state_code")

        currency = self.value("/currency")
        context = self.value("/supply_context")
        for path, actual, expected in (
            ("/currency", currency, self.cfg["currency"]),
            ("/supply_context", context, self.cfg["supported_context"]),
        ):
            if actual is not None and actual != expected:
                self.report.add("SCOPE", path)
        if context != self.cfg["supported_context"] or location not in self.states or place not in self.states:
            return None
        if location != place:
            return {"igst"}
        local_tax = "utgst" if location in self.cfg["utgst_codes"] else "sgst"
        return {"cgst", local_tax}

    def line(self, index: int, route: set[str] | None) -> dict[str, Decimal | None]:
        """Validate one line and return its printed amounts for reconciliation."""
        base = f"/items/{index}"
        self.value(f"{base}/description")
        self.value(f"{base}/hsn_sac")
        qty = self.amount(f"{base}/quantity")
        price = self.amount(f"{base}/unit_price")
        discount = self.amount(f"{base}/discount_amount", required=False)
        taxable = self.amount(f"{base}/taxable_value")
        if qty == ZERO:
            self.report.add("VALUE", f"{base}/quantity")
        if qty is not None and price is not None:
            # An omitted discount is provisionally zero for this comparison.
            self.compare(taxable, qty * price - (discount or ZERO), "LINE", f"{base}/taxable_value")

        values = {"taxable_value": taxable}
        rates: dict[str, Decimal | None] = {}
        active = set()
        for tax in self.taxes:
            path = f"{base}/{tax}"
            required = route is not None and tax in route
            rate = self.amount(f"{path}/rate_pct", required=required)
            amount = self.amount(f"{path}/amount", required=required)
            rates[tax] = rate
            values[tax] = amount
            if rate is not None and rate > Decimal(self.cfg["max_component_rate"]):
                self.report.add("VALUE", f"{path}/rate_pct")
            if rate or amount:
                active.add(tax)
                if route is not None and tax not in route:
                    self.report.add("ROUTE", path)
                if rate is None:
                    self.report.add("REQUIRED", f"{path}/rate_pct")
                if amount is None and not required:
                    self.report.add("REQUIRED", f"{path}/amount")
            if taxable is not None and rate is not None:
                self.compare(amount, taxable * rate / 100, "TAX", f"{path}/amount")
            if not required and rate is None and amount is None:
                values[tax] = ZERO

        if route is None and "igst" in active and len(active) > 1:
            self.report.add("ROUTE", base)
        if route and "cgst" in route:
            local = "utgst" if "utgst" in route else "sgst"
            if rates["cgst"] is not None and rates[local] is not None and rates["cgst"] != rates[local]:
                self.report.add("SPLIT", f"{base}/{local}/rate_pct")
        if not active:
            self.report.add("ZERO_TAX", base)
        cess = self.amount(f"{base}/cess_amount", required=False)
        if cess:
            self.report.add("SPECIAL_AMOUNT", f"{base}/cess_amount")
        values["cess"] = cess or ZERO
        return values

    def totals(self, lines: list[dict[str, Decimal | None]], route: set[str] | None) -> None:
        """Reconcile component sums and the signed grand-total calculation."""
        parts: list[Decimal | None] = []
        for key in ["taxable_value", *self.taxes, "cess"]:
            path = f"/totals/{key}"
            cells = [row[key] for row in lines]
            required = key == "taxable_value" or key in (route or set()) or any(cells)
            amount = self.amount(path, required=required)
            if key in self.taxes and amount and route is not None and key not in route:
                self.report.add("ROUTE", path)
            if all(cell is not None for cell in cells):
                expected = sum((cell for cell in cells if cell is not None), ZERO)
                self.compare(amount, expected, "TOTAL", path)
            parts.append(amount if required else amount or ZERO)

        for key in ("other_charges", "round_off"):
            path = f"/totals/{key}"
            amount = self.amount(path, required=False, signed=key == "round_off")
            if amount is None:
                self.report.add("ADJUSTMENT", path)
            if key == "other_charges" and amount:
                self.report.add("SPECIAL_AMOUNT", path)
            parts.append(amount)
        grand = self.amount("/totals/grand_total")
        if all(part is not None for part in parts):
            self.compare(grand, sum((p for p in parts if p is not None), ZERO),
                         "GRAND", "/totals/grand_total")

    def run(self) -> Report:
        """Run the configured checks on all extracted rows."""
        route = self.header()
        items = self.doc["items"]
        if not items:
            self.report.add("ROWS", "/items")
        counts = Counter(item["row_id"] for item in items)
        for index, item in enumerate(items):
            if counts[item["row_id"]] > 1:
                self.report.add("ROW_ID", f"/items/{index}/row_id")
        self.totals([self.line(i, route) for i in range(len(items))], route)
        return self.report


def validate(document: Document) -> Report:
    """Validate an extraction draft without database access or input mutation."""
    error = next(contract().iter_errors(document), None)
    if error is not None:
        # Only expose known schema locations. Unknown input keys can contain private data.
        raise InvalidDocument(f"Invoice structure failed the {error.validator} check.")
    with localcontext() as ctx:
        ctx.prec = 60
        return Validator(document).run()