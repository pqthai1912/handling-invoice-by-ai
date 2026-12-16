from io import BytesIO
from pathlib import Path

from PIL import Image

from app.extraction import render_pdf

SAMPLES = {
    "clear": (
        "Vendor: Northwind Parts",
        "Invoice Number: 000184",
        "Invoice Date: 2026-11-20",
        "Currency: USD",
        "Subtotal: 1,250.00",
        "Tax Amount: 100.00",
        "Grand Total: 1,350.00",
    ),
    "no-tax": (
        "Supplier: Harbor Records",
        "Invoice No.: 000022",
        "Issue Date: 2026-12-01",
        "Currency: EUR",
        "Grand Total: 92,50 EUR",
    ),
    "competing-totals": (
        "Seller: Bridge Stationery",
        "Invoice #: 000790",
        "Invoice Date: 2026-12-03",
        "Currency: VND",
        "Total: 100.000 VND",
        "Subtotal: 100.000 VND",
        "Tax Amount: 10.000 VND",
        "Grand Total: 110.000 VND",
        "Total: 55.000 VND",
    ),
}


def make_pdf(*pages: tuple[str, ...]) -> bytes:
    """Build small synthetic documents with public-domain Helvetica test text."""
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(len(pages)))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for index, lines in enumerate(pages):
        content_id = 5 + 2 * index
        objects.append(f"""<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792]
/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>""".encode())
        commands = [
            "0.12 0.23 0.43 rg 44 675 524 65 re f",
            "1 1 1 rg BT /F1 27 Tf 65 699 Td (INVOICE) Tj ET",
            "0.13 0.2 0.31 rg BT /F1 17 Tf 64 633 Td",
        ]
        for line in lines:
            safe = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            commands.append(f"({safe}) Tj 0 -38 Td")
        stream = ("\n".join([*commands, "ET"]) + "\n").encode("ascii")
        objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"endstream")

    pdf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, body in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf.extend(f"{index} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = len(pdf)
    pdf.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        pdf.extend(f"{offset:010d} 00000 n \n".encode())
    pdf.extend(f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return bytes(pdf)


def make_scan(pdf_path: Path) -> bytes:
    output = BytesIO()
    with Image.open(BytesIO(render_pdf(pdf_path))) as image:
        image.convert("RGB").save(output, format="PDF", resolution=180)
    return output.getvalue()


if __name__ == "__main__":
    folder = Path(".local/samples")
    folder.mkdir(parents=True, exist_ok=True)
    for name, lines in SAMPLES.items():
        (folder / f"{name}.pdf").write_bytes(make_pdf(lines))
    (folder / "scanned.pdf").write_bytes(make_scan(folder / "clear.pdf"))
    print(f"Wrote four synthetic samples to {folder.resolve()}")

