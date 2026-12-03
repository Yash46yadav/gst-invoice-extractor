"""Verify the generated voucher structure and ledger arithmetic."""

from decimal import Decimal
from xml.etree import ElementTree as ET

import pytest

from backend.app.services.tally_export import (
    TallyExportError,
    TallyLedgers,
    purchase_voucher_xml,
)
from test_gst_validation import invoice as invoice_fixture  # noqa: F401


def ledgers(**components: str) -> TallyLedgers:
    return TallyLedgers(
        company="Demo & Co",
        supplier="Office <Supply>",
        purchase="Local Purchases",
        components=components,
    )


def test_purchase_voucher_is_balanced(invoice_fixture: dict) -> None:
    data = purchase_voucher_xml(
        invoice_fixture, ledgers(cgst="Input CGST", sgst="Input SGST"),
    )
    root = ET.fromstring(data)
    voucher = root.find(".//VOUCHER")
    assert voucher is not None
    assert root.findtext(".//SVCURRENTCOMPANY") == "Demo & Co"
    assert voucher.attrib["VCHTYPE"] == "Purchase"
    assert voucher.findtext("DATE") == "20260401"
    assert voucher.findtext("REFERENCE") == "INV/26-01"

    postings = {
        entry.findtext("LEDGERNAME"): (
            entry.findtext("AMOUNT"), entry.findtext("ISDEEMEDPOSITIVE"),
        )
        for entry in voucher.findall("ALLLEDGERENTRIES.LIST")
    }
    assert postings == {
        "Office <Supply>": ("118.00", "No"),
        "Local Purchases": ("-100.00", "Yes"),
        "Input CGST": ("-9.00", "Yes"),
        "Input SGST": ("-9.00", "Yes"),
    }
    assert sum(Decimal(amount) for amount, _ in postings.values()) == 0


def test_signed_round_off(invoice_fixture: dict) -> None:
    invoice_fixture["totals"]["round_off"]["value"] = "-0.25"
    invoice_fixture["totals"]["grand_total"]["value"] = "117.75"

    root = ET.fromstring(purchase_voucher_xml(
        invoice_fixture,
        ledgers(cgst="Input CGST", sgst="Input SGST", round_off="Round Off"),
    ))
    entry = root.find(".//ALLLEDGERENTRIES.LIST[LEDGERNAME='Round Off']")
    assert entry is not None
    assert entry.findtext("AMOUNT") == "0.25"
    assert entry.findtext("ISDEEMEDPOSITIVE") == "No"


def test_requires_mapping_for_nonzero_component(invoice_fixture: dict) -> None:
    with pytest.raises(TallyExportError, match="sgst ledger"):
        purchase_voucher_xml(invoice_fixture, ledgers(cgst="Input CGST"))


def test_rejects_unbalanced_voucher(invoice_fixture: dict) -> None:
    invoice_fixture["totals"]["grand_total"]["value"] = "119"

    with pytest.raises(TallyExportError, match="do not balance"):
        purchase_voucher_xml(
            invoice_fixture, ledgers(cgst="Input CGST", sgst="Input SGST"),
        )


def test_rejects_fractional_paisa(invoice_fixture: dict) -> None:
    invoice_fixture["totals"]["cgst"]["value"] = "9.001"

    with pytest.raises(TallyExportError, match="smaller than one paisa"):
        purchase_voucher_xml(
            invoice_fixture, ledgers(cgst="Input CGST", sgst="Input SGST"),
        )


def test_rejects_invalid_xml_characters(invoice_fixture: dict) -> None:
    invoice_fixture["invoice_no"]["value"] = "INV\x00A"

    with pytest.raises(TallyExportError, match="invalid XML character"):
        purchase_voucher_xml(invoice_fixture, ledgers())