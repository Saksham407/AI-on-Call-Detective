#!/usr/bin/env python3
"""Small stdlib server for the isolated test lab on port 8502."""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

try:
    from .panel_state import PanelState
except ImportError:
    from panel_state import PanelState

FILE_ROOT = Path(__file__).resolve().parents[1]
DEMO_DIR = Path(__file__).resolve().parent
MAX_BODY_BYTES = 256 * 1024
FONT_FILE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")
CSP = (
    "default-src 'self'; base-uri 'none'; object-src 'none'; "
    "script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; frame-ancestors 'none'"
)


class LabServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        *,
        workspace_root: Path,
        asset_root: Path,
        demo_dir: Path,
    ):
        super().__init__(server_address, LabHandler)
        self.workspace_root = workspace_root.resolve()
        self.asset_root = asset_root.resolve()
        self.demo_dir = demo_dir.resolve()
        self.state = PanelState(self.workspace_root)


class LabHandler(BaseHTTPRequestHandler):
    server_version = "IncidentAgentTestLab/1.0"
    protocol_version = "HTTP/1.1"

    @property
    def lab(self) -> LabServer:
        return self.server  # type: ignore[return-value]

    def log_message(self, fmt: str, *args: Any) -> None:
        if os.environ.get("PANEL_QUIET"):
            return
        super().log_message(fmt, *args)

    def _send_bytes(
        self,
        status: int,
        body: bytes,
        content_type: str,
        extra: dict[str, str] | None = None,
        cache: str = "no-store",
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        self._send_bytes(status, body, "application/json; charset=utf-8")

    def _read_json(self) -> tuple[dict[str, Any] | None, str | None]:
        raw_length = self.headers.get("Content-Length") or "0"
        try:
            length = int(raw_length)
        except ValueError:
            return None, "invalid Content-Length"
        if length < 0 or length > MAX_BODY_BYTES:
            return None, "request body is too large"
        raw = self.rfile.read(length) if length else b""
        if not raw:
            return {}, None
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None, "invalid JSON body"
        if not isinstance(payload, dict):
            return None, "request body must be a JSON object"
        return payload, None

    def _console_url(self) -> str:
        configured = os.environ.get("CONSOLE_URL")
        if configured:
            return configured
        host = (self.headers.get("Host") or "localhost").split(":")[0] or "localhost"
        return f"http://{host}:8501/"

    def _state_response(self) -> None:
        self._send_json(200, self.lab.state.state_payload(self._console_url()))

    def _handle_inject(self) -> None:
        payload, error = self._read_json()
        if error:
            self._send_json(400, {"error": error})
            return
        status, message, _unused = self.lab.state.start_inject((payload or {}).get("fault", ""))
        if status != 202:
            self._send_json(status, {"error": message})
            return
        self._send_json(202, self.lab.state.state_payload(self._console_url()))

    def _handle_reset(self) -> None:
        _payload, error = self._read_json()
        if error:
            self._send_json(400, {"error": error})
            return
        status, message = self.lab.state.start_reset()
        if status != 202:
            self._send_json(status, {"error": message})
            return
        self._send_json(202, self.lab.state.state_payload(self._console_url()))

    def _serve_static(self, path: str) -> None:
        if path in ("/", "/index.html"):
            extra = {"Content-Security-Policy": CSP, "X-Frame-Options": "DENY"}
            if self._serve_file(self.lab.demo_dir, "panel.html", "text/html; charset=utf-8", extra):
                return
            self._send_json(404, {"error": "panel.html is missing"})
            return
        if path == "/favicon.ico":
            self._send_bytes(204, b"", "image/x-icon")
            return
        if path == "/assets/tokens.css":
            if self._serve_file(self.lab.asset_root, "tokens.css", "text/css; charset=utf-8"):
                return
            self._send_json(404, {"error": "tokens.css is missing"})
            return
        if path == "/assets/panel.css":
            if self._serve_file(self.lab.demo_dir, "panel.css", "text/css; charset=utf-8"):
                return
            self._send_json(404, {"error": "panel.css is missing"})
            return
        if path == "/assets/panel.js":
            if self._serve_file(self.lab.demo_dir, "panel.js", "text/javascript; charset=utf-8"):
                return
            self._send_json(404, {"error": "panel.js is missing"})
            return
        if path.startswith("/assets/fonts/"):
            name = urllib.parse.unquote(path[len("/assets/fonts/") :])
            if not FONT_FILE_RE.match(name) or "/" in name or "\\" in name:
                self._send_json(404, {"error": "font not found"})
                return
            ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
            if self._serve_file(self.lab.asset_root / "fonts", name, ctype):
                return
            self._send_json(404, {"error": "font not found"})
            return
        self._send_json(404, {"error": "not found"})

    def _serve_file(
        self,
        base: Path,
        relative: str,
        content_type: str,
        extra: dict[str, str] | None = None,
    ) -> bool:
        base_resolved = base.resolve()
        try:
            candidate = (base_resolved / relative).resolve()
            candidate.relative_to(base_resolved)
        except (ValueError, OSError):
            return False
        if not candidate.is_file():
            return False
        try:
            body = candidate.read_bytes()
        except OSError:
            return False
        self._send_bytes(200, body, content_type, extra=extra, cache="no-cache")
        return True

    def do_GET(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        try:
            if path in ("/api/panel/state", "/api/state"):
                self._state_response()
                return
            if path.startswith("/api/"):
                self._send_json(404, {"error": "unknown API route"})
                return
            self._serve_static(path)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:  # noqa: BLE001
            self._send_json(500, {"error": f"panel server error: {exc}"})

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_POST(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        try:
            if path in ("/api/panel/inject", "/api/inject"):
                self._handle_inject()
                return
            if path in ("/api/panel/reset", "/api/reset"):
                self._handle_reset()
                return
            self._send_json(404, {"error": "unknown API route"})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:  # noqa: BLE001
            self._send_json(500, {"error": f"panel server error: {exc}"})


def create_server(
    host: str = "0.0.0.0",
    port: int = 8502,
    *,
    workspace_root: Path | None = None,
    asset_root: Path | None = None,
    demo_dir: Path | None = None,
) -> LabServer:
    workspace = Path(
        workspace_root or os.environ.get("WORKSPACE_ROOT") or FILE_ROOT
    ).resolve()
    assets = Path(asset_root or FILE_ROOT).resolve()
    return LabServer(
        (host, port),
        workspace_root=workspace,
        asset_root=assets,
        demo_dir=Path(demo_dir or DEMO_DIR).resolve(),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Incident Agent fault lab panel server")
    parser.add_argument("--host", default=os.environ.get("PANEL_HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PANEL_PORT", "8502")))
    parser.add_argument("--workspace", default=None)
    args = parser.parse_args(argv)
    server = create_server(
        args.host,
        args.port,
        workspace_root=Path(args.workspace) if args.workspace else None,
    )
    host, port = server.server_address[:2]
    print(f"Incident Agent fault lab listening on http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
