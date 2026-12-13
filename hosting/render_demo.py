"""Serve isolated browser sessions of the capstone's offline demo."""

import hashlib
import hmac
import http.client
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[1]
PORT = int(os.getenv("PORT", "10000"))
RENDER_HOST = os.getenv("RENDER_EXTERNAL_HOSTNAME")
COOKIE = "capstone_demo"
KEY = secrets.token_bytes(32)
IDLE_LIMIT = 15 * 60
SLOTS = 3
MAX_BODY = 2_000_000
BASE_PORT = int(os.getenv("DEMO_BASE_PORT", "17100"))
CSP = "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/console.js": ("console.js", "application/javascript; charset=utf-8"),
}
ROUTE = re.compile(r"/api/(?:inbox(?:/[A-Za-z0-9_.-]+)?|(?:knowledge|scope)/v1/[a-z0-9/-]+)")


def signed(key: str) -> str:
    digest = hmac.new(KEY, key.encode(), hashlib.sha256).hexdigest()
    return f"{key}.{digest}"


class Session:
    def __init__(self, slot: int, scratch: Path):
        self.ui = BASE_PORT + slot * 3
        self.scratch = scratch
        self.storage = scratch / str(slot)
        self.storage.mkdir()
        self.processes: list[subprocess.Popen] = []
        self.lock = threading.Lock()
        self.users = 0
        self.last_used = time.monotonic()

    def start(self) -> None:
        with self.lock:
            if self.processes and all(proc.poll() is None for proc in self.processes):
                return
            if self.processes:
                raise RuntimeError("A demo service stopped.")
            brain, scope = self.ui + 1, self.ui + 2
            env = dict(os.environ, APP_DATA=str(self.storage), UI_PORT=str(self.ui),
                       KNOWLEDGE_PORT=str(brain), SCOPE_PORT=str(scope),
                       KNOWLEDGE_URL=f"http://127.0.0.1:{brain}", AI_PROVIDER="offline",
                       ANTHROPIC_API_KEY="", INBOX_AUTO_SEND="0", CRAWL_ON_START="0",
                       ENABLE_DAILY_CRAWL="0", PYTHONDONTWRITEBYTECODE="1")
            for command in (
                [sys.executable, "-m", "task1_knowledge.app"],
                [sys.executable, "-m", "task3_scope.app"],
                ["node", "--disable-warning=ExperimentalWarning", "task2_inbox/server.ts"],
            ):
                self.processes.append(subprocess.Popen(command, cwd=ROOT, env=env))
            deadline = time.monotonic() + 12
            for port in (brain, scope, self.ui):
                while time.monotonic() < deadline:
                    if any(proc.poll() is not None for proc in self.processes):
                        raise RuntimeError("A demo service did not start.")
                    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
                    try:
                        connection.request("GET", "/health")
                        response = connection.getresponse()
                        if response.status == 200:
                            break
                    except OSError:
                        pass
                    finally:
                        connection.close()
                    time.sleep(0.1)
                else:
                    raise RuntimeError("Demo startup timed out.")

    def stop(self) -> None:
        for proc in self.processes:
            if proc.poll() is None:
                proc.terminate()
        for proc in self.processes:
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        storage = self.storage.resolve()
        if storage.parent != self.scratch or storage.name != self.storage.name:
            raise RuntimeError("Demo session storage is outside its scratch directory.")
        shutil.rmtree(storage)


