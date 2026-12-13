"""Smart Automation Router (Section XII).

Selects the optimal execution engine (`official_api`, `playwright`, `selenium`, `extension`) based on:
- User's requested mode (`auto`, `official_api`, `selenium`, `playwright`, `extension`)
- Provider's `supported_engines` & `default_engine`
- Runtime availability (`is_playwright_available()`, configured Official API key, active Extension session)
- Historical per-provider/per-engine reliability & latency stored in SQLite `automation_engine_stats`

Safety Invariant:
- NEVER allows mid-flight engine switching or duplicate re-submission once a job has entered
  `SUBMITTING`, `SUBMITTED`, `GENERATING`, `SUBMISSION_UNKNOWN`, `OUTPUT_READY`, or `DOWNLOADING`.
"""
from __future__ import annotations

import time
from typing import Any

from .official_api_engine import OfficialAPIEngine
from .playwright_engine import is_playwright_available
from .providers import ProviderRegistry
from .state_machine import POST_SUBMIT_ACTIVE_STATES

ROUTING_MODES = ("auto", "official_api", "playwright", "selenium", "extension")


class MidFlightEngineSwitchError(RuntimeError):
    """Raised when attempting to switch engines on a job that has already submitted generation."""


class SmartAutomationRouter:
    """Routes generation tasks to the safest verified engine and tracks engine performance telemetry."""

    def __init__(
        self,
        store,
        providers: ProviderRegistry,
        api_engine: OfficialAPIEngine,
        *,
        extension_connected_fn=None,
        extension_registered_fn=None,
    ):
        self.store = store
        self.providers = providers
        self.api_engine = api_engine
        self._extension_connected_fn = extension_connected_fn or (lambda: False)
        self._extension_registered_fn = extension_registered_fn or (lambda: False)

    def available_engines(self) -> dict[str, dict[str, Any]]:
        api_hc = self.api_engine.health_check()
        pw_ok = is_playwright_available()
        ext_ok = bool(self._extension_connected_fn())
        ext_reg = bool(self._extension_registered_fn())
        if ext_ok:
            ext_reason = ""
        elif ext_reg:
            ext_reason = "Đã cài Host — Mở tab Muse/Flow hoặc bấm icon Extension trên Chrome"
        else:
            ext_reason = "Bấm nút 'Cài Extension' để cài & kết nối"
        return {
            "official_api": {
                "available": bool(api_hc.get("configured")),
                "reason": "" if api_hc.get("configured") else "Chưa cấu hình Google API Key",
            },
            "playwright": {
                "available": pw_ok,
                "reason": "" if pw_ok else "Chưa cài đặt gói playwright",
            },
            "selenium": {
                "available": True,
                "reason": "",
            },
            "extension": {
                "available": ext_ok,
                "registered": ext_reg,
                "reason": ext_reason,
            },
        }

    def select_engine(
        self,
        provider_id: str,
        requested_mode: str = "auto",
        *,
        current_job_state: str = "",
        locked_engine: str = "",
    ) -> dict[str, Any]:
        """Choose an engine for `provider_id` while enforcing post-submission engine lock."""
        if current_job_state in POST_SUBMIT_ACTIVE_STATES and locked_engine:
            if requested_mode not in ("auto", "", locked_engine):
                raise MidFlightEngineSwitchError(
                    f"Job đang ở trạng thái '{current_job_state}' trên engine '{locked_engine}'. "
                    "Không chuyển sang engine khác giữa chừng để tránh gửi trùng prompt và trừ 2 lần tín dụng."
                )
            return {"ok": True, "engine": locked_engine, "reason": "locked_post_submit"}

        mode = str(requested_mode or "auto").strip().lower()
        if mode not in ROUTING_MODES:
            return {"ok": False, "error": f"Chế độ engine '{requested_mode}' không hợp lệ."}

        provider = self.providers.get(provider_id)
        avail = self.available_engines()

        if mode != "auto":
            if mode not in provider.supported_engines:
                return {
                    "ok": False,
                    "error": f"Provider '{provider.provider_id}' không hỗ trợ engine '{mode}' (hỗ trợ: {list(provider.supported_engines)}).",
                }
            if not avail.get(mode, {}).get("available"):
                return {
                    "ok": False,
                    "error": f"Engine '{mode}' hiện chưa sẵn sàng: {avail.get(mode, {}).get('reason')}",
                }
            return {"ok": True, "engine": mode, "reason": "explicit_user_choice"}

        # Auto routing priority:
        # 1. If provider is `google_veo_api` and API key is configured -> `official_api`
        # 2. Among browser engines supported by provider & currently available, score by historical reliability,
        #    with provider.default_engine as tie-breaker (Playwright preferred on Google Flow when installed;
        #    Selenium preserved as battle-tested default on Muse unless Playwright has higher reliability).
        candidates = [
            eng for eng in provider.supported_engines
            if avail.get(eng, {}).get("available")
        ]
        if not candidates:
            return {
                "ok": False,
                "error": f"Không có engine khả dụng cho provider '{provider.provider_id}'.",
            }

        stats = self.engine_stats(provider.provider_id)
        scored: list[tuple[float, str]] = []
        for eng in candidates:
            st = stats.get(eng)
            if st and (st["success_count"] + st["failure_count"]) >= 3:
                total = st["success_count"] + st["failure_count"]
                rate = st["success_count"] / total
            else:
                # Prior baseline before telemetry accumulates
                if eng == "official_api":
                    rate = 0.99
                elif eng == provider.default_engine:
                    rate = 0.95
                elif eng == "playwright":
                    rate = 0.93
                elif eng == "selenium":
                    rate = 0.92
                else:
                    rate = 0.85
            scored.append((rate, eng))

        scored.sort(key=lambda item: item[0], reverse=True)
        chosen = scored[0][1]
        return {
            "ok": True,
            "engine": chosen,
            "reason": "auto_smart_route",
            "candidates": [eng for _, eng in scored],
        }

    def record_outcome(self, provider_id: str, engine: str, *, ok: bool, duration_ms: float = 0.0, error: str = "") -> None:
        prov = self.providers.get(provider_id).provider_id
        now = time.time()
        with self.store.connect() as db:
            row = db.execute(
                "SELECT * FROM automation_engine_stats WHERE provider=? AND engine=?",
                (prov, engine),
            ).fetchone()
            if not row:
                succ = 1 if ok else 0
                fail = 0 if ok else 1
                avg_ms = float(duration_ms or 0.0)
                db.execute(
                    """INSERT INTO automation_engine_stats
                       (provider, engine, success_count, failure_count, avg_duration_ms, last_error, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (prov, engine, succ, fail, avg_ms, "" if ok else error[:240], now),
                )
            else:
                succ = int(row["success_count"]) + (1 if ok else 0)
                fail = int(row["failure_count"]) + (0 if ok else 1)
                total = max(1, succ + fail)
                prev_avg = float(row["avg_duration_ms"] or 0.0)
                avg_ms = round(((prev_avg * (total - 1)) + float(duration_ms or 0.0)) / total, 2)
                db.execute(
                    """UPDATE automation_engine_stats
                       SET success_count=?, failure_count=?, avg_duration_ms=?, last_error=?, updated_at=?
                       WHERE provider=? AND engine=?""",
                    (succ, fail, avg_ms, "" if ok else error[:240], now, prov, engine),
                )

    def engine_stats(self, provider_id: str = "") -> dict[str, dict[str, Any]]:
        with self.store.connect() as db:
            if provider_id:
                rows = db.execute(
                    "SELECT * FROM automation_engine_stats WHERE provider=?",
                    (provider_id,),
                ).fetchall()
                return {r["engine"]: dict(r) for r in rows}
            rows = db.execute("SELECT * FROM automation_engine_stats").fetchall()
            out: dict[str, dict[str, Any]] = {}
            for r in rows:
                out[f"{r['provider']}::{r['engine']}"] = dict(r)
            return out
