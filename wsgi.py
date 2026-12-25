"""WSGI entry point for hosting TaskPulse on PythonAnywhere and similar services."""

from __future__ import annotations

import io
import json
import mimetypes
import os
from http import HTTPStatus
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import parse_qs, unquote

from app import DATA_FILE, STATIC_DIR, make_handler
from core.scheduler import SmartTaskScheduler

StartResponse = Callable[[str, list[tuple[str, str]]], Any]
WSGIApplication = Callable[[dict[str, Any], StartResponse], list[bytes]]


def create_wsgi_app(
    storage_path: Optional[Path] = DATA_FILE,
    auto_seed: bool = True,
) -> WSGIApplication:
    """Create a WSGI app using the same API routes and scheduler as app.py."""
    scheduler = SmartTaskScheduler(storage_path=storage_path, auto_seed=auto_seed)
    api_handler = make_handler(scheduler)

    class RequestHandler(api_handler):
        def __init__(self, body: bytes, content_type: str) -> None:
            self.rfile = io.BytesIO(body)
            self.wfile = io.BytesIO()
            self.headers = {
                "Content-Length": str(len(body)),
                "Content-Type": content_type,
            }
            self.response_status = HTTPStatus.OK
            self.response_headers: list[tuple[str, str]] = []

        def send_response(self, code: int, message: Optional[str] = None) -> None:
            self.response_status = HTTPStatus(code)

        def send_header(self, keyword: str, value: str) -> None:
            self.response_headers.append((keyword, value))

        def end_headers(self) -> None:
            pass

    def application(environ: dict[str, Any], start_response: StartResponse) -> list[bytes]:
        method = environ.get("REQUEST_METHOD", "GET").upper()
        path = environ.get("PATH_INFO", "/")
        handler = RequestHandler(b"", "")

        if path.startswith("/api/"):
            if method == "OPTIONS":
                handler.send_response(HTTPStatus.NO_CONTENT)
                handler.send_header("Access-Control-Allow-Origin", "*")
                handler.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS")
                handler.send_header("Access-Control-Allow-Headers", "Content-Type")
                handler.end_headers()
            else:
                try:
                    body_length = int(environ.get("CONTENT_LENGTH") or 0)
                except (TypeError, ValueError):
                    body_length = -1
                if body_length < 0:
                    handler._send_json({"error": "Invalid Content-Length."}, status=HTTPStatus.BAD_REQUEST)
                else:
                    body = environ["wsgi.input"].read(body_length) if body_length else b""
                    handler = RequestHandler(body, environ.get("CONTENT_TYPE", ""))
                    query = parse_qs(environ.get("QUERY_STRING", ""))
                    handler._handle_api("GET" if method == "HEAD" else method, path, query)
        elif method in ("GET", "HEAD"):
            clean = unquote(path).lstrip("/") or "index.html"
            static_root = STATIC_DIR.resolve()
            target = (static_root / clean).resolve()
            try:
                target.relative_to(static_root)
            except ValueError:
                handler._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
            else:
                if not target.is_file():
                    handler._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
                else:
                    content = target.read_bytes()
                    mime, _ = mimetypes.guess_type(str(target))
                    if (mime or "").startswith("text/") or mime == "application/javascript":
                        content_type = f"{mime or 'application/octet-stream'}; charset=utf-8"
                    else:
                        content_type = mime or "application/octet-stream"
                    handler.send_response(HTTPStatus.OK)
                    handler.send_header("Content-Type", content_type)
                    handler.send_header("Content-Length", str(len(content)))
                    handler.send_header("Cache-Control", "no-cache")
                    handler.end_headers()
                    handler.wfile.write(content)
        else:
            handler._send_json({"error": "Method not allowed"}, status=HTTPStatus.METHOD_NOT_ALLOWED)

        response_body = handler.wfile.getvalue()
        if method == "HEAD":
            response_body = b""
        status = handler.response_status
        start_response(f"{status.value} {status.phrase}", handler.response_headers)
        return [response_body]

    return application


def _default_storage_path() -> Optional[Path]:
    return None if os.environ.get("VERCEL") else DATA_FILE


application = create_wsgi_app(storage_path=_default_storage_path())