class SessionPool:
    def __init__(self, scratch: Path):
        self.scratch = scratch
        self.sessions: dict[str, Session] = {}
        self.lock = threading.Lock()

    def acquire(self, key: str) -> Session | None:
        with self.lock:
            now = time.monotonic()
            for token, session in list(self.sessions.items()):
                if session.users == 0 and now - session.last_used > IDLE_LIMIT:
                    session.stop()
                    del self.sessions[token]
            if key not in self.sessions:
                busy = {session.ui for session in self.sessions.values()}
                slot = next((i for i in range(SLOTS) if BASE_PORT + i * 3 not in busy), None)
                if slot is None:
                    return None
                self.sessions[key] = Session(slot, self.scratch)
            session = self.sessions[key]
            session.users += 1
            return session

    def release(self, session: Session, failed: bool) -> None:
        with self.lock:
            session.users -= 1
            session.last_used = time.monotonic()
            if failed and session.users == 0:
                for key, current in self.sessions.items():
                    if current is session:
                        session.stop()
                        del self.sessions[key]
                        break


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args) -> None:
        pass

    def send(self, status: int, body: bytes, content_type: str, cookie: str | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        if cookie:
            secure = "; Secure" if RENDER_HOST else ""
            self.send_header("Set-Cookie", f"{COOKIE}={cookie}; Path=/; HttpOnly; SameSite=Lax{secure}")
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, status: int, data: dict) -> None:
        self.send(status, json.dumps(data).encode(), "application/json; charset=utf-8")

    def session_key(self) -> str | None:
        cookies = SimpleCookie()
        try:
            cookies.load(self.headers.get("Cookie", ""))
        except CookieError:
            return None
        received = cookies.get(COOKIE)
        if received and re.fullmatch(r"[\w-]{32}\.[0-9a-f]{64}", received.value, re.ASCII):
            key = received.value.split(".", 1)[0]
            if hmac.compare_digest(received.value, signed(key)):
                return key
        return None

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if path == "/health":
            self.send_json(200, {"status": "ok", "mode": "offline"})
        elif path in ASSETS:
            asset, mime = ASSETS[path]
            cookie = signed(secrets.token_urlsafe(24)) if path == "/" and not self.session_key() else None
            self.send(200, (ROOT / "operator_ui" / asset).read_bytes(), mime, cookie)
        else:
            self.forward(path)

    def do_POST(self) -> None:
        path = urlsplit(self.path).path
        origin = self.headers.get("Origin")
        own_origin = f"https://{RENDER_HOST}" if RENDER_HOST else f"http://{self.headers.get('Host')}"
        if origin and origin != own_origin:
            self.send_json(403, {"error": "Open the demo directly before making changes."})
        elif path == "/api/knowledge/v1/ingestion":
            self.send_json(403, {"error": "This hosted demo uses the bundled help center references."})
        else:
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = 0
            if not 0 < length <= MAX_BODY:
                self.send_json(413, {"error": "Request size is outside the supported range."})
            else:
                self.connection.settimeout(15)
                try:
                    body = self.rfile.read(length)
                except TimeoutError:
                    self.send_json(408, {"error": "The request timed out."})
                    return
                if len(body) != length:
                    self.send_json(400, {"error": "Incomplete request body."})
                    return
                self.forward(path, body)

    def forward(self, path: str, body: bytes | None = None) -> None:
        if not ROUTE.fullmatch(path):
            self.send_json(404, {"error": "Route not found."})
            return
        key = self.session_key()
        if key is None:
            self.send_json(403, {"error": "Reload the console to start a demo session."})
            return
        session = POOL.acquire(key)
        if session is None:
            self.send_json(503, {"error": "All demo sessions are in use. Try again later."})
            return
        failed = False
        connection = http.client.HTTPConnection("127.0.0.1", session.ui, timeout=60)
        try:
            session.start()
            headers = {"Content-Type": self.headers.get("Content-Type", "application/json")}
            connection.request(self.command, path, body=body, headers=headers)
            response = connection.getresponse()
            status = response.status
            data = response.read()
            mime = response.getheader("Content-Type", "application/json")
        except (OSError, RuntimeError, http.client.HTTPException):
            failed = True
            self.send_json(503, {"error": "The demo service is unavailable. Try again shortly."})
            return
        finally:
            connection.close()
            POOL.release(session, failed)
        self.send(status, data, mime)


if __name__ == "__main__":
    import tempfile

    def shutdown(*_args):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, shutdown)
    directory = Path(os.getenv("DEMO_TMP_DIR") or tempfile.gettempdir()).resolve()
    scratch = directory / f"capstone-sessions-{secrets.token_hex(12)}"
    scratch.mkdir()
    POOL = SessionPool(scratch)
    try:
        with ThreadingHTTPServer(("0.0.0.0", PORT), Handler) as server:
            print(f"Capstone demo listening on port {PORT}", flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        for session in POOL.sessions.values():
            session.stop()
        scratch.rmdir()
