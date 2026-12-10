"""Convert one quarantined document into a bounded archive of RGB PNG pages."""

import io
from contextlib import closing
import json
from fields import labeled_fields
from table_fields import INVOICE_NUMBER, read_invoice_table
import sys
import warnings
import zipfile

import pypdfium2 as pdfium
from PIL import Image, ImageOps, UnidentifiedImageError

MAX_BYTES = 10_000_000
MAX_PAGES = 8
MAX_SOURCE_PIXELS = 32_000_000
MAX_EDGE = 1600
MAX_OUTPUT = 32_000_000
Image.MAX_IMAGE_PIXELS = MAX_SOURCE_PIXELS
warnings.simplefilter("error", Image.DecompressionBombWarning)


class Reject(Exception):
    """Contain a safe processing error code."""




def encode(image: Image.Image) -> bytes:
    """Strip metadata and encode a bounded RGB page."""
    image.thumbnail((MAX_EDGE, MAX_EDGE))
    clean = Image.new("RGB", image.size, "white")
    rgba = image.convert("RGBA")
    clean.paste(rgba, mask=rgba.getchannel("A"))
    output = io.BytesIO()
    clean.save(output, "PNG")
    return output.getvalue()


def pages(raw: bytes, evidence: dict):
    """Yield sanitized pages from one PDF, JPEG or PNG."""
    if raw.startswith(b"%PDF-"):
        try:
            document = pdfium.PdfDocument(raw)
        except pdfium.PdfiumError as exc:
            if "password" in str(exc).lower():
                raise Reject("PASSWORD_PROTECTED") from None
            raise Reject("CORRUPT_FILE") from None
        with document:
            if not 1 <= len(document) <= MAX_PAGES:
                raise Reject("DOCUMENT_LIMIT")
            identities = set()
            for index in range(len(document)):
                with closing(document[index]) as identity_page:
                    with closing(identity_page.get_textpage()) as layer:
                        if layer.count_chars() <= 16000:
                            identities.update(INVOICE_NUMBER.findall(layer.get_text_bounded()))
            if len(identities) > 1:
                raise Reject("MULTIPLE_INVOICES")
            for index in range(len(document)):
                page = document[index]
                try:
                    width, height = page.get_size()
                    if min(width, height) <= 0:
                        raise Reject("CORRUPT_FILE")
                    scale = min(2.0, MAX_EDGE / max(width, height))
                    bitmap = page.render(scale=scale)
                    if len(document) == 1:
                        layer = page.get_textpage()
                        try:
                            if layer.count_chars() <= 16000:
                                prediction = labeled_fields(layer.get_text_bounded())
                                if prediction is None:
                                    prediction = read_invoice_table(layer)
                                evidence.update(prediction or {})
                        finally:
                            layer.close()
                    try:
                        yield encode(bitmap.to_pil())
                    finally:
                        bitmap.close()
                finally:
                    page.close()
    else:
        with Image.open(io.BytesIO(raw), formats=("JPEG", "PNG")) as image:
            if image.width * image.height > MAX_SOURCE_PIXELS or image.n_frames != 1:
                raise Reject("DOCUMENT_LIMIT")
            image.load()
            yield encode(ImageOps.exif_transpose(image))


def main() -> None:
    """Write output only after all pages render successfully."""
    raw = sys.stdin.buffer.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise Reject("DOCUMENT_LIMIT")
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_STORED) as output:
        evidence = {}
        for index, page in enumerate(pages(raw, evidence), start=1):
            if archive.tell() + len(page) > MAX_OUTPUT:
                raise Reject("DOCUMENT_LIMIT")
            output.writestr(f"{index}.png", page)
        if evidence:
            output.writestr("fields.json", json.dumps(evidence))
    sys.stdout.buffer.write(archive.getvalue())


if __name__ == "__main__":
    try:
        main()
    except Reject as exc:
        sys.stderr.write(str(exc))
        sys.exit(2)
    except (Image.DecompressionBombError, Image.DecompressionBombWarning, MemoryError):
        sys.stderr.write("DOCUMENT_LIMIT")
        sys.exit(2)
    except (UnidentifiedImageError, OSError, ValueError, RuntimeError, pdfium.PdfiumError):
        sys.stderr.write("CORRUPT_FILE")
        sys.exit(2)
