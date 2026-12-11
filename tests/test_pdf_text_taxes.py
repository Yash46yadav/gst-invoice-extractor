from renderer.fields import labeled_fields


def test_explicit_printed_hsn_and_taxes():
    result = labeled_fields("""Invoice No: TAX-001
Total: INR 118
Item: Paper
Quantity: 2
Unit price: 50
HSN: 4802
Taxable value: 100
CGST rate (%): 9
CGST amount: 9
SGST rate: 9
SGST amount: 9
Total CGST: 9
Total SGST: 9
Total taxable value: 100""")
    assert result["items"][0]["hsn_sac"] == "4802"
    assert result["items"][0]["cgst"] == {"rate_pct": "9", "amount": "9"}
    assert result["totals"] == {"grand_total": "118", "cgst": "9", "sgst": "9", "taxable_value": "100"}


def test_ambiguous_or_unprinted_tax_is_not_invented():
    result = labeled_fields("""Invoice No: TAX-002
Total: INR 118
Item: Paper
Quantity: 2
Unit price: 50
HSN: 4802
HSN: 1234
CGST rate: 9
CGST rate: 18
MRP: 80
Place: Mumbai""")
    assert result["items"] == [{"description": "Paper", "quantity": "2", "unit_price": "50"}]
    assert "place_of_supply_state_code" not in result
    assert result["totals"] == {"grand_total": "118"}
