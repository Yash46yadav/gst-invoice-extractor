"""Parse page predictions and construct the Phase 1 invoice contract."""

import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, create_model

from backend.app.validators.engine import contract

HEADER = ("invoice_no", "invoice_date", "currency", "place_of_supply_state_code", "supply_context")
PARTY = ("name", "gstin", "state_code")
TEXT = ("description", "hsn_sac", "unit")
NUMBERS = ("quantity", "unit_price", "discount_amount", "taxable_value", "cess_amount")
TAXES = ("cgst", "sgst", "utgst", "igst")
TOTALS = ("taxable_value", *TAXES, "cess", "other_charges", "round_off", "grand_total")
DECIMAL = r"^-?(0|[1-9][0-9]{0,15})(\.[0-9]{1,6})?$"
INR_AMOUNT = re.compile(r"^INR[ \t]+(-?(?:0|[1-9][0-9]{0,15})(?:\.[0-9]{1,6})?)$", re.I)
LOG = logging.getLogger(__name__)


class ExtractionError(Exception):
    """Carry a stable failure code across the worker boundary."""


class DuplicateKeyError(ValueError):
    """Identify a duplicate JSON field without retaining its value."""

    def __init__(self, key: str) -> None:
        super().__init__("duplicate key")
        self.key = key


@dataclass(frozen=True)
class JsonNumber:
    """Retain a JSON number's lexical form without binary-float conversion."""

    raw: str


def field_path(parts: Any) -> str:
    """Render a bounded JSON pointer containing field names and indexes only."""
    escaped = [str(part).replace("~", "~0").replace("/", "~1") for part in parts]
    return "/" + "/".join(escaped) if escaped else "/"


def diagnostic(code: str, paths: list[str]) -> None:
    """Log only a stable validation code and bounded field paths."""
    safe = sorted(set(paths))[:20] or ["/"]
    LOG.warning("extraction_validation code=%s paths=%s", code, ",".join(safe))


def json_type(value: Any) -> str:
    """Return a JSON type name without rendering the value."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, str):
        return "string"
    if isinstance(value, (int, float, JsonNumber)):
        return "number"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return "unknown"


def page_schema_diagnostics(exc: ValidationError) -> None:
    """Log allowlisted paths, validation codes and types without input values."""
    expected = {
        "extra_forbidden": "forbidden",
        "list_type": "array",
        "literal_error": "enum_string",
        "missing": "required",
        "model_type": "object",
        "string_pattern_mismatch": "decimal_string",
        "string_too_long": "string",
        "string_too_short": "string",
        "string_type": "string",
    }
    for error in exc.errors(include_url=False, include_context=False):
        code = str(error["type"])
        loc = tuple(error["loc"])
        if code == "extra_forbidden":
            loc = (*loc[:-1], "*")
        actual = "missing" if code == "missing" else json_type(error.get("input"))
        LOG.warning(
            "page_schema path=%s code=%s expected=%s actual=%s",
            field_path(loc), code, expected.get(code, "schema_defined"), actual,
        )


class Strict(BaseModel):
    """Reject unrecognized fields and implicit type conversion."""

    model_config = ConfigDict(extra="forbid", strict=True)


def fields(names: tuple[str, ...], numeric: bool = False) -> dict:
    """Describe bounded, optional scalar transcription fields."""
    return {
        name: (
            str | None,
            Field(default=None, min_length=1, max_length=2048,
                  pattern=DECIMAL if numeric else None),
        )
        for name in names
    }


Party = create_model("Party", __base__=Strict, **fields(PARTY))
Tax = create_model("Tax", __base__=Strict, **fields(("rate_pct", "amount"), True))
Line = create_model(
    "Line", __base__=Strict, **fields(TEXT), **fields(NUMBERS, True),
    **{name: (Tax | None, None) for name in TAXES},
)
Totals = create_model("Totals", __base__=Strict, **fields(TOTALS, True))
Page = create_model(
    "Page", __base__=Strict,
    quality=(Literal["readable", "partial", "unreadable"], ...),
    **fields(HEADER), seller=(Party | None, None), buyer=(Party | None, None),
    totals=(Totals | None, None), items=(list[Line], Field(default_factory=list, max_length=2000)),
)


def unique_keys(pairs: list[tuple[str, Any]]) -> dict:
    """Reject conflicting duplicate keys in model JSON."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise DuplicateKeyError(key)
        result[key] = value
    return result


