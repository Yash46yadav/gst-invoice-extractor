import re


def labeled_fields(text):
    lines = [line.strip() for line in text.splitlines()]
    def single(label, value):
        matches = [m.group(1).strip() for line in lines
                   if (m := re.fullmatch(label + r"\s*:\s*(.*)", line, re.I))]
        if len(matches) == 1:
            match = re.fullmatch(value, matches[0])
            if match:
                return match.group(1)
    number = single(r"Invoice (?:No\.?|Number)", r"([A-Za-z0-9][A-Za-z0-9./_-]{0,127})")
    total = single(r"(?:Grand Total|Total|Final Total)", r"(?:INR\s+|₹\s*)?(-?(?:0|[1-9][0-9]{0,15})(?:\.[0-9]{1,6})?)")
    if number and total:
        return {"quality":"partial", "invoice_no":number, "totals":{"grand_total":total}}
