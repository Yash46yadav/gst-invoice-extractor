"""Run the existing PDF renderer over a local Unix socket."""

import os
import socketserver
import subprocess
import sys
from http.server import BaseHTTPRequestHandler

SOCKET = "/run/gst-renderer/render.sock"
MAX_SOURCE = 10_000_000
MAX_ARCHIVE = 34_000_000


class RenderHandler(BaseHTTPRequestHandler):
    """Accept one bounded source document and return its rendered ZIP."""

    timeout = 15

    def log_message(self, _format, *_args):
        """Keep request contents out of the renderer log."""

    def reply(self, status: int, content_type: str, body: bytes) -> None:
        """Write a complete response and close the connection."""
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def do_POST(self) -> None:
        """Render one document using the existing command-line entry point."""
        if self.path != "/render":
            self.reply(404, "text/plain", b"NOT_FOUND")
            return

        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            size = 0
        if not 1 <= size <= MAX_SOURCE:
            self.reply(413, "text/plain", b"DOCUMENT_LIMIT")
            return

        try:
            source = self.rfile.read(size)
            if len(source) != size:
                self.reply(400, "text/plain", b"INVALID_REQUEST")
                return
            result = subprocess.run(
                [sys.executable, "-I", "/opt/renderer/render.py"],
                input=source,
                capture_output=True,
                timeout=70,
                check=False,
            )
        except subprocess.TimeoutExpired:
            self.reply(422, "text/plain", b"DOCUMENT_LIMIT")
            return
        except OSError:
            self.reply(503, "text/plain", b"RENDERER_UNAVAILABLE")
            return

        if result.returncode != 0:
            code = result.stderr.strip()
            if code in {b"CORRUPT_FILE", b"PASSWORD_PROTECTED", b"DOCUMENT_LIMIT", b"MULTIPLE_INVOICES"}:
                self.reply(422, "text/plain", code)
            else:
                self.reply(503, "text/plain", b"RENDERER_UNAVAILABLE")
            return

        if not 1 <= len(result.stdout) <= MAX_ARCHIVE:
            self.reply(422, "text/plain", b"DOCUMENT_LIMIT")
            return
        self.reply(200, "application/zip", result.stdout)


def main() -> None:
    """Serve one render at a time on a group-accessible socket."""
    if os.path.exists(SOCKET):
        os.unlink(SOCKET)
    os.umask(0o117)
    with socketserver.UnixStreamServer(SOCKET, RenderHandler) as server:
        print("Renderer listening on the Unix socket.", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