def normalize_quantities(obj: Any) -> Any:
    """Convert supported JSON numbers only at /items/*/quantity to strings."""
    if not isinstance(obj, dict):
        return obj
    items = obj.get("items")
    if not isinstance(items, list):
        return obj
    for item in items:
        if not isinstance(item, dict):
            continue
        quantity = item.get("quantity")
        if isinstance(quantity, JsonNumber) and re.fullmatch(DECIMAL, quantity.raw):
            item["quantity"] = quantity.raw
    return obj


def _plain_party_name(value: Any) -> str | None:
    """Return a bounded plain name, excluding identifier-like scalar values."""
    if not isinstance(value, str):
        return None
    name = " ".join(value.split())
    if not 1 <= len(name) <= 2048 or not any(char.isalpha() for char in name):
        return None
    if re.fullmatch(r"[0-9]{2}[A-Z0-9]{13}", name, re.I):
        return None
    if not all(
        char.isalnum() or char.isspace() or char in "&'’.,()/+-"
        for char in name
    ):
        return None
    return name


def _inr_amount(value: Any) -> str | None:
    """Remove an explicit INR prefix only from a complete narrow amount string."""
    match = INR_AMOUNT.fullmatch(value) if isinstance(value, str) else None
    return match.group(1) if match else None


def normalize_output_shapes(obj: Any) -> Any:
    """Recover only deterministic party-name and INR amount output shapes."""
    if not isinstance(obj, dict):
        return obj

    for role in ("seller", "buyer"):
        name = _plain_party_name(obj.get(role))
        if name is not None:
            obj[role] = {"name": name}

    items = obj.get("items")
    if isinstance(items, list):
        for item in items:
            if not isinstance(item, dict):
                continue
            for key in ("unit_price", "discount_amount", "taxable_value", "cess_amount"):
                amount = _inr_amount(item.get(key))
                if amount is not None:
                    item[key] = amount
            for tax in TAXES:
                detail = item.get(tax)
                if isinstance(detail, dict):
                    amount = _inr_amount(detail.get("amount"))
                    if amount is not None:
                        detail["amount"] = amount

    totals = obj.get("totals")
    if isinstance(totals, dict):
        for key in TOTALS:
            amount = _inr_amount(totals.get(key))
            if amount is not None:
                totals[key] = amount
    return obj


def normalize_item_shape(obj: dict) -> list[dict]:
    """Remove only misplaced invoice totals from item objects."""
    findings = []
    for index, item in enumerate(obj.get("items", [])):
        if not isinstance(item, dict):
            continue
        removed = [key for key in ("grand_total", "other_charges", "taxes") if key in item]
        for key in removed:
            del item[key]
        if removed:
            findings.append({"rule_id": "MISPLACED_ITEM_FIELD", "severity": "warning",
                             "path": f"/items/{index}", "message": "Removed misplaced invoice field."})
    return findings


def parse(text: str) -> dict:
    """Parse exactly one page prediction."""
    if len(text) > 160_000:
        raise ValueError("prediction too large")
    try:
        obj = json.loads(
            text, object_pairs_hook=unique_keys,
            parse_int=JsonNumber, parse_float=JsonNumber,
        )
    except DuplicateKeyError as exc:
        diagnostic("DUPLICATE_KEYS", [field_path((exc.key,))])
        raise
    except json.JSONDecodeError:
        diagnostic("JSON_PARSING", ["/"])
        raise
    try:
        obj = normalize_output_shapes(normalize_quantities(obj))
        findings = normalize_item_shape(obj)
        page = Page.model_validate(obj).model_dump(exclude_none=True)
        if findings:
            page["_review_findings"] = findings
        return page
    except ValidationError as exc:
        diagnostic("PAGE_SCHEMA_VALIDATION", [field_path(error["loc"]) for error in exc.errors()])
        page_schema_diagnostics(exc)
        raise


