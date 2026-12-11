"""Small typed HTTP and persistence helpers for the local Python services."""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Iterator
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.getenv("APP_DATA", str(ROOT / "runtime")))
DATA.mkdir(parents=True, exist_ok=True)


class Problem(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def required(data: dict[str, Any], key: str, max_length: int = 2000) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip() or len(value) > max_length:
        raise Problem(400, f"{key} must contain 1 to {max_length} characters.")
    return value.strip()


@contextmanager
def database(name: str, write: bool = False) -> Iterator[sqlite3.Connection]:
    db = sqlite3.connect(DATA / name, timeout=10)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys = ON")
        if write:
            db.execute("BEGIN IMMEDIATE")
        with db:
            yield db
    finally:
        db.close()


def call_json(url: str, data: object, timeout: int = 60) -> Any:
    body = json.dumps(data).encode()
    request = Request(url, body, {"Content-Type": "application/json"}, method="POST")
    with urlopen(request, timeout=timeout) as response:
        return json.load(response)


def serve(port: int, dispatch: Callable[[str, str, dict[str, Any]], Any]) -> None:
    allowed_origin = f"http://127.0.0.1:{os.getenv('UI_PORT', '8000')}"

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.respond("GET")

        def do_POST(self) -> None:
            self.respond("POST")

        def respond(self, verb: str) -> None:
            try:
                if self.headers.get("Origin") not in (None, allowed_origin):
                    raise Problem(403, "Origin is unavailable for this local service.")
                body: dict[str, Any] = {}
                if verb == "POST":
                    if self.headers.get_content_type() != "application/json":
                        raise Problem(415, "Use application/json.")
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 < length <= 2_000_000:
                        raise Problem(413, "Request size is outside the supported range.")
                    body = json.loads(self.rfile.read(length))
                    if not isinstance(body, dict):
                        raise Problem(400, "Request body must be a JSON object.")
                result = dispatch(verb, self.path.split("?", 1)[0], body)
                status = 200
            except Problem as exc:
                status, result = exc.status, {"error": str(exc)}
            except (UnicodeError, ValueError):
                status, result = 400, {"error": "Invalid JSON or request value."}
            except Exception as exc:
                print(f"Service error: {type(exc).__name__}", flush=True)
                status, result = 500, {"error": "Service could not complete this request."}
            payload = json.dumps(result, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        print(f"Service listening on http://127.0.0.1:{port}", flush=True)
        server.serve_forever()
