"""Chrome DevTools Protocol (CDP), WebDriver BiDi & Browser Diagnostics Service (Sections VII & XXVI).

Strict security rules:
- Loopback-only CDP endpoints (`127.0.0.1`, `localhost`, `::1`); rejects any non-loopback address.
- NEVER extracts cookies, session tokens, auth headers, OTPs, or passwords.
- Redacts emails, bearer/API keys, 6-digit OTPs, and query tokens from every diagnostic event & report.
"""
from __future__ import annotations

import json
import re
import threading
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)(bearer\s+|api[_-]?key\s*[:=]\s*|token\s*[:=]\s*|x-goog-api-key\s*[:=]\s*|sk-[A-Za-z0-9_-]{12,}|AIza[0-9A-Za-z_-]{20,})[^\s\"'&]*"), "[REDACTED_SECRET]"),
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "[REDACTED_EMAIL]"),
    (re.compile(r"(?i)([?&](?:key|token|access_token|auth|sig|signature|cookie|session)=)[^&\s\"']+"), r"\1[REDACTED]"),
    (re.compile(r"://([^:/\s]+):([^@/\s]+)@"), "://[REDACTED_USER]:[REDACTED_PASS]@"),
    (re.compile(r"\b\d{6}\b"), "[REDACTED_CODE]"),
)


def redact_diagnostic_text(value: Any) -> str:
    text = str(value if value is not None else "")
    for pat, repl in _SECRET_PATTERNS:
        text = pat.sub(repl, text)
    return text


def redact_structure(obj: Any) -> Any:
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            low = str(k).lower()
            if any(secret in low for secret in ("password", "secret", "cookie", "authorization", "api_key", "apikey", "token", "otp")):
                out[k] = "[REDACTED]"
            else:
                out[k] = redact_structure(v)
        return out
    if isinstance(obj, (list, tuple)):
        return [redact_structure(x) for x in obj]
    if isinstance(obj, str):
        return redact_diagnostic_text(obj)
    return obj


def validate_loopback_cdp_endpoint(endpoint: str) -> str:
    """Ensure CDP debugging endpoint is strictly bound to loopback (`127.0.0.1`, `localhost`, `::1`)."""
    raw = str(endpoint or "").strip()
    if not raw:
        return ""
    parsed = urlsplit(raw if "://" in raw else f"http://{raw}")
    host = (parsed.hostname or "").lower()
    if host not in LOOPBACK_HOSTS or parsed.username or parsed.password:
        raise ValueError(
            f"CDP endpoint '{redact_diagnostic_text(raw)}' bị từ chối: chỉ cho phép kết nối nội bộ loopback (127.0.0.1 / ::1)."
        )
    if not parsed.port or not (1024 <= int(parsed.port) <= 65535):
        raise ValueError("Cổng CDP loopback không hợp lệ.")
    scheme = parsed.scheme if parsed.scheme in ("http", "ws") else "http"
    host_fmt = f"[{host}]" if ":" in host else host
    return f"{scheme}://{host_fmt}:{parsed.port}{parsed.path or ''}"


