"""Score labeled invoice predictions without printing field values."""

import argparse
import json
import unicodedata
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Any

from backend.app.validators.engine import contract

NUMERIC = {
    "quantity", "unit_price", "discount_amount", "taxable_value", "cess_amount",
    "rate_pct", "amount", "cgst", "sgst", "utgst", "igst", "cess",
    "other_charges", "round_off", "grand_total",
}


def flatten(document: dict) -> dict[tuple[str, ...], Any]:
    """Flatten values using stable row IDs for line alignment."""
    result = {}

    def visit(node: Any, path: tuple[str, ...]) -> None:
        if isinstance(node, dict) and "confidence" in node and "value" in node:
            value = node["value"]
            if value is not None:
                if path[-1] in NUMERIC:
                    value = Decimal(value)
                else:
                    value = " ".join(unicodedata.normalize("NFC", value).split())
            result[path] = value
        elif isinstance(node, dict):
            for key, child in node.items():
                if key not in {"row_id", "schema_version"}:
                    visit(child, (*path, key))
        elif isinstance(node, list):
            ids = [row["row_id"] for row in node]
            if len(set(ids)) != len(ids):
                raise ValueError("Duplicate evaluation row ID")
            for row in node:
                visit(row, (*path, row["row_id"]))

    visit(document, ())
    return result


def score(records: list[dict]) -> dict:
    """Compute expected-field accuracy, row errors and exact invoice matches."""
    correct: Counter = Counter()
    total: Counter = Counter()
    exact = missed = extra = spurious = 0
    for record in records:
        expected, predicted = record["expected"], record["predicted"]
        if not all(contract().is_valid(doc) for doc in (expected, predicted)):
            raise ValueError("Evaluation document failed the invoice contract")
        truth, actual = flatten(expected), flatten(predicted)
        eids = {row["row_id"] for row in expected["items"]}
        pids = {row["row_id"] for row in predicted["items"]}
        missed += len(eids - pids)
        extra += len(pids - eids)
        exact += int(truth == actual and eids == pids)
        for key, value in truth.items():
            if value is None:
                continue
            label = ".".join(("items", "*", *key[2:]) if key[0] == "items" else key)
            total[label] += 1
            correct[label] += int(actual.get(key) == value)
        spurious += sum(value is not None and truth.get(key) is None for key, value in actual.items())
    n = sum(total.values())
    return {
        "invoices": len(records), "applicable_fields": n,
        "field_accuracy": sum(correct.values()) / n if n else None,
        "zero_edit_rate": exact / len(records) if records else None,
        "missing_rows": missed, "extra_rows": extra, "spurious_field_values": spurious,
        "by_field": {key: {"correct": correct[key], "count": count,
                           "accuracy": correct[key] / count} for key, count in sorted(total.items())},
    }


def main() -> None:
    """Read a held-out labeled JSONL dataset."""
    parser = argparse.ArgumentParser()
    parser.add_argument("dataset", type=Path)
    args = parser.parse_args()
    with args.dataset.open(encoding="utf-8-sig") as source:
        records = [json.loads(line) for line in source if line.strip()]
    print(json.dumps(score(records), indent=2))


if __name__ == "__main__":
    main()