def predict(generate: Callable[[bool], tuple[str, str]]) -> tuple[str, dict]:
    """Retry once, then remove one complete Markdown fence if present."""
    for retry in (False, True):
        version, text = generate(retry)
        try:
            return version, parse(text)
        except (ValueError, ValidationError, RecursionError):
            if retry:
                fence = re.fullmatch(r"\s*```(?:json)?\s*(.*?)\s*```\s*", text, re.S)
                if fence:
                    try:
                        return version, parse(fence.group(1))
                    except (ValueError, RecursionError):
                        pass
    raise ExtractionError("MODEL_INVALID_OUTPUT")


def leaf(value: str | None = None, page: int | None = None) -> dict:
    """Store source evidence without inventing a confidence estimate."""
    return {"value": value, "confidence": None, "page": page if value is not None else None}


def group(names: tuple[str, ...], raw: dict, page: int | None) -> dict:
    """Wrap every expected group field, including missing fields."""
    return {name: leaf(raw.get(name), page) for name in names}


def assemble(pages: list[dict]) -> tuple[dict, list[dict], str]:
    """Merge page evidence, retain partial rows and identify conflicting values."""
    if len(pages) > 1:
        identities = {page.get("invoice_no") for page in pages}
        if len(identities - {None, ""}) > 1:
            raise ExtractionError("MULTIPLE_INVOICES")
        if None in identities or "" in identities or any(
            page.get("quality") == "unreadable" for page in pages
        ):
            raise ExtractionError("INVOICE_IDENTITY_UNCONFIRMED")
    doc = {
        "schema_version": "1.0", **group(HEADER, {}, None),
        "seller": group(PARTY, {}, None), "buyer": group(PARTY, {}, None),
        "items": [], "totals": group(TOTALS, {}, None),
    }
    conflicts: set[str] = set()
    findings = []
    partial = False
    readable = False

    def merge(target: dict, keys: tuple[str, ...], raw: dict, prefix: str, page: int) -> None:
        for key in keys:
            value = raw.get(key)
            path = f"{prefix}/{key}"
            if value is None or path in conflicts:
                continue
            old = target[key]["value"]
            if old is not None and old != value:
                target[key] = leaf()
                conflicts.add(path)
                findings.append({
                    "rule_id": "PAGE_CONFLICT", "severity": "error", "path": path,
                    "message": "Pages disagree. Check this field against the source.",
                })
            elif old is None:
                target[key] = leaf(value, page)

    for page_no, page in enumerate(pages, 1):
        findings.extend(page.pop("_review_findings", []))
        partial |= page["quality"] != "readable"
        if page["quality"] == "unreadable":
            continue
        merge(doc, HEADER, page, "", page_no)
        for name, keys in (("seller", PARTY), ("buyer", PARTY), ("totals", TOTALS)):
            merge(doc[name], keys, page.get(name) or {}, f"/{name}", page_no)
        for index, item in enumerate(page.get("items", []), 1):
            if not any(item.values()):
                continue
            row = {"row_id": f"p{page_no}-r{index}", **group(TEXT + NUMBERS, item, page_no)}
            for tax in TAXES:
                row[tax] = group(("rate_pct", "amount"), item.get(tax) or {}, page_no)
            doc["items"].append(row)
        readable |= any(
            value for key, value in page.items() if key != "quality"
        )
    if len(doc["items"]) > 2000:
        raise ExtractionError("DOCUMENT_LIMIT")
    assembled_errors = list(contract().iter_errors(doc))
    if assembled_errors:
        diagnostic("ASSEMBLED_INVOICE_VALIDATION", [field_path(error.absolute_path) for error in assembled_errors])
        raise ExtractionError("MODEL_INVALID_OUTPUT")
    reason = "MANUAL_ENTRY_REQUIRED" if not readable else "PARTIAL_EXTRACTION" if partial else "VERIFY_EXTRACTION"
    return doc, findings, reason