class CDPSessionService:
    """Safe wrapper for permitted CDP operations on Selenium or Playwright Chromium sessions."""

    ALLOWED_CDP_DOMAINS = frozenset({"Page", "Browser", "Network", "Runtime", "Performance", "Accessibility", "DOM"})
    FORBIDDEN_CDP_COMMANDS = frozenset({
        "Network.getCookies",
        "Network.getAllCookies",
        "Storage.getCookies",
        "Network.setCookie",
        "Network.setCookies",
    })

    @classmethod
    def validate_command(cls, cmd: str) -> None:
        if cmd in cls.FORBIDDEN_CDP_COMMANDS:
            raise PermissionError(f"CDP command '{cmd}' is blocked by HanaMedia security policy (cookie/token isolation).")
        domain = cmd.split(".", 1)[0]
        if domain not in cls.ALLOWED_CDP_DOMAINS:
            raise PermissionError(f"CDP domain '{domain}' is outside the allowed diagnostics/download scope.")

    @classmethod
    def set_download_behavior(cls, selenium_driver, download_dir: str | Path) -> bool:
        target = str(Path(download_dir).resolve())
        Path(target).mkdir(parents=True, exist_ok=True)
        cls.validate_command("Page.setDownloadBehavior")
        try:
            selenium_driver.execute_cdp_cmd(
                "Page.setDownloadBehavior",
                {"behavior": "allowAndName" if False else "allow", "downloadPath": target},
            )
            return True
        except Exception:  # noqa: BLE001
            return False

    @classmethod
    def collect_performance_metrics(cls, selenium_driver) -> dict[str, Any]:
        cls.validate_command("Performance.getMetrics")
        try:
            selenium_driver.execute_cdp_cmd("Performance.enable", {})
            raw = selenium_driver.execute_cdp_cmd("Performance.getMetrics", {}) or {}
            metrics = {m["name"]: m["value"] for m in (raw.get("metrics") or []) if "name" in m}
            return metrics
        except Exception:  # noqa: BLE001
            return {}


