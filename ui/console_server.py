#!/usr/bin/env python3
"""Stdlib server for the Incident Agent HTML console on port 8501.

Serves plain HTML, CSS and JS from ui/console, proxies live API calls to the
existing FastAPI service, and falls back to saved jobs with a replay label.
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

try:
    from .replay_store import (
        JOB_ID_RE,
        append_replay_decision,
        approval_versions,
        build_replay_snapshot,
        combined_decisions,
        list_replay_summaries,
        load_trace,
        read_json,
        replay_decision_path,
        replay_package_view,
        replay_report,
        saved_job_dir,
    )
except ImportError:
    from replay_store import (
        JOB_ID_RE,
        append_replay_decision,
        approval_versions,
        build_replay_snapshot,
        combined_decisions,
        list_replay_summaries,
        load_trace,
        read_json,
        replay_decision_path,
        replay_package_view,
        replay_report,
        saved_job_dir,
    )

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_STATIC_DIR = Path(__file__).resolve().parent / "console"
MAX_BODY_BYTES = 2 * 1024 * 1024
FONT_FILE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")
CSP = (
    "default-src 'self'; base-uri 'none'; object-src 'none'; "
    "script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; frame-ancestors 'none'"
)


class ApiUnavailable(Exception):
    pass


class ConsoleServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        *,
        api_url: str,
        workspace_root: Path,
        static_dir: Path,
        tokens_path: Path,
        fonts_dir: Path,
    ):
        super().__init__(server_address, ConsoleHandler)
        self.api_url = api_url.rstrip("/")
        self.workspace_root = workspace_root.resolve()
        self.static_dir = static_dir.resolve()
        self.tokens_path = tokens_path.resolve()
        self.fonts_dir = fonts_dir.resolve()

    @property
    def replay_root(self) -> Path:
        configured = os.environ.get("CONSOLE_REPLAY_DIR")
        if configured:
            return Path(configured).resolve()
        return self.workspace_root / "runtime" / "agent_runs"


class ConsoleHandler(BaseHTTPRequestHandler):
    server_version = "IncidentAgentConsole/1.0"
    protocol_version = "HTTP/1.1"

    @property
    def console(self) -> ConsoleServer:
        return self.server  # type: ignore[return-value]

    def log_message(self, fmt: str, *args: Any) -> None:
        if os.environ.get("CONSOLE_QUIET"):
            return
        super().log_message(fmt, *args)

    # ---------- response helpers ----------

    def _common_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")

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
        self._common_headers()
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        self._send_bytes(status, body, "application/json; charset=utf-8")

    def _send_error_json(self, status: int, message: str, **extra: Any) -> None:
        payload = {"detail": message}
        payload.update(extra)
        self._send_json(status, payload)

    def _read_body(self) -> bytes:
        raw_length = self.headers.get("Content-Length") or "0"
        try:
            length = int(raw_length)
        except ValueError as exc:
            raise ValueError("invalid Content-Length") from exc
        if length < 0 or length > MAX_BODY_BYTES:
            raise ValueError("request body is too large")
        return self.rfile.read(length) if length else b""

    # ---------- existing API proxy ----------

    def _api_call(
        self,
        method: str,
        path: str,
        *,
        body: bytes | None = None,
        content_type: str | None = None,
        timeout: float = 15.0,
    ) -> tuple[int, str, bytes]:
        url = self.console.api_url + path
        headers = {"Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = content_type or "application/json"
        request = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return (
                    response.status,
                    response.headers.get("Content-Type") or "application/json",
                    response.read(),
                )
        except urllib.error.HTTPError as exc:
            return (
                exc.code,
                exc.headers.get("Content-Type") if exc.headers else "application/json",
                exc.read(),
            )
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ApiUnavailable(str(exc)) from exc

    def _api_json(
        self,
        method: str,
        path: str,
        *,
        payload: Any = None,
        timeout: float = 15.0,
    ) -> tuple[int, Any]:
        body = None
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        status, _ctype, raw = self._api_call(method, path, body=body, timeout=timeout)
        try:
            return status, json.loads(raw.decode("utf-8")) if raw else None
        except (ValueError, UnicodeDecodeError):
            return status, {"raw": raw.decode("utf-8", errors="replace")}

    def _proxy_bytes(
        self,
        status: int,
        content_type: str,
        raw: bytes,
        *,
        cache: str = "no-store",
    ) -> None:
        ctype = content_type or "application/json; charset=utf-8"
        if "json" in ctype and "charset" not in ctype.lower():
            ctype += "; charset=utf-8"
        self._send_bytes(status, raw, ctype, cache=cache)

    def _live_job_reason(self, job_id: str) -> tuple[bool, str]:
        try:
            status, _payload = self._api_json(
                "GET", f"/jobs/{urllib.parse.quote(job_id, safe='')}", timeout=5.0
            )
        except ApiUnavailable as exc:
            return False, f"Existing API is unreachable ({exc}); replaying saved files."
        if status == 200:
            return True, ""
        if status == 404:
            return False, "The live API did not find this job; replaying saved files."
        return False, f"The live API returned {status}; replaying saved files."

    # ---------- route handlers ----------

    def _handle_health(self) -> None:
        try:
            status, data = self._api_json("GET", "/health", timeout=3.0)
            reachable = status == 200
            payload = {
                "status": "ok" if reachable else "degraded",
                "api_reachable": reachable,
                "api_status": status,
                "api_url": self.console.api_url,
                "replay_available": True,
                "replay_jobs": len(
                    list_replay_summaries(self.console.workspace_root, self.console.replay_root)
                ),
            }
            if not reachable:
                payload["api_response"] = data
            self._send_json(200, payload)
        except ApiUnavailable as exc:
            payload = {
                "status": "replay_only",
                "api_reachable": False,
                "api_error": str(exc),
                "api_url": self.console.api_url,
                "replay_available": True,
                "replay_jobs": len(
                    list_replay_summaries(self.console.workspace_root, self.console.replay_root)
                ),
            }
            self._send_json(200, payload)

    def _handle_signals_get(self) -> None:
        try:
            status, ctype, raw = self._api_call("GET", "/signals", timeout=8.0)
        except ApiUnavailable as exc:
            self._send_error_json(503, f"Existing API is unreachable: {exc}", replay=True)
            return
        self._proxy_bytes(status, ctype, raw)

    def _handle_signals_post(self) -> None:
        try:
            body = self._read_body()
        except ValueError as exc:
            self._send_error_json(400, str(exc))
            return
        content_type = self.headers.get("Content-Type") or "application/json"
        try:
            status, ctype, raw = self._api_call(
                "POST", "/signals", body=body, content_type=content_type, timeout=30.0
            )
        except ApiUnavailable as exc:
            self._send_error_json(503, f"Existing API is unreachable: {exc}", replay=True)
            return
        self._proxy_bytes(status, ctype, raw)

    def _handle_lineage(self) -> None:
        try:
            status, ctype, raw = self._api_call("GET", "/lineage", timeout=8.0)
        except ApiUnavailable as exc:
            self._send_error_json(503, f"Existing API is unreachable: {exc}", replay=True)
            return
        self._proxy_bytes(status, ctype, raw)

    def _handle_jobs_list(self) -> None:
        live_jobs: list[dict[str, Any]] = []
        api_error: str | None = None
        api_reachable = False
        try:
            status, data = self._api_json("GET", "/jobs", timeout=5.0)
            if status == 200 and isinstance(data, dict):
                api_reachable = True
                for item in data.get("jobs") or []:
                    if isinstance(item, dict):
                        job = dict(item)
                        job["replay"] = False
                        job["source"] = "live"
                        live_jobs.append(job)
            else:
                api_error = f"Existing API returned {status}"
        except ApiUnavailable as exc:
            api_error = str(exc)
        live_ids = {str(item.get("job_id")) for item in live_jobs}
        replay_jobs = [
            item
            for item in list_replay_summaries(self.console.workspace_root, self.console.replay_root)
            if str(item.get("job_id")) not in live_ids
        ]
        self._send_json(
            200,
            {
                "jobs": live_jobs + replay_jobs,
                "api_reachable": api_reachable,
                "api_error": api_error,
            },
        )

    def _handle_job_detail(self, job_id: str) -> None:
        if not JOB_ID_RE.match(job_id):
            self._send_error_json(400, "invalid job id")
            return
        quoted = urllib.parse.quote(job_id, safe="")
        replay_reason = ""
        try:
            status, data = self._api_json("GET", f"/jobs/{quoted}", timeout=8.0)
            if status == 200 and isinstance(data, dict):
                snapshot = dict(data)
                snapshot.setdefault("replay", False)
                snapshot.setdefault("source", "live")
                self._send_json(200, snapshot)
                return
            if status == 404:
                replay_reason = "The live API did not find this job; replaying saved files."
            else:
                self._send_error_json(status, f"Existing API returned {status}", payload=data)
                return
        except ApiUnavailable as exc:
            replay_reason = f"Existing API is unreachable ({exc}); replaying saved files."
        snapshot = build_replay_snapshot(
            self.console.workspace_root, self.console.replay_root, job_id, replay_reason
        )
        if snapshot is None:
            self._send_error_json(404, "job not found in live API or saved jobs", replay=True)
            return
        self._send_json(200, snapshot)

    def _send_sse_headers(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self._common_headers()
        self.end_headers()
        self.close_connection = True

    def _write_sse(self, event: str, data: Any) -> None:
        payload = json.dumps(data, ensure_ascii=False, default=str, separators=(",", ":"))
        chunk = f"event: {event}\ndata: {payload}\n\n".encode("utf-8")
        self.wfile.write(chunk)
        self.wfile.flush()

    def _handle_events(self, job_id: str) -> None:
        if not JOB_ID_RE.match(job_id):
            self._send_error_json(400, "invalid job id")
            return
        is_live, reason = self._live_job_reason(job_id)
        if is_live:
            quoted = urllib.parse.quote(job_id, safe="")
            url = self.console.api_url + f"/jobs/{quoted}/events"
            request = urllib.request.Request(url, headers={"Accept": "text/event-stream"})
            try:
                response = urllib.request.urlopen(request, timeout=15.0)
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    is_live = False
                    reason = "The live API did not find this event stream; replaying saved files."
                else:
                    self._send_error_json(exc.code, f"Existing API returned {exc.code}")
                    return
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                is_live = False
                reason = f"Existing API is unreachable ({exc}); replaying saved files."
            else:
                try:
                    self._send_sse_headers()
                    while True:
                        line = response.readline()
                        if not line:
                            break
                        self.wfile.write(line)
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    response.close()
                return
        snapshot = build_replay_snapshot(
            self.console.workspace_root, self.console.replay_root, job_id, reason
        )
        if snapshot is None:
            self._send_error_json(404, "job not found for event stream", replay=True)
            return
        try:
            self._send_sse_headers()
            for event in snapshot.get("trace_events") or []:
                self._write_sse("trace", event)
            self._write_sse(
                "status",
                {
                    "job_id": job_id,
                    "status": snapshot.get("status"),
                    "state": snapshot.get("state"),
                    "replay": True,
                },
            )
            self._write_sse("done", {"job_id": job_id, "replay": True})
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def _handle_trace(self, job_id: str) -> None:
        if not JOB_ID_RE.match(job_id):
            self._send_error_json(400, "invalid job id")
            return
        is_live, reason = self._live_job_reason(job_id)
        if is_live:
            quoted = urllib.parse.quote(job_id, safe="")
            try:
                status, ctype, raw = self._api_call("GET", f"/jobs/{quoted}/trace", timeout=8.0)
            except ApiUnavailable as exc:
                is_live = False
                reason = str(exc)
            else:
                self._proxy_bytes(status, ctype, raw)
                return
        snapshot = build_replay_snapshot(
            self.console.workspace_root, self.console.replay_root, job_id, reason
        )
        if snapshot is None:
            self._send_error_json(404, "saved trace not found", replay=True)
            return
        self._send_json(
            200,
            {
                "job_id": job_id,
                "trace_id": snapshot.get("trace_id"),
                "trace_events": snapshot.get("trace_events") or [],
                "replay": True,
            },
        )

    def _handle_diagnosis(self, job_id: str) -> None:
        if not JOB_ID_RE.match(job_id):
            self._send_error_json(400, "invalid job id")
            return
        is_live, _reason = self._live_job_reason(job_id)
        if is_live:
            quoted = urllib.parse.quote(job_id, safe="")
            try:
                status, ctype, raw = self._api_call("GET", f"/jobs/{quoted}/diagnosis", timeout=8.0)
            except ApiUnavailable as exc:
                self._send_error_json(503, f"Existing API is unreachable: {exc}", replay=True)
                return
            self._proxy_bytes(status, ctype, raw)
            return
        job_dir = saved_job_dir(self.console.replay_root, job_id)
        if job_dir is None:
            self._send_error_json(404, "saved job not found", replay=True)
            return
        diagnosis = read_json(job_dir / "diagnosis.json")
        if diagnosis is None:
            self._send_error_json(404, "saved diagnosis not found", replay=True)
            return
        self._send_json(200, diagnosis)

    def _handle_approval_package(self, job_id: str, query: dict[str, list[str]]) -> None:
        if not JOB_ID_RE.match(job_id):
            self._send_error_json(400, "invalid job id")
            return
        is_live, _reason = self._live_job_reason(job_id)
        version = _query_version(query)
        if is_live:
            quoted = urllib.parse.quote(job_id, safe="")
            suffix = f"?version={version}" if version is not None else ""
            try:
                status, ctype, raw = self._api_call(
                    "GET", f"/jobs/{quoted}/approval-package{suffix}", timeout=8.0
                )
            except ApiUnavailable as exc:
                self._send_error_json(503, f"Existing API is unreachable: {exc}", replay=True)
                return
            self._proxy_bytes(status, ctype, raw)
            return
        view = replay_package_view(
            self.console.workspace_root, self.console.replay_root, job_id, version
        )
        if view is None:
            self._send_error_json(
                404, "approval package not found for this saved job", replay=True
            )
            return
        self._send_json(200, view)

    def _handle_decisions_get(self, job_id: str) -> None:
        if not JOB_ID_RE.match(job_id):
            self._send_error_json(400, "invalid job id")
            return
        is_live, _reason = self._live_job_reason(job_id)
        if is_live:
            quoted = urllib.parse.quote(job_id, safe="")
            try:
                status, ctype, raw = self._api_call(
                    "GET", f"/jobs/{quoted}/approval-package/decisions", timeout=8.0
                )
            except ApiUnavailable as exc:
                self._send_error_json(503, f"Existing API is unreachable: {exc}", replay=True)
                return
            self._proxy_bytes(status, ctype, raw)
            return
        job_dir = saved_job_dir(self.console.replay_root, job_id)
        if job_dir is None:
            self._send_error_json(404, "saved job not found", replay=True)
            return
        package = replay_package_view(
            self.console.workspace_root, self.console.replay_root, job_id
        )
        package_id = package.get("package_id") if package else f"pkg-{job_id}"
        self._send_json(
            200,
            {
                "job_id": job_id,
                "package_id": package_id,
                "decisions": combined_decisions(
                    self.console.workspace_root, job_id, job_dir
                ),
                "replay": True,
            },
        )

    def _handle_decisions_post(self, job_id: str) -> None:
        if not JOB_ID_RE.match(job_id):
            self._send_error_json(400, "invalid job id")
            return
        try:
            body = self._read_body()
        except ValueError as exc:
            self._send_error_json(400, str(exc))
            return
        content_type = self.headers.get("Content-Type") or "application/json"
        quoted = urllib.parse.quote(job_id, safe="")
        try:
            status, ctype, raw = self._api_call(
                "POST",
                f"/jobs/{quoted}/approval-package/decisions",
                body=body,
                content_type=content_type,
                timeout=120.0,
            )
            if status != 404:
                self._proxy_bytes(status, ctype, raw)
                return
        except ApiUnavailable:
            pass
        try:
            payload = json.loads(body.decode("utf-8")) if body else {}
        except (ValueError, UnicodeDecodeError) as exc:
            self._send_error_json(400, f"invalid JSON body: {exc}", replay=True)
            return
        status, response = append_replay_decision(
            self.console.workspace_root, self.console.replay_root, job_id, payload
        )
        self._send_json(status, response)

    def _handle_report(self, job_id: str, query: dict[str, list[str]]) -> None:
        if not JOB_ID_RE.match(job_id):
            self._send_error_json(400, "invalid job id")
            return
        is_live, _reason = self._live_job_reason(job_id)
        version = _query_version(query)
        if is_live:
            quoted = urllib.parse.quote(job_id, safe="")
            suffix = f"?version={version}" if version is not None else ""
            try:
                status, ctype, raw = self._api_call(
                    "GET", f"/jobs/{quoted}/approval-package/report{suffix}", timeout=8.0
                )
            except ApiUnavailable as exc:
                self._send_error_json(503, f"Existing API is unreachable: {exc}", replay=True)
                return
            self._proxy_bytes(status, ctype, raw)
            return
        status, report = replay_report(self.console.replay_root, job_id, version)
        if status != 200:
            self._send_error_json(404, "saved approval report not found", replay=True)
            return
        self._send_bytes(status, report.encode("utf-8"), "text/markdown; charset=utf-8")

    # ---------- static files ----------

    def _serve_file(
        self,
        base: Path,
        relative: str,
        *,
        content_type: str | None = None,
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
        ctype = content_type or mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or "javascript" in ctype or "json" in ctype:
            if "charset" not in ctype.lower():
                ctype += "; charset=utf-8"
        try:
            body = candidate.read_bytes()
        except OSError:
            return False
        self._send_bytes(200, body, ctype, extra=extra, cache="no-cache")
        return True

    def _handle_static(self, path: str) -> None:
        if path in ("/", "/index.html"):
            extra = {"Content-Security-Policy": CSP, "X-Frame-Options": "DENY"}
            if self._serve_file(
                self.console.static_dir,
                "index.html",
                content_type="text/html; charset=utf-8",
                extra=extra,
            ):
                return
            self._send_error_json(404, "console index.html is missing")
            return
        if path == "/favicon.ico":
            self._send_bytes(204, b"", "image/x-icon")
            return
        if path == "/assets/tokens.css":
            if self._serve_file(
                self.console.tokens_path.parent,
                self.console.tokens_path.name,
                content_type="text/css; charset=utf-8",
            ):
                return
            self._send_error_json(404, "tokens.css is missing")
            return
        if path == "/assets/console.css":
            if self._serve_file(
                self.console.static_dir, "console.css", content_type="text/css; charset=utf-8"
            ):
                return
            self._send_error_json(404, "console.css is missing")
            return
        if path == "/assets/console.js":
            if self._serve_file(
                self.console.static_dir,
                "console.js",
                content_type="text/javascript; charset=utf-8",
            ):
                return
            self._send_error_json(404, "console.js is missing")
            return
        if path == "/assets/map.js":
            if self._serve_file(
                self.console.static_dir,
                "map.js",
                content_type="text/javascript; charset=utf-8",
            ):
                return
            self._send_error_json(404, "map.js is missing")
            return
        if path.startswith("/assets/fonts/"):
            name = urllib.parse.unquote(path[len("/assets/fonts/") :])
            if not FONT_FILE_RE.match(name) or "/" in name or "\\" in name:
                self._send_error_json(404, "font not found")
                return
            ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
            if self._serve_file(self.console.fonts_dir, name, content_type=ctype):
                return
            self._send_error_json(404, "font not found")
            return
        self._send_error_json(404, "not found")

    # ---------- dispatch ----------

    def do_GET(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)
        try:
            if path == "/api/health":
                self._handle_health()
                return
            if path == "/api/signals":
                self._handle_signals_get()
                return
            if path == "/api/lineage":
                self._handle_lineage()
                return
            if path == "/api/jobs":
                self._handle_jobs_list()
                return
            job_match = re.match(r"^/api/jobs/([^/]+)$", path)
            if job_match:
                self._handle_job_detail(urllib.parse.unquote(job_match.group(1)))
                return
            events_match = re.match(r"^/api/jobs/([^/]+)/events$", path)
            if events_match:
                self._handle_events(urllib.parse.unquote(events_match.group(1)))
                return
            trace_match = re.match(r"^/api/jobs/([^/]+)/trace$", path)
            if trace_match:
                self._handle_trace(urllib.parse.unquote(trace_match.group(1)))
                return
            diag_match = re.match(r"^/api/jobs/([^/]+)/diagnosis$", path)
            if diag_match:
                self._handle_diagnosis(urllib.parse.unquote(diag_match.group(1)))
                return
            decision_match = re.match(
                r"^/api/jobs/([^/]+)/approval-package/decisions$", path
            )
            if decision_match:
                self._handle_decisions_get(urllib.parse.unquote(decision_match.group(1)))
                return
            report_match = re.match(r"^/api/jobs/([^/]+)/approval-package/report$", path)
            if report_match:
                self._handle_report(urllib.parse.unquote(report_match.group(1)), query)
                return
            package_match = re.match(r"^/api/jobs/([^/]+)/approval-package$", path)
            if package_match:
                self._handle_approval_package(
                    urllib.parse.unquote(package_match.group(1)), query
                )
                return
            if path.startswith("/api/"):
                self._send_error_json(404, "unknown API route")
                return
            self._handle_static(path)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:  # noqa: BLE001
            self._send_error_json(500, f"console server error: {exc}")

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_POST(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        try:
            if path == "/api/signals":
                self._handle_signals_post()
                return
            decision_match = re.match(
                r"^/api/jobs/([^/]+)/approval-package/decisions$", path
            )
            if decision_match:
                self._handle_decisions_post(urllib.parse.unquote(decision_match.group(1)))
                return
            if path == "/api/preview-incident":
                self._proxy_raw_post("/preview-incident")
                return
            self._send_error_json(404, "unknown API route")
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:  # noqa: BLE001
            self._send_error_json(500, f"console server error: {exc}")

    def _proxy_raw_post(self, api_path: str) -> None:
        try:
            body = self._read_body()
        except ValueError as exc:
            self._send_error_json(400, str(exc))
            return
        content_type = self.headers.get("Content-Type") or "application/json"
        try:
            status, ctype, raw = self._api_call(
                "POST", api_path, body=body, content_type=content_type, timeout=30.0
            )
        except ApiUnavailable as exc:
            self._send_error_json(503, f"Existing API is unreachable: {exc}", replay=True)
            return
        self._proxy_bytes(status, ctype, raw)


def _query_version(query: dict[str, list[str]]) -> int | None:
    values = query.get("version") or []
    if not values:
        return None
    try:
        return int(values[0])
    except (TypeError, ValueError):
        return None


def create_server(
    host: str = "0.0.0.0",
    port: int = 8501,
    *,
    api_url: str | None = None,
    workspace_root: Path | None = None,
    static_dir: Path | None = None,
) -> ConsoleServer:
    resolved_workspace = Path(
        workspace_root or os.environ.get("WORKSPACE_ROOT") or REPO_ROOT
    ).resolve()
    resolved_static = (static_dir or DEFAULT_STATIC_DIR).resolve()
    return ConsoleServer(
        (host, port),
        api_url=api_url or os.environ.get("AGENT_API_URL") or "http://localhost:8080",
        workspace_root=resolved_workspace,
        static_dir=resolved_static,
        tokens_path=resolved_workspace / "tokens.css",
        fonts_dir=resolved_workspace / "fonts",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Incident Agent HTML console server")
    parser.add_argument("--host", default=os.environ.get("CONSOLE_HOST", "0.0.0.0"))
    parser.add_argument(
        "--port", type=int, default=int(os.environ.get("CONSOLE_PORT", "8501"))
    )
    parser.add_argument("--api-url", default=None)
    parser.add_argument("--workspace", default=None)
    args = parser.parse_args(argv)
    server = create_server(
        args.host,
        args.port,
        api_url=args.api_url,
        workspace_root=Path(args.workspace) if args.workspace else None,
    )
    host, port = server.server_address[:2]
    print(f"Incident Agent console listening on http://{host}:{port} (API {server.api_url})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
