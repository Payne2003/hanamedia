"""Browser Session Manager & Profile Ownership Lock (Sections VI, XX, XXIV, XXVI).

Strictly guarantees:
1. Selenium and Playwright NEVER open the same Chrome `--user-data-dir` concurrently.
2. Each engine + provider + account gets an isolated, deterministic profile path
   (preserving existing Selenium profile paths like `data/profiles/<account>` and
   `data/profiles/google-flow/Default`, while allocating `data/profiles/pw-<provider>-<account>`
   for Playwright persistent contexts).
3. Serializes browser operations per session via a re-entrant session lock so multiple
   threads never race on a single WebDriver / Playwright page.
4. Tracks session health and lifecycle in SQLite `automation_browser_sessions`.
"""
from __future__ import annotations

import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from .interfaces import BrowserAutomationEngine, BrowserLaunchConfig


class ProfileConflictError(RuntimeError):
    """Raised when an engine attempts to claim a Chrome profile currently owned by another engine/session."""


class BrowserSessionManager:
    """Manages browser profile isolation, exclusive ownership locks, and active sessions."""

    def __init__(self, store, data_dir: str | Path):
        self.store = store
        self.data_dir = Path(data_dir).expanduser().resolve()
        self.profiles_root = self.data_dir / "profiles"
        self._lock = threading.RLock()
        # normalized_profile_path -> {"session_id": str, "engine": str, "provider": str, "account_id": str, "lock": RLock}
        self._owners: dict[str, dict[str, Any]] = {}
        self._sessions: dict[str, dict[str, Any]] = {}

    @staticmethod
    def _safe_slug(value: str) -> str:
        cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(value or "default").strip()).strip("-")
        return cleaned[:64] or "default"

    def resolve_profile_dir(self, provider: str, account_id: str = "default", engine: str = "selenium") -> Path:
        """Resolve an engine-isolated profile directory without breaking existing Selenium profiles."""
        prov = self._safe_slug(provider)
        acc = self._safe_slug(account_id)
        eng = self._safe_slug(engine)

        if eng == "playwright":
            # Separate directory from Selenium so Chromium/Chrome profile locks and DevTools pipes never collide
            return (self.profiles_root / f"pw-{prov}-{acc}").resolve()

        # Preserve existing HanaMedia Selenium profile conventions
        if prov in ("google_flow", "flow", "veo_flow") and acc == "default":
            return (self.profiles_root / "google-flow" / "Default").resolve()
        if prov == "muse" and acc != "default":
            return (self.profiles_root / acc).resolve()
        return (self.profiles_root / f"{prov}-{acc}").resolve()

    def acquire_profile(
        self,
        profile_dir: str | Path,
        *,
        engine: str,
        provider: str,
        account_id: str = "default",
    ) -> str:
        """Acquire exclusive ownership of `profile_dir` for `engine`, raising `ProfileConflictError` on collision."""
        norm = str(Path(profile_dir).expanduser().resolve())
        now = time.time()
        with self._lock:
            existing = self._owners.get(norm)
            if existing is not None:
                if existing["engine"] != engine:
                    raise ProfileConflictError(
                        f"Chrome profile '{norm}' đang được giữ bởi engine '{existing['engine']}' "
                        f"(session {existing['session_id']}). Không mở đồng thời bằng '{engine}'."
                    )
                return existing["session_id"]

            session_id = "bs_" + uuid.uuid4().hex[:14]
            Path(norm).mkdir(parents=True, exist_ok=True)
            entry = {
                "session_id": session_id,
                "engine": engine,
                "provider": provider,
                "account_id": account_id,
                "profile_path": norm,
                "lock": threading.RLock(),
                "created_at": now,
                "last_health_at": now,
            }
            self._owners[norm] = entry
            self._sessions[session_id] = entry

        with self.store.connect() as db:
            db.execute(
                """INSERT OR REPLACE INTO automation_browser_sessions
                   (session_id, provider, account_id, engine, profile_path, pid, status, active_tabs, last_health_at, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, 0, 'active', 1, ?, ?, ?)""",
                (session_id, provider, account_id, engine, norm, now, now, now),
            )
        return session_id

    def attach_engine(self, session_id: str, engine_instance: BrowserAutomationEngine, pid: int = 0) -> None:
        now = time.time()
        with self._lock:
            entry = self._sessions.get(session_id)
            if entry is not None:
                entry["instance"] = engine_instance
                entry["pid"] = int(pid or 0)
                entry["last_health_at"] = now
        with self.store.connect() as db:
            db.execute(
                "UPDATE automation_browser_sessions SET pid=?, status='active', last_health_at=?, updated_at=? WHERE session_id=?",
                (int(pid or 0), now, now, session_id),
            )

    def session_lock(self, session_id: str) -> threading.RLock:
        with self._lock:
            entry = self._sessions.get(session_id)
            if not entry:
                raise KeyError(f"Browser session not found: {session_id}")
            return entry["lock"]

    def record_health(self, session_id: str, *, ok: bool, active_tabs: int = 1) -> None:
        now = time.time()
        status = "active" if ok else "disconnected"
        with self._lock:
            entry = self._sessions.get(session_id)
            if entry:
                entry["last_health_at"] = now
                entry["status"] = status
        with self.store.connect() as db:
            db.execute(
                "UPDATE automation_browser_sessions SET status=?, active_tabs=?, last_health_at=?, updated_at=? WHERE session_id=?",
                (status, int(active_tabs), now, now, session_id),
            )

    def release_session(self, session_id: str, *, close_engine: bool = True) -> None:
        engine_obj = None
        with self._lock:
            entry = self._sessions.pop(session_id, None)
            if entry:
                self._owners.pop(entry["profile_path"], None)
                engine_obj = entry.get("instance")
        if close_engine and engine_obj is not None:
            try:
                engine_obj.close()
            except Exception:  # noqa: BLE001
                pass
        now = time.time()
        with self.store.connect() as db:
            db.execute(
                "UPDATE automation_browser_sessions SET status='closed', active_tabs=0, updated_at=? WHERE session_id=?",
                (now, session_id),
            )

    def close_all(self) -> None:
        with self._lock:
            sids = list(self._sessions.keys())
        for sid in sids:
            self.release_session(sid, close_engine=True)

    def active_sessions(self) -> list[dict[str, Any]]:
        with self._lock:
            out = []
            for entry in self._sessions.values():
                out.append({
                    "session_id": entry["session_id"],
                    "provider": entry["provider"],
                    "account_id": entry["account_id"],
                    "engine": entry["engine"],
                    "profile_path": entry["profile_path"],
                    "pid": entry.get("pid", 0),
                    "status": entry.get("status", "active"),
                    "last_health_at": entry.get("last_health_at", 0.0),
                })
            return out

    def build_launch_config(
        self,
        provider: str,
        *,
        account_id: str = "default",
        engine: str = "selenium",
        download_dir: str | Path | None = None,
        headless: bool = False,
        proxy_server: str = "",
        cdp_endpoint: str = "",
    ) -> BrowserLaunchConfig:
        prof = self.resolve_profile_dir(provider, account_id=account_id, engine=engine)
        dl = Path(download_dir).resolve() if download_dir else (self.data_dir / "downloads" / f"{provider}-{account_id}").resolve()
        dl.mkdir(parents=True, exist_ok=True)
        return BrowserLaunchConfig(
            provider=provider,
            account_id=account_id,
            engine=engine,
            profile_dir=prof,
            download_dir=dl,
            headless=headless,
            proxy_server=proxy_server,
            cdp_endpoint=cdp_endpoint,
        )