class BrowserDiagnosticsService:
    """Collects live browser network/console/crash/step diagnostics and exports redacted reports."""

    def __init__(self, store, data_dir: str | Path, *, max_ring_events: int = 300):
        self.store = store
        self.data_dir = Path(data_dir).expanduser().resolve()
        self.screenshots_dir = self.data_dir / "logs" / "automation_screenshots"
        self._lock = threading.RLock()
        self._ring: deque[dict[str, Any]] = deque(maxlen=max_ring_events)
        self._live_state: dict[str, Any] = {
            "browser_connected": False,
            "active_engine": "auto",
            "current_step": "idle",
            "network_status": "ok",
            "last_http_status": 0,
            "console_errors": 0,
            "js_exceptions": 0,
            "crash_count": 0,
            "last_error": "",
            "recovery_status": "healthy",
            "download_status": "idle",
        }

    def update_live(self, **fields: Any) -> None:
        with self._lock:
            for k, v in fields.items():
                if k in self._live_state:
                    self._live_state[k] = redact_structure(v)

    def record_event(
        self,
        category: str,
        step: str,
        payload: dict[str, Any] | None = None,
        *,
        severity: str = "info",
        job_id: str = "",
        provider: str = "",
        engine: str = "",
        screenshot_bytes: bytes | None = None,
        persist_db: bool = True,
    ) -> dict[str, Any]:
        now = time.time()
        diag_id = "dg_" + uuid.uuid4().hex[:14]
        safe_payload = redact_structure(payload or {})
        safe_step = redact_diagnostic_text(step)[:160]
        shot_path = ""
        if screenshot_bytes:
            try:
                self.screenshots_dir.mkdir(parents=True, exist_ok=True)
                shot_file = self.screenshots_dir / f"{diag_id}.png"
                shot_file.write_bytes(screenshot_bytes)
                shot_path = str(shot_file)
            except OSError:
                shot_path = ""

        event = {
            "diag_id": diag_id,
            "job_id": job_id,
            "provider": provider,
            "engine": engine,
            "category": category,
            "severity": severity,
            "step": safe_step,
            "payload": safe_payload,
            "screenshot_path": shot_path,
            "created_at": now,
        }
        with self._lock:
            self._ring.append(event)
            if category == "console_error":
                self._live_state["console_errors"] = int(self._live_state["console_errors"]) + 1
            elif category == "js_exception":
                self._live_state["js_exceptions"] = int(self._live_state["js_exceptions"]) + 1
            elif category == "browser_crash":
                self._live_state["crash_count"] = int(self._live_state["crash_count"]) + 1
                self._live_state["browser_connected"] = False
            elif category == "network":
                st = int((safe_payload or {}).get("status") or 0)
                if st:
                    self._live_state["last_http_status"] = st
                if st >= 500 or (safe_payload or {}).get("failed"):
                    self._live_state["network_status"] = f"degraded ({st or 'failed'})"
            if severity in ("error", "critical"):
                self._live_state["last_error"] = redact_diagnostic_text(
                    (safe_payload or {}).get("error") or safe_step
                )[:300]

        if persist_db and (severity in ("warn", "error", "critical") or category in ("step", "recovery", "download", "browser_crash")):
            try:
                with self.store.connect() as db:
                    db.execute(
                        """INSERT INTO automation_diagnostics
                           (diag_id, job_id, provider, engine, category, severity, step, payload_json, screenshot_path, created_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            diag_id,
                            job_id,
                            provider,
                            engine,
                            category,
                            severity,
                            safe_step,
                            json.dumps(safe_payload, ensure_ascii=False),
                            shot_path,
                            now,
                        ),
                    )
            except Exception:  # noqa: BLE001
                pass
        return event

    def attach_playwright_page(self, page, *, provider: str = "", job_id: str = "") -> None:
        """Hook live Playwright Network, Console, PageError, Crash, and Download events."""
        self.update_live(browser_connected=True, active_engine="playwright")
        page.on(
            "console",
            lambda msg: self.record_event(
                "console_error" if msg.type == "error" else "console",
                f"console.{msg.type}",
                {"text": msg.text[:400]},
                severity="warn" if msg.type == "error" else "info",
                job_id=job_id,
                provider=provider,
                engine="playwright",
                persist_db=(msg.type == "error"),
            ),
        )
        page.on(
            "pageerror",
            lambda err: self.record_event(
                "js_exception",
                "uncaught_page_error",
                {"error": str(err)[:400]},
                severity="warn",
                job_id=job_id,
                provider=provider,
                engine="playwright",
                persist_db=True,
            ),
        )
        page.on(
            "response",
            lambda resp: self.record_event(
                "network",
                "http_response",
                {"url": resp.url.split("?", 1)[0][:200], "status": resp.status},
                severity="warn" if resp.status >= 400 else "info",
                job_id=job_id,
                provider=provider,
                engine="playwright",
                persist_db=(resp.status >= 400),
            ),
        )
        page.on(
            "requestfailed",
            lambda req: self.record_event(
                "network",
                "request_failed",
                {"url": req.url.split("?", 1)[0][:200], "failed": True, "error": str(req.failure or "")},
                severity="warn",
                job_id=job_id,
                provider=provider,
                engine="playwright",
                persist_db=True,
            ),
        )
        page.on(
            "crash",
            lambda: self.record_event(
                "browser_crash",
                "page_crashed",
                {"error": "Playwright page crashed"},
                severity="critical",
                job_id=job_id,
                provider=provider,
                engine="playwright",
                persist_db=True,
            ),
        )

    def summary(self, limit: int = 40) -> dict[str, Any]:
        with self._lock:
            live = dict(self._live_state)
            recent = list(self._ring)[-max(1, int(limit)):]
        return {"live": live, "recent_events": recent}

    def export_redacted_report(self, output_path: str | Path | None = None) -> dict[str, Any]:
        """Build (and optionally write) a fully redacted diagnostic JSON bundle."""
        snap = self.summary(limit=150)
        with self.store.connect() as db:
            sel_rows = [
                dict(r)
                for r in db.execute(
                    "SELECT provider, element_key, selector_version, confidence, success_count, failure_count, last_verified_at "
                    "FROM automation_selectors ORDER BY provider, element_key"
                ).fetchall()
            ]
            eng_rows = [
                dict(r)
                for r in db.execute("SELECT * FROM automation_engine_stats ORDER BY provider, engine").fetchall()
            ]
        report = redact_structure({
            "schema": "hanamedia.automation.diagnostics.v2",
            "exported_at": time.time(),
            "live": snap["live"],
            "engine_stats": eng_rows,
            "selector_health": sel_rows,
            "recent_events": snap["recent_events"],
        })
        saved_to = ""
        if output_path:
            out_file = Path(output_path).expanduser().resolve()
            out_file.parent.mkdir(parents=True, exist_ok=True)
            out_file.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            saved_to = str(out_file)
        return {"report": report, "saved_to": saved_to}
