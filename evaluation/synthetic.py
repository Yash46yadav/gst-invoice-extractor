"""Small deterministic PDF fixtures; never include real invoice data."""


def pdf(pages: list[list[tuple[int, int, str]]]) -> bytes:
    """Create uncompressed ASCII text pages with explicit PDF coordinates."""
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"", b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for lines in pages:
        page_id = len(objects) + 1
        kids.append(f"{page_id} 0 R")
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 800 800] /Resources << /Font << /F1 3 0 R >> >> /Contents {page_id + 1} 0 R >>".encode())
        commands = []
        for x, y, text in lines:
            escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            commands.append(f"BT /F1 10 Tf {x} {y} Td ({escaped}) Tj ET".encode("ascii"))
        content = b"\n".join(commands)
        objects.append(f"<< /Length {len(content)} >>\nstream\n".encode() + content + b"\nendstream")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>".encode()
    output = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, value in enumerate(objects, 1):
        offsets.append(len(output))
        output.extend(f"{index} 0 obj\n".encode() + value + b"\nendobj\n")
    start = len(output)
    output.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode())
    output.extend(f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF".encode())
    return bytes(output)


def table_lines(number="TABLE-001", quantity="2", total="472.00", price_label="MRP"):
    lines = [(30, 760, f"Invoice Number: {number}")]
    for x, text in [(80, "Item Description"), (300, price_label), (360, "Qty"), (410, "Taxable Value"), (510, "CGST"), (570, "SGST"), (650, "Total")]:
        lines.append((x, 700, text))
    for index in range(4):
        y = 660 - index * 60
        for x, text in [(80, f"Synthetic item {index + 1}"), (300, "80.00"), (360, quantity), (410, "100.00"), (510, "9.00"), (570, "9.00"), (650, "118.00")]:
            lines.append((x, y, text))
    lines.extend([(30, 380, "Total"), (650, 380, total)])
    return lines
