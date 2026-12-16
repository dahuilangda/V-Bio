"""A PostgREST stand-in for the tests that import the wired gateway module."""
from __future__ import annotations

import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ.setdefault("PGRST_JWT_SECRET", "unit-test-secret-0123456789abcdef0123456789abcdef")
os.environ.setdefault("VBIO_RUNTIME_API_TOKEN", "unit-test-runtime-token")


class EmptyTableHandler(BaseHTTPRequestHandler):
    def _answer(self) -> None:
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"[]")

    do_GET = do_POST = do_PATCH = do_PUT = do_DELETE = _answer

    def log_message(self, *_args) -> None:
        return


if "VBIO_POSTGREST_URL" not in os.environ:
    _server = ThreadingHTTPServer(("127.0.0.1", 0), EmptyTableHandler)
    threading.Thread(target=_server.serve_forever, daemon=True).start()
    os.environ["VBIO_POSTGREST_URL"] = f"http://127.0.0.1:{_server.server_port}"
