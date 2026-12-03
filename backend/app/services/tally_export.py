"""Generate one accounting-mode Tally purchase voucher from an invoice."""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, localcontext
from typing import Any
from xml.etree import ElementTree as ET

PAISE = Decimal("0.01")
DECIMAL = re.compile(r"-?(?:0|[1-9][0-9]{0,15})(?:\.[0-9]{1,6})?")
COMPONENTS = ("cgst", "sgst", "utgst", "igst", "cess", "other_charges", "round_off")


class TallyExportError(ValueError):
    """An invoice or ledger mapping cannot be exported safely."""


@dataclass(frozen=True)
class TallyLedgers:
    """Names of existing ledgers in the target Tally company."""

    company: str
    supplier: str
    purchase: str
    components: Mapping[str, str] = field(default_factory=dict)


def _xml_text(value: str, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise TallyExportError(f"Enter {label}.")
    for char in value:
        code = ord(char)
        if not (
            code in (9, 10, 13)
            or 0x20 <= code <= 0xD7FF
            or 0xE000 <= code <= 0xFFFD
            or 0x10000 <= code <= 0x10FFFF
        ):
            raise TallyExportError(f"{label.capitalize()} contains an invalid XML character.")
    return value


def _amount(
    totals: Mapping[str, Any], key: str, *, required: bool = False,
) -> Decimal:
    raw = totals[key]["value"]
    if raw is None:
        if required:
            raise TallyExportError(f"The invoice is missing {key}.")
        return Decimal("0.00")
    if not isinstance(raw, str) or not DECIMAL.fullmatch(raw):
        raise TallyExportError(f"The invoice has an invalid amount for {key}.")

    value = Decimal(raw)
    quantized = value.quantize(PAISE)
    if value != quantized:
        raise TallyExportError(f"The amount for {key} has fractions smaller than one paisa.")
    if value < 0 and key != "round_off":
        raise TallyExportError(f"The amount for {key} cannot be negative.")
    return quantized


def _child(parent: ET.Element, tag: str, value: str) -> ET.Element:
    node = ET.SubElement(parent, tag)
    node.text = value
    return node


def _ledger_entry(
    voucher: ET.Element, name: str, amount: Decimal, *, party: bool = False,
) -> None:
    entry = ET.SubElement(voucher, "ALLLEDGERENTRIES.LIST")
    _child(entry, "LEDGERNAME", name)
    _child(entry, "ISDEEMEDPOSITIVE", "Yes" if amount < 0 else "No")
    if party:
        _child(entry, "ISPARTYLEDGER", "Yes")
    _child(entry, "AMOUNT", format(amount, ".2f"))


def purchase_voucher_xml(document: Mapping[str, Any], ledgers: TallyLedgers) -> bytes:
    """Serialize a schema-valid INR invoice into a balanced purchase voucher."""
    if document["currency"]["value"] != "INR":
        raise TallyExportError("Tally export currently supports INR invoices.")

    number = _xml_text(document["invoice_no"]["value"], "invoice number")
    raw_date = document["invoice_date"]["value"]
    try:
        issued = date.fromisoformat(raw_date)
        if issued.isoformat() != raw_date:
            raise ValueError
    except (TypeError, ValueError):
        raise TallyExportError("The invoice date must use YYYY-MM-DD.") from None

    company = _xml_text(ledgers.company, "the Tally company name")
    supplier = _xml_text(ledgers.supplier, "the supplier ledger")
    purchase = _xml_text(ledgers.purchase, "the purchase ledger")
    totals = document["totals"]

    with localcontext() as context:
        context.prec = 40
        taxable = _amount(totals, "taxable_value", required=True)
        grand_total = _amount(totals, "grand_total", required=True)
        if taxable <= 0 or grand_total <= 0:
            raise TallyExportError("Enter positive taxable and grand totals.")

        entries = [(purchase, -taxable)]
        for key in COMPONENTS:
            amount = _amount(totals, key)
            if amount:
                name = _xml_text(ledgers.components.get(key, ""), f"the {key} ledger")
                entries.append((name, -amount))

        if grand_total + sum(amount for _, amount in entries) != 0:
            raise TallyExportError("The purchase and tax amounts do not balance with the supplier total.")

    envelope = ET.Element("ENVELOPE")
    header = ET.SubElement(envelope, "HEADER")
    _child(header, "TALLYREQUEST", "Import Data")
    body = ET.SubElement(envelope, "BODY")
    request = ET.SubElement(body, "IMPORTDATA")
    description = ET.SubElement(request, "REQUESTDESC")
    _child(description, "REPORTNAME", "Vouchers")
    settings = ET.SubElement(description, "STATICVARIABLES")
    _child(settings, "SVCURRENTCOMPANY", company)
    data = ET.SubElement(request, "REQUESTDATA")
    message = ET.SubElement(data, "TALLYMESSAGE")
    voucher = ET.SubElement(
        message,
        "VOUCHER",
        VCHTYPE="Purchase",
        ACTION="Create",
        OBJVIEW="Accounting Voucher View",
    )
    _child(voucher, "DATE", issued.isoformat().replace("-", ""))
    _child(voucher, "VOUCHERTYPENAME", "Purchase")
    _child(voucher, "PERSISTEDVIEW", "Accounting Voucher View")
    _child(voucher, "ISINVOICE", "No")
    _child(voucher, "PARTYLEDGERNAME", supplier)
    _child(voucher, "REFERENCE", number)

    _ledger_entry(voucher, supplier, grand_total, party=True)
    for ledger, amount in entries:
        _ledger_entry(voucher, ledger, amount)

    return ET.tostring(envelope, encoding="utf-8", xml_declaration=True)