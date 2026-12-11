"""Read isolated renderer output over the shared Unix socket."""

import io
import zipfile

import httpx

from backend.app.services.extraction import ExtractionError

MAX_ARCHIVE = 34_000_000
MAX_PAGE = 8_000_000
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

DOCUMENT_ERRORS = {
    b"CORRUPT_FILE": "CORRUPT_FILE",
    b"MULTIPLE_INVOICES": "MULTIPLE_INVOICES",
    b"PASSWORD_PROTECTED": "PASSWORD_PROTECTED",
    b"DOCUMENT_LIMIT": "DOCUMENT_LIMIT",
}


def render_archive(socket_path: str, source: bytes) -> bytes:
    """Return the complete bounded archive for previews or extraction."""
    try:
        transport = httpx.HTTPTransport(uds=socket_path)
        with httpx.Client(
            transport=transport,
            base_url="http://renderer",
            timeout=httpx.Timeout(80, connect=3),
            trust_env=False,
        ) as client:
            with client.stream(
                "POST",
                "/render",
                content=source,
                headers={"Content-Type": "application/octet-stream"},
            ) as response:
                if response.status_code in {413, 422}:
                    code = next(response.iter_raw(chunk_size=64), b"").strip()
                    raise ExtractionError(DOCUMENT_ERRORS.get(code, "RENDERER_UNAVAILABLE"))
                if response.status_code != 200:
                    raise ExtractionError("RENDERER_UNAVAILABLE")
                if response.headers.get("content-type") != "application/zip":
                    raise ExtractionError("RENDERER_UNAVAILABLE")

                content = bytearray()
                for chunk in response.iter_bytes(chunk_size=64 * 1024):
                    if len(content) + len(chunk) > MAX_ARCHIVE:
                        raise ExtractionError("DOCUMENT_LIMIT")
                    content.extend(chunk)
    except httpx.HTTPError:
        raise ExtractionError("RENDERER_UNAVAILABLE") from None

    if not content:
        raise ExtractionError("RENDERER_UNAVAILABLE")
    return bytes(content)


def render_preview(socket_path: str, source: bytes, page_no: int) -> bytes:
    """Read and verify only the requested PNG from the archive."""
    archive_bytes = render_archive(socket_path, source)
    try:
        with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
            page_name = f"{page_no}.png"
            if archive.namelist().count(page_name) != 1:
                raise ExtractionError("RENDERER_UNAVAILABLE")
            info = archive.getinfo(page_name)
            if not 1 <= info.file_size <= MAX_PAGE:
                raise ExtractionError("DOCUMENT_LIMIT")
            with archive.open(info) as stream:
                png = stream.read(MAX_PAGE + 1)
    except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
        if isinstance(exc, ExtractionError):
            raise
        raise ExtractionError("RENDERER_UNAVAILABLE") from None

    if len(png) > MAX_PAGE or not png.startswith(PNG_SIGNATURE):
        raise ExtractionError("RENDERER_UNAVAILABLE")
    return png
