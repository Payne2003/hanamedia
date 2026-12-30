"""Batch Generation Orchestrator, Idempotency Guard, Multi-Tier Concurrency & Crash Recovery (Sections XV–XVII, XX, XXIII).

Core Invariants:
1. SHA-256 `prompt_hash`, `reference_hash`, `settings_hash` -> `idempotency_key` blocks accidental duplicate submissions
   while explicit `regenerate=True` records `regenerate_of_job_id` lineage without overwriting previous files.
2. Startup `recover_after_crash()`:
   - Pre-submit interrupted jobs (`OPENING_BROWSER` .. `READY_TO_SUBMIT`) -> reset safely to `QUEUED`.
   - Interrupted `SUBMITTING` jobs -> transitioned to `SUBMISSION_UNKNOWN` (NEVER auto-clicks Generate again!).
   - Interrupted `SUBMITTED` / `GENERATING` jobs -> transitioned to `BROWSER_DISCONNECTED`.
   - Interrupted `DOWNLOADING` / `VALIDATING_MEDIA` jobs -> partial `.part` cleaned, moved to `DOWNLOAD_FAILED` for download-only retry.
3. 5-tier concurrency (`global`, `provider`, `browser`, `account`, `download`) + hardware RAM/CPU backpressure check.
4. Direct linkage with `Viết kịch bản` (`script_scenes`): preserves `prompt_locked`, stores `selected_provider`/`selected_model`,
   and writes verified output paths back to `generated_images_json` / `generated_videos_json`.
"""
from __future__ import annotations

import csv
import ctypes
import hashlib
import json
import os
import threading
import time
import uuid
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .cdp_diagnostics import BrowserDiagnosticsService, redact_diagnostic_text
from .download_manager import UnifiedDownloadManager
from .extension_host import (
    ExtensionEngine,
    install_native_messaging_host,
    open_extension_folder,
)
from .interfaces import BrowserAutomationEngine
from .media_validator import MediaValidator
from .model_discovery import DynamicModelDiscovery
from .official_api_engine import OfficialAPIEngine
from .playwright_engine import PlaywrightEngine
from .providers import ProviderRegistry
from .router import SmartAutomationRouter
from .selectors import SelectorRegistry, SmartElementDiscovery
from .selenium_engine import SeleniumEngine
from .session_manager import BrowserSessionManager
from .state_machine import (
    PRE_SUBMIT_STATES,
    JobState,
    JobStateMachine,
)
from .vision_fallback import VisionAutomationService


class IdempotencyGuard:
    """Computes deterministic SHA-256 job signatures and prevents duplicate credit-spending submissions."""

    def __init__(self, store):
        self.store = store

    @staticmethod
    def compute_hashes(
        *,
        provider: str,
        model: str,
        kind: str,
        prompt: str,
        references: list[str] | None = None,
        settings: dict[str, Any] | None = None,
    ) -> dict[str, str]:
        norm_prompt = " ".join(str(prompt or "").strip().split())
        prompt_hash = hashlib.sha256(norm_prompt.encode("utf-8")).hexdigest()
        norm_refs = sorted(str(r).strip() for r in (references or []) if str(r).strip())
        ref_hash = hashlib.sha256(json.dumps(norm_refs, ensure_ascii=False).encode("utf-8")).hexdigest()
        norm_settings = json.dumps(settings or {}, sort_keys=True, ensure_ascii=False)
        settings_hash = hashlib.sha256(norm_settings.encode("utf-8")).hexdigest()
        idem_raw = f"{provider.lower()}|{model.lower()}|{kind.lower()}|{prompt_hash}|{ref_hash}|{settings_hash}"
        idem_key = hashlib.sha256(idem_raw.encode("utf-8")).hexdigest()
        return {
            "prompt_hash": prompt_hash,
            "reference_hash": ref_hash,
            "settings_hash": settings_hash,
            "idempotency_key": idem_key,
        }

    def find_existing(self, idempotency_key: str) -> dict[str, Any] | None:
        with self.store.connect() as db:
            row = db.execute(
                """SELECT * FROM automation_jobs
                   WHERE idempotency_key=? AND state NOT IN ('FAILED', 'CANCELLED')
                   ORDER BY created_at DESC LIMIT 1""",
                (idempotency_key,),
            ).fetchone()
        return dict(row) if row else None


def check_hardware_backpressure(*, min_free_ram_mb: int = 350, max_load_per_cpu: float = 3.5) -> dict[str, Any]:
    """Cross-platform lightweight RAM/CPU health probe without external C dependencies."""
    free_ram_mb = 4096
    cpu_count = max(1, os.cpu_count() or 2)
    load_per_cpu = 0.0

    if os.name == "nt":
        try:
            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                free_ram_mb = int(stat.ullAvailPhys // (1024 * 1024))
        except Exception:  # noqa: BLE001
            pass
    else:
        meminfo = Path("/proc/meminfo")
        if meminfo.is_file():
            try:
                for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
                    if line.startswith("MemAvailable:"):
                        kb = int(line.split()[1])
                        free_ram_mb = kb // 1024
                        break
            except Exception:  # noqa: BLE001
                pass
        if hasattr(os, "getloadavg"):
            try:
                load_per_cpu = round(os.getloadavg()[0] / cpu_count, 2)
            except OSError:
                load_per_cpu = 0.0

    throttled = free_ram_mb < min_free_ram_mb or (load_per_cpu > max_load_per_cpu)
    return {
        "throttled": throttled,
        "free_ram_mb": free_ram_mb,
        "cpu_count": cpu_count,
        "load_per_cpu": load_per_cpu,
        "reason": (
            f"Tạm giảm tốc hàng đợi do tài nguyên máy thấp (RAM trống {free_ram_mb}MB, tải CPU {load_per_cpu})."
            if throttled
            else ""
        ),
    }


def _read_xlsx_rows(xlsx_path: Path) -> list[dict[str, str]]:
    """Dependency-free `.xlsx` first-sheet reader using stdlib `zipfile` + `xml.etree.ElementTree`."""
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(xlsx_path, "r") as zf:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in root.findall("m:si", ns):
                texts = [t.text or "" for t in si.findall(".//m:t", ns)]
                shared.append("".join(texts))
        sheet_name = next((n for n in zf.namelist() if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")), "")
        if not sheet_name:
            return []
        sheet = ET.fromstring(zf.read(sheet_name))
        rows_raw: list[list[str]] = []
        for row in sheet.findall(".//m:sheetData/m:row", ns):
            vals: list[str] = []
            for cell in row.findall("m:c", ns):
                t_attr = cell.attrib.get("t", "")
                v_el = cell.find("m:v", ns)
                inline_el = cell.find(".//m:is/m:t", ns)
                if t_attr == "s" and v_el is not None and (v_el.text or "").isdigit():
                    idx = int(v_el.text)
                    vals.append(shared[idx] if 0 <= idx < len(shared) else "")
                elif inline_el is not None:
                    vals.append(inline_el.text or "")
                elif v_el is not None:
                    vals.append(v_el.text or "")
                else:
                    vals.append("")
            if any(v.strip() for v in vals):
                rows_raw.append(vals)
        if not rows_raw:
            return []
        headers = [h.strip().lower() for h in rows_raw[0]]
        if "prompt" not in headers:
            return [{"prompt": r[0].strip()} for r in rows_raw if r and r[0].strip()]
        out: list[dict[str, str]] = []
        for r in rows_raw[1:]:
            item = {headers[i]: (r[i].strip() if i < len(r) else "") for i in range(len(headers))}
            if item.get("prompt"):
                out.append(item)
        return out


class BatchGenerationOrchestrator:
    """Master coordinator for Hybrid Automation Engine V2.0."""

    def __init__(self, store, data_dir: str | Path, *, auto_recover: bool = True):
        self.store = store
        self.data_dir = Path(data_dir).expanduser().resolve()
        self.sessions = BrowserSessionManager(store, self.data_dir)
        self.diagnostics = BrowserDiagnosticsService(store, self.data_dir)
        self.selectors = SelectorRegistry(store)
        self.vision = VisionAutomationService(store)
        self.discovery = SmartElementDiscovery(self.selectors, diagnostics=self.diagnostics, vision_service=self.vision)
        self.api_engine = OfficialAPIEngine(store, diagnostics=self.diagnostics)
        self.model_discovery = DynamicModelDiscovery(store, api_engine=self.api_engine)
        self.providers = ProviderRegistry(store, self.discovery, self.model_discovery, self.api_engine)
        self.extension_engine = ExtensionEngine(store=store, data_dir=self.data_dir)
        self.router = SmartAutomationRouter(
            store,
            self.providers,
            self.api_engine,
            extension_connected_fn=self.extension_engine.is_connected,
            extension_registered_fn=self.extension_engine.is_registered,
        )
        self.validator = MediaValidator(store)
        self.downloads = UnifiedDownloadManager(
            store,
            self.data_dir,
            validator=self.validator,
            diagnostics=self.diagnostics,
        )
        self.state_machine = JobStateMachine(store)
        self.idempotency = IdempotencyGuard(store)

        # 5-tier concurrency limits (Section XVI)
        self.limits = {
            "global": 4,
            "browser": 2,
            "account": 1,
            "download": 3,
            "providers": {"muse": 3, "google_flow": 2, "google_veo_api": 4},
        }
        self._global_sem = threading.BoundedSemaphore(self.limits["global"])
        self._browser_sem = threading.BoundedSemaphore(self.limits["browser"])
        self._download_sem = threading.BoundedSemaphore(self.limits["download"])
        self._provider_sems = {
            k: threading.BoundedSemaphore(v) for k, v in self.limits["providers"].items()
        }
        self._account_locks: dict[str, threading.RLock] = {}
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._paused = False
        self._worker_thread: threading.Thread | None = None

        if auto_recover:
            self.recover_after_crash()

    def _account_lock(self, provider: str, account_id: str) -> threading.RLock:
        key = f"{provider}::{account_id or 'default'}"
        with self._lock:
            if key not in self._account_locks:
                self._account_locks[key] = threading.RLock()
            return self._account_locks[key]

    # ---------------- Crash Recovery (Sections XVII & XX) ----------------
    def recover_after_crash(self) -> dict[str, int]:
        """Safely reconcile interrupted in-flight jobs after an app/OS crash WITHOUT duplicate Generate clicks."""
        counts = {"requeued": 0, "submission_unknown": 0, "browser_disconnected": 0, "download_failed": 0}
        # Clean leftover `.part` files in automation outputs root if present
        if self.downloads.outputs_root.is_dir():
            for part_file in self.downloads.outputs_root.rglob("*.part"):
                part_file.unlink(missing_ok=True)

        active_states = (
            *PRE_SUBMIT_STATES,
            JobState.SUBMITTING.value,
            JobState.SUBMITTED.value,
            JobState.GENERATING.value,
            JobState.DOWNLOADING.value,
            JobState.VALIDATING_MEDIA.value,
        )
        placeholders = ",".join("?" * len(active_states))
        with self.store.connect() as db:
            rows = db.execute(
                f"SELECT job_id, state FROM automation_jobs WHERE state IN ({placeholders})",
                tuple(active_states),
            ).fetchall()

        for row in rows:
            jid = row["job_id"]
            st = row["state"]
            if st in (JobState.CREATED.value, JobState.QUEUED.value):
                continue
            if st in PRE_SUBMIT_STATES:
                self.state_machine.transition(
                    jid,
                    JobState.QUEUED,
                    recovery_action="crash_requeue_unsent",
                    detail="Khôi phục sau khởi động lại: tác vụ chưa gửi lên provider -> xếp lại hàng đợi an toàn.",
                )
                counts["requeued"] += 1
            elif st == JobState.SUBMITTING.value:
                # CRITICAL: We do NOT know whether the Generate click reached the server before the crash!
                self.state_machine.transition(
                    jid,
                    JobState.SUBMISSION_UNKNOWN,
                    error_code="CRASH_DURING_SUBMIT",
                    recovery_action="hold_uncertain_submit",
                    detail="Ứng dụng tắt đúng lúc đang bấm Tạo. Giữ ở SUBMISSION_UNKNOWN để không gửi trùng mất 2 lần tín dụng.",
                )
                counts["submission_unknown"] += 1
            elif st in (JobState.SUBMITTED.value, JobState.GENERATING.value):
                self.state_machine.transition(
                    jid,
                    JobState.BROWSER_DISCONNECTED,
                    error_code="CRASH_DURING_GENERATION",
                    recovery_action="await_reconnect_or_poll",
                    detail="Phiên trình duyệt đóng khi đang tạo media. Hãy kiểm tra kết quả trên provider hoặc kết nối lại.",
                )
                counts["browser_disconnected"] += 1
            elif st in (JobState.DOWNLOADING.value, JobState.VALIDATING_MEDIA.value):
                self.state_machine.transition(
                    jid,
                    JobState.DOWNLOAD_FAILED,
                    error_code="CRASH_DURING_DOWNLOAD",
                    recovery_action="retry_download_only",
                    detail="Tải file dở dang khi ứng dụng tắt. Chỉ cần bấm Tải lại (không tạo lại).",
                )
                counts["download_failed"] += 1
        return counts

    # ---------------- Enqueue & Batch Import ----------------
    def enqueue_job(
        self,
        *,
        prompt: str,
        kind: str = "video",
        provider: str = "muse",
        model: str = "",
        engine: str = "auto",
        account_id: str = "default",
        references: list[str] | None = None,
        settings: dict[str, Any] | None = None,
        priority: int = 50,
        project_id: str = "",
        scene_id: str = "",
        output_dir: str = "",
        regenerate: bool = False,
        regenerate_of_job_id: str = "",
    ) -> dict[str, Any]:
        clean_prompt = str(prompt or "").strip()
        if not clean_prompt:
            return {"ok": False, "error_code": "EMPTY_PROMPT", "error": "Prompt không được để trống."}
        media_kind = "image" if str(kind or "").lower() == "image" else "video"
        prov_obj = self.providers.get(provider)
        prov_id = prov_obj.provider_id

        # Validate model upfront (refuse unavailable or fake models without silent switching!)
        model_check = self.model_discovery.validate_requested_model(prov_id, model, account_id=account_id)
        if not model_check.get("ok"):
            return {"ok": False, **model_check}
        effective_model = model_check["model"]

        refs = [str(r).strip() for r in (references or []) if str(r).strip()]
        cfg = dict(settings or {})
        hashes = self.idempotency.compute_hashes(
            provider=prov_id,
            model=effective_model,
            kind=media_kind,
            prompt=clean_prompt,
            references=refs,
            settings=cfg,
        )

        if not regenerate and not regenerate_of_job_id:
            dup = self.idempotency.find_existing(hashes["idempotency_key"])
            if dup is not None:
                return {
                    "ok": True,
                    "deduplicated": True,
                    "job_id": dup["job_id"],
                    "state": dup["state"],
                    "job": self._format_job(dup),
                }

        job_id = "aj_" + uuid.uuid4().hex[:16]
        now = time.time()
        with self.store.connect() as db:
            db.execute(
                """INSERT INTO automation_jobs
                   (job_id, regenerate_of_job_id, project_id, scene_id, kind, provider, model,
                    engine, account_id, state, priority, prompt, prompt_hash, reference_tokens_json,
                    reference_hash, settings_json, settings_hash, idempotency_key, output_dir,
                    created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'CREATED', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    job_id,
                    regenerate_of_job_id,
                    project_id,
                    scene_id,
                    media_kind,
                    prov_id,
                    effective_model,
                    str(engine or "auto").lower(),
                    account_id or "default",
                    max(1, min(100, int(priority))),
                    clean_prompt,
                    hashes["prompt_hash"],
                    json.dumps(refs, ensure_ascii=False),
                    hashes["reference_hash"],
                    json.dumps(cfg, ensure_ascii=False),
                    hashes["settings_hash"],
                    hashes["idempotency_key"],
                    output_dir,
                    now,
                    now,
                ),
            )

        self.state_machine.transition(job_id, JobState.VALIDATING, detail="Validated prompt, model & idempotency signature")
        self.state_machine.transition(job_id, JobState.QUEUED, detail="Ready in priority queue")
        return {"ok": True, "deduplicated": False, "job_id": job_id, "job": self.get_job(job_id)}

    def enqueue_batch(self, items: list[dict[str, Any]], **defaults: Any) -> dict[str, Any]:
        created: list[dict[str, Any]] = []
        deduped: list[str] = []
        errors: list[dict[str, Any]] = []
        for idx, raw in enumerate(items):
            merged = {**defaults, **raw}
            res = self.enqueue_job(
                prompt=str(merged.get("prompt") or ""),
                kind=str(merged.get("kind") or "video"),
                provider=str(merged.get("provider") or "muse"),
                model=str(merged.get("model") or ""),
                engine=str(merged.get("engine") or "auto"),
                account_id=str(merged.get("account_id") or "default"),
                references=merged.get("references") or [],
                settings=merged.get("settings") or {},
                priority=int(merged.get("priority") or 50),
                project_id=str(merged.get("project_id") or ""),
                scene_id=str(merged.get("scene_id") or ""),
                output_dir=str(merged.get("output_dir") or ""),
                regenerate=bool(merged.get("regenerate", False)),
            )
            if not res.get("ok"):
                errors.append({"index": idx, "error": res.get("error"), "error_code": res.get("error_code", "")})
            elif res.get("deduplicated"):
                deduped.append(res["job_id"])
            else:
                created.append(res["job"])
        return {
            "ok": len(errors) == 0 or len(created) > 0,
            "created_count": len(created),
            "deduplicated_count": len(deduped),
            "error_count": len(errors),
            "jobs": created,
            "deduplicated_job_ids": deduped,
            "errors": errors,
        }

    def import_batch_file(self, file_path: str | Path, **defaults: Any) -> dict[str, Any]:
        """Import batch prompts from `.txt`, `.csv`, `.jsonl`, or `.xlsx`."""
        path = Path(file_path).expanduser().resolve()
        if not path.is_file():
            return {"ok": False, "error": f"Không tìm thấy file batch: {path}"}
        ext = path.suffix.lower()
        items: list[dict[str, Any]] = []
        if ext == ".xlsx":
            for r in _read_xlsx_rows(path):
                refs = [x.strip() for x in (r.get("references") or "").split(",") if x.strip()]
                items.append({"prompt": r["prompt"], "references": refs})
        elif ext == ".csv":
            with open(path, "r", encoding="utf-8-sig", newline="") as fh:
                reader = csv.DictReader(fh)
                if reader.fieldnames and any(f.strip().lower() == "prompt" for f in reader.fieldnames):
                    for row in reader:
                        norm = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
                        if norm.get("prompt"):
                            refs = [x.strip() for x in norm.get("references", "").split(",") if x.strip()]
                            items.append({"prompt": norm["prompt"], "references": refs})
                else:
                    fh.seek(0)
                    for row_list in csv.reader(fh):
                        if row_list and row_list[0].strip():
                            items.append({"prompt": row_list[0].strip()})
        elif ext in (".jsonl", ".ndjson"):
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    obj = json.loads(line)
                    if isinstance(obj, dict) and obj.get("prompt"):
                        items.append(obj)
        else:
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    items.append({"prompt": line.strip()})
        return self.enqueue_batch(items, **defaults)

    def enqueue_script_scenes(
        self,
        project_id: str,
        *,
        scene_ids: list[str] | None = None,
        kind: str = "video",
        provider: str = "muse",
        model: str = "",
        engine: str = "auto",
        settings: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Batch handoff from HanaMedia native `scenes` (`projects` / CLI workflow) into Hybrid Automation V2."""
        media_kind = "image" if str(kind or "").lower() == "image" else "video"
        with self.store.connect() as db:
            sql = "SELECT * FROM scenes WHERE project_id=?"
            params: list[Any] = [project_id]
            if scene_ids:
                marks = ",".join("?" * len(scene_ids))
                sql += f" AND id IN ({marks})"
                params.extend(scene_ids)
            sql += " ORDER BY ordinal ASC"
            scenes = [dict(r) for r in db.execute(sql, params).fetchall()]
            has_refs_tbl = bool(
                db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='scene_refs'").fetchone()
            )
            ref_map: dict[str, list[str]] = {}
            if has_refs_tbl and scenes:
                s_ids = [sc["id"] for sc in scenes]
                marks = ",".join("?" * len(s_ids))
                for r in db.execute(
                    f"SELECT scene_id, image_token FROM scene_refs WHERE scene_id IN ({marks}) AND image_token != ''",
                    s_ids,
                ).fetchall():
                    tok = str(r["image_token"])
                    img_info = self.store.image_file(tok)
                    ref_map.setdefault(str(r["scene_id"]), []).append(str(img_info[0]) if img_info else tok)

        if not scenes:
            return {"ok": False, "error": "Không tìm thấy cảnh nào trong dự án."}

        items: list[dict[str, Any]] = []
        for sc in scenes:
            prompt_text = str(sc.get("prompt") or sc.get("action") or "").strip()
            if not prompt_text:
                continue
            items.append({
                "prompt": prompt_text,
                "kind": media_kind,
                "provider": provider or "muse",
                "model": model,
                "engine": engine,
                "references": ref_map.get(str(sc["id"]), []),
                "settings": settings or {},
                "project_id": project_id,
                "scene_id": str(sc["id"]),
            })

        if not items:
            return {"ok": False, "error": "Các cảnh đã chọn chưa có prompt."}
        return self.enqueue_batch(items)

    def _record_scene_output(self, job: dict[str, Any], output_path: str, media_id: str) -> None:
        """Ảnh vừa tạo vào Thư viện ảnh (màn Tạo hình ảnh đọc từ đó)."""
        if job.get("kind") != "image":
            return
        try:
            path = Path(output_path)
            self.store.media.add_image(path.read_bytes(), path.name, source="generated", strict=False)
        except Exception as exc:  # noqa: BLE001 — file ảnh đã lưu xong; lỗi thư viện không làm hỏng việc tạo ảnh
            self.diagnostics.record_event("library", "import_failed", {"job_id": job.get("job_id"), "error": str(exc)[:300]},
                                          severity="warn")

    # ---------------- Job Execution Pipeline ----------------
    def execute_job(
        self,
        job_id: str,
        *,
        browser_factory: Callable[[str], BrowserAutomationEngine] | None = None,
        headless: bool = True,
        target_url_override: str = "",
        poll_interval_s: float = 0.2,
        generation_timeout_s: float = 300.0,
    ) -> dict[str, Any]:
        """Execute a single queued job through the 32-state machine with full session lock & timing separation."""
        job = self.get_job(job_id)
        if not job:
            return {"ok": False, "error": f"Không tìm thấy job '{job_id}'."}
        if job["state"] != JobState.QUEUED.value:
            return {"ok": False, "error": f"Job '{job_id}' không ở trạng thái QUEUED (hiện tại: {job['state']})."}

        provider = self.providers.get(job["provider"])
        route = self.router.select_engine(
            provider.provider_id,
            job["engine"],
            current_job_state=job["state"],
            locked_engine=job["resolved_engine"],
        )
        if not route.get("ok"):
            self.state_machine.transition(job_id, JobState.FAILED, error_code="ROUTER_ERROR", detail=route.get("error", ""))
            return route
        chosen_engine_name = route["engine"]

        prov_sem = self._provider_sems.get(provider.provider_id, self._global_sem)
        acc_lock = self._account_lock(provider.provider_id, job["account_id"])

        with self._global_sem, prov_sem, acc_lock:
            if chosen_engine_name == "official_api":
                return self._execute_official_api_job(job, provider, poll_interval_s=poll_interval_s, generation_timeout_s=generation_timeout_s)
            with self._browser_sem:
                return self._execute_browser_job(
                    job,
                    provider,
                    chosen_engine_name,
                    browser_factory=browser_factory,
                    headless=headless,
                    target_url_override=target_url_override,
                    poll_interval_s=poll_interval_s,
                    generation_timeout_s=generation_timeout_s,
                )

    def _execute_official_api_job(
        self,
        job: dict[str, Any],
        provider,
        *,
        poll_interval_s: float,
        generation_timeout_s: float,
    ) -> dict[str, Any]:
        jid = job["job_id"]
        t_auto_start = time.perf_counter()
        self.state_machine.transition(jid, JobState.CHECKING_AUTH, engine="official_api")
        auth = provider.check_authentication()
        if not auth.get("ok"):
            self.state_machine.transition(jid, JobState.AUTH_REQUIRED, error_code="AUTH_REQUIRED", detail=auth.get("error", ""))
            return auth

        self.state_machine.transition(jid, JobState.READY_TO_SUBMIT, engine="official_api")
        self.state_machine.transition(jid, JobState.SUBMITTING, engine="official_api")
        auto_ms = round((time.perf_counter() - t_auto_start) * 1000, 2)

        t_gen_start = time.perf_counter()
        ext = ".png" if job["kind"] == "image" else ".mp4"
        temp_out = self.downloads.outputs_root / f".api_{jid}{ext}.part"
        temp_out.parent.mkdir(parents=True, exist_ok=True)
        start_res = provider.start_generation({
            "prompt": job["prompt"],
            "media_type": job["kind"],
            "model": job["model"],
            "settings": job["settings"],
            "references": job["references"],
            "output_path": temp_out,
        })
        if not start_res.get("ok"):
            if start_res.get("submission_unknown"):
                self.state_machine.transition(jid, JobState.SUBMISSION_UNKNOWN, error_code="API_TIMEOUT", detail=start_res.get("error", ""))
                return start_res
            err_code = str(start_res.get("error_code") or "API_REJECTED")
            target_st = JobState.MODEL_UNAVAILABLE if err_code == "MODEL_UNAVAILABLE" else JobState.FAILED
            if target_st == JobState.MODEL_UNAVAILABLE:
                # SUBMITTING -> FAILED when deterministic pre-execution rejection
                target_st = JobState.FAILED
            self.state_machine.transition(jid, target_st, error_code=err_code, detail=start_res.get("error", ""))
            self.router.record_outcome(provider.provider_id, "official_api", ok=False, error=start_res.get("error", ""))
            return start_res

        if job["kind"] == "image":
            gen_ms = round((time.perf_counter() - t_gen_start) * 1000, 2)
            self.state_machine.transition(jid, JobState.OUTPUT_READY)
            t_dl_start = time.perf_counter()
            self.state_machine.transition(jid, JobState.DOWNLOADING)
            self.state_machine.transition(jid, JobState.VALIDATING_MEDIA)
            dest_dir = Path(job["output_dir"]).resolve() if job["output_dir"] else (self.downloads.outputs_root / "image")
            fin = self.downloads.finalize_from_temp(
                Path(start_res["path"]),
                dest_dir,
                f"image_{jid}.png",
                media_type="image",
                job_id=jid,
                scene_id=job["scene_id"],
            )
            dl_ms = round((time.perf_counter() - t_dl_start) * 1000, 2)
            return self._complete_or_fail_download(jid, job, provider.provider_id, "official_api", fin, auto_ms, gen_ms, dl_ms)

        op_name = start_res["operation_name"]
        self.state_machine.transition(jid, JobState.SUBMITTED, provider_job_id=op_name)
        self.state_machine.transition(jid, JobState.GENERATING)
        deadline = time.perf_counter() + generation_timeout_s
        op_result = None
        while time.perf_counter() < deadline:
            st = provider.get_generation_status({"operation_name": op_name})
            if not st.get("ok"):
                self.state_machine.transition(jid, JobState.FAILED, error_code="GENERATION_FAILED", detail=st.get("error", ""))
                self.router.record_outcome(provider.provider_id, "official_api", ok=False, error=st.get("error", ""))
                return st
            if st.get("status") == "output_ready":
                op_result = st.get("operation_result")
                break
            time.sleep(poll_interval_s)

        if op_result is None:
            self.state_machine.transition(jid, JobState.NETWORK_ERROR, error_code="POLL_TIMEOUT", detail="Quá thời gian chờ Google Veo API.")
            return {"ok": False, "error": "Poll timeout"}

        gen_ms = round((time.perf_counter() - t_gen_start) * 1000, 2)
        self.state_machine.transition(jid, JobState.OUTPUT_READY)
        t_dl_start = time.perf_counter()
        with self._download_sem:
            self.state_machine.transition(jid, JobState.DOWNLOADING)
            dest_dir = Path(job["output_dir"]).resolve() if job["output_dir"] else (self.downloads.outputs_root / "video")
            dest_dir.mkdir(parents=True, exist_ok=True)
            final_name = f"video_{jid}.mp4"
            dl_source = ""
            if isinstance(op_result, dict):
                samples = ((op_result.get("response") or {}).get("generateVideoResponse") or {}).get("generatedSamples") or []
                if samples and isinstance(samples[0], dict):
                    dl_source = str((samples[0].get("video") or {}).get("uri") or "")
                if not dl_source:
                    dl_source = str(op_result.get("video_uri") or op_result.get("uri") or "")
            if not dl_source:
                dl_source = f"api://{provider.provider_id}/{op_name}"
            dl_id = self.downloads._create_download_record(
                job_id=jid,
                source_url=dl_source,
                temp_path=temp_out,
                final_path=dest_dir / final_name,
            )
            dl_res = provider.download_outputs({"operation_result": op_result}, temp_out)
            if not dl_res.get("ok"):
                temp_out.unlink(missing_ok=True)
                self.downloads._update_download_record(
                    dl_id,
                    status="failed",
                    error=dl_res.get("error", "") or "API download failed",
                )
                self.state_machine.transition(jid, JobState.DOWNLOAD_FAILED, error_code="DOWNLOAD_FAILED", detail=dl_res.get("error", ""))
                return {**dl_res, "download_id": dl_id}
            self.state_machine.transition(jid, JobState.VALIDATING_MEDIA)
            fin = self.downloads.finalize_from_temp(
                temp_out,
                dest_dir,
                final_name,
                media_type="video",
                job_id=jid,
                scene_id=job["scene_id"],
                requested_duration=float((job["settings"] or {}).get("duration") or 0.0),
                download_id=dl_id,
            )
        dl_ms = round((time.perf_counter() - t_dl_start) * 1000, 2)
        return self._complete_or_fail_download(jid, job, provider.provider_id, "official_api", fin, auto_ms, gen_ms, dl_ms)

    def _execute_browser_job(
        self,
        job: dict[str, Any],
        provider,
        engine_name: str,
        *,
        browser_factory: Callable[[str], BrowserAutomationEngine] | None,
        headless: bool,
        target_url_override: str,
        poll_interval_s: float,
        generation_timeout_s: float,
    ) -> dict[str, Any]:
        jid = job["job_id"]
        t_auto_start = time.perf_counter()
        self.state_machine.transition(jid, JobState.OPENING_BROWSER, engine=engine_name)

        launch_cfg = self.sessions.build_launch_config(
            provider.provider_id,
            account_id=job["account_id"],
            engine=engine_name,
            headless=headless,
        )
        session_id = self.sessions.acquire_profile(
            launch_cfg.profile_dir,
            engine=engine_name,
            provider=provider.provider_id,
            account_id=job["account_id"],
        )
        engine_obj: BrowserAutomationEngine
        if browser_factory is not None:
            engine_obj = browser_factory(engine_name)
        elif engine_name == "playwright":
            engine_obj = PlaywrightEngine(diagnostics=self.diagnostics)
        elif engine_name == "extension":
            engine_obj = self.extension_engine
        else:
            engine_obj = SeleniumEngine(diagnostics=self.diagnostics)

        try:
            with self.sessions.session_lock(session_id):
                launch_res = engine_obj.launch_browser(launch_cfg)
                if not launch_res.get("ok"):
                    self.state_machine.transition(
                        jid,
                        JobState.BROWSER_DISCONNECTED,
                        error_code="LAUNCH_FAILED",
                        detail=launch_res.get("error", ""),
                    )
                    self.router.record_outcome(provider.provider_id, engine_name, ok=False, error=launch_res.get("error", ""))
                    return launch_res
                self.sessions.attach_engine(session_id, engine_obj)

                nav_url = target_url_override or provider.official_url
                nav_res = engine_obj.navigate(nav_url)
                if not nav_res.get("ok"):
                    self.state_machine.transition(jid, JobState.NETWORK_ERROR, error_code="NAVIGATE_FAILED", detail=nav_res.get("error", ""))
                    self.router.record_outcome(provider.provider_id, engine_name, ok=False, error=nav_res.get("error", ""))
                    return nav_res

                self.state_machine.transition(jid, JobState.CHECKING_AUTH)
                auth = provider.check_authentication(engine_obj)
                if not auth.get("ok"):
                    code = str(auth.get("error_code") or "AUTH_REQUIRED")
                    target_st = {
                        "AUTH_REQUIRED": JobState.AUTH_REQUIRED,
                        "CAPTCHA_REQUIRED": JobState.MANUAL_INTERVENTION,
                        "QUOTA_EXCEEDED": JobState.INSUFFICIENT_CREDIT,
                    }.get(code, JobState.AUTH_REQUIRED)
                    self.state_machine.transition(jid, target_st, error_code=code, detail=auth.get("error", ""))
                    return auth

                self.state_machine.transition(jid, JobState.DISCOVERING_MODELS)
                provider.discover_models(engine_obj)

                if job["model"] and job["model"] not in ("", "auto", "muse-default"):
                    self.state_machine.transition(jid, JobState.SELECTING_MODEL)
                    sel_res = provider.select_model(job["model"], engine_obj)
                    if not sel_res.get("ok") and sel_res.get("status") != "unsupported":
                        self.state_machine.transition(
                            jid,
                            JobState.MODEL_UNAVAILABLE,
                            error_code="MODEL_UNAVAILABLE",
                            detail=sel_res.get("error", ""),
                        )
                        return sel_res

                self.state_machine.transition(jid, JobState.CONFIGURING_SETTINGS)
                cfg_res = provider.configure_generation({"model": job["model"], **(job["settings"] or {})}, engine_obj)
                if not cfg_res.get("ok"):
                    self.state_machine.transition(jid, JobState.FAILED, error_code="INVALID_SETTINGS", detail=cfg_res.get("error", ""))
                    return cfg_res

                if job["references"]:
                    self.state_machine.transition(jid, JobState.UPLOADING_REFERENCES)
                    up_res = provider.upload_references(job["references"], engine_obj)
                    if not up_res.get("ok"):
                        st = JobState.MANUAL_INTERVENTION if up_res.get("manual_intervention_required") else JobState.SELECTOR_FAILED
                        self.state_machine.transition(jid, st, error_code="UPLOAD_FAILED", detail=up_res.get("reason") or up_res.get("error") or "")
                        return up_res

                self.state_machine.transition(jid, JobState.ENTERING_PROMPT)
                prompt_res = provider.submit_prompt(job["prompt"], engine_obj)
                if not prompt_res.get("ok"):
                    st = JobState.MANUAL_INTERVENTION if prompt_res.get("manual_intervention_required") else JobState.SELECTOR_FAILED
                    self.state_machine.transition(jid, st, error_code="PROMPT_FILL_FAILED", detail=prompt_res.get("reason") or prompt_res.get("error") or "")
                    return prompt_res

                baseline = len((provider.discover_outputs({}, engine_obj).get("outputs")) or [])
                self.state_machine.transition(jid, JobState.READY_TO_SUBMIT, checkpoint={"baseline_outputs": baseline})
                self.state_machine.transition(jid, JobState.SUBMITTING)

                # Click submit / generate button
                if provider.provider_id == "google_flow":
                    gen_loc = self.discovery.locate(engine_obj, "google_flow", "generate_button", per_locator_timeout_ms=3500)
                    if not gen_loc.get("ok"):
                        self.state_machine.transition(jid, JobState.FAILED, error_code="SUBMIT_BUTTON_MISSING", detail="Chưa bấm Tạo (không tìm thấy nút).")
                        return gen_loc
                    click_res = engine_obj.click(gen_loc["locator"], timeout_ms=5000)
                else:
                    click_res = engine_obj.click(
                        {"type": "css", "value": "button[type='submit'], [data-testid='send-button'], button[aria-label*='Send'], button[aria-label*='Gửi']"},
                        timeout_ms=5000,
                    )

                auto_ms = round((time.perf_counter() - t_auto_start) * 1000, 2)
                if not click_res.get("ok"):
                    # Click timed out or connection dropped right at submit -> mark SUBMISSION_UNKNOWN safely!
                    hc = engine_obj.health_check()
                    if not hc.get("ok"):
                        self.state_machine.transition(
                            jid,
                            JobState.SUBMISSION_UNKNOWN,
                            error_code="BROWSER_DROPPED_AT_SUBMIT",
                            detail=click_res.get("error", ""),
                        )
                        return {"ok": False, "submission_unknown": True, "error": click_res.get("error")}
                    self.state_machine.transition(jid, JobState.FAILED, error_code="SUBMIT_CLICK_FAILED", detail=click_res.get("error", ""))
                    return click_res

                self.state_machine.transition(jid, JobState.SUBMITTED, provider_url=nav_url)
                self.state_machine.transition(jid, JobState.GENERATING)

                t_gen_start = time.perf_counter()
                deadline = time.perf_counter() + generation_timeout_s
                ready = False
                while time.perf_counter() < deadline:
                    st = provider.get_generation_status({"baseline_outputs": baseline}, engine_obj)
                    if not st.get("ok"):
                        self.state_machine.transition(jid, JobState.FAILED, error_code=st.get("error_code", "GEN_ERROR"), detail=st.get("error", ""))
                        self.router.record_outcome(provider.provider_id, engine_name, ok=False, error=st.get("error", ""))
                        return st
                    if st.get("status") == "output_ready":
                        ready = True
                        break
                    time.sleep(poll_interval_s)

                if not ready:
                    self.state_machine.transition(jid, JobState.NETWORK_ERROR, error_code="GENERATION_TIMEOUT", detail="Hết thời gian chờ kết quả từ provider.")
                    return {"ok": False, "error": "Generation timeout"}

                gen_ms = round((time.perf_counter() - t_gen_start) * 1000, 2)
                self.state_machine.transition(jid, JobState.OUTPUT_READY)

                t_dl_start = time.perf_counter()
                with self._download_sem:
                    self.state_machine.transition(jid, JobState.DOWNLOADING)
                    dest_dir = Path(job["output_dir"]).resolve() if job["output_dir"] else (self.downloads.outputs_root / job["kind"])
                    ext = ".png" if job["kind"] == "image" else ".mp4"
                    temp_part = dest_dir / f".dl_{jid}.part"
                    dest_dir.mkdir(parents=True, exist_ok=True)
                    dl_raw = provider.download_outputs(
                        {"download_timeout_ms": 60_000},
                        temp_part,
                        engine=engine_obj,
                    )
                    if not dl_raw.get("ok"):
                        temp_part.unlink(missing_ok=True)
                        self.state_machine.transition(jid, JobState.DOWNLOAD_FAILED, error_code="DOWNLOAD_FAILED", detail=dl_raw.get("error", ""))
                        return {"ok": False, "download_failed": True, "error": dl_raw.get("error")}
                    self.state_machine.transition(jid, JobState.VALIDATING_MEDIA)
                    fin = self.downloads.finalize_from_temp(
                        temp_part,
                        dest_dir,
                        f"{job['kind']}_{jid}{ext}",
                        media_type=job["kind"],
                        job_id=jid,
                        scene_id=job["scene_id"],
                        requested_duration=float((job["settings"] or {}).get("duration") or 0.0),
                    )
                dl_ms = round((time.perf_counter() - t_dl_start) * 1000, 2)
                return self._complete_or_fail_download(jid, job, provider.provider_id, engine_name, fin, auto_ms, gen_ms, dl_ms)
        finally:
            self.sessions.release_session(session_id, close_engine=True)

    def _complete_or_fail_download(
        self,
        job_id: str,
        job: dict[str, Any],
        provider_id: str,
        engine_name: str,
        fin: dict[str, Any],
        auto_ms: float,
        gen_ms: float,
        dl_ms: float,
    ) -> dict[str, Any]:
        with self.store.connect() as db:
            db.execute(
                "UPDATE automation_jobs SET automation_ms=?, generation_ms=?, download_ms=?, updated_at=? WHERE job_id=?",
                (auto_ms, gen_ms, dl_ms, time.time(), job_id),
            )
        if not fin.get("ok"):
            self.state_machine.transition(
                job_id,
                JobState.DOWNLOAD_FAILED,
                error_code=str(fin.get("error_code") or "MEDIA_VALIDATION_FAILED"),
                detail=fin.get("error", ""),
            )
            self.router.record_outcome(provider_id, engine_name, ok=False, duration_ms=auto_ms + dl_ms, error=fin.get("error", ""))
            return fin

        self.state_machine.transition(
            job_id,
            JobState.COMPLETED,
            output_path=fin["path"],
            detail=f"Hoàn tất & đã xác thực media ({fin['metadata'].get('width')}x{fin['metadata'].get('height')})",
        )
        self._record_scene_output(job, fin["path"], fin.get("media_id", ""))
        self.router.record_outcome(provider_id, engine_name, ok=True, duration_ms=auto_ms + dl_ms)
        return {
            "ok": True,
            "job_id": job_id,
            "state": JobState.COMPLETED.value,
            "output_path": fin["path"],
            "media_id": fin.get("media_id", ""),
            "metadata": fin["metadata"],
            "timings_ms": {"automation_ms": auto_ms, "generation_ms": gen_ms, "download_ms": dl_ms},
        }

    # ---------------- Retry, Download-Only Retry, Regenerate & Unknown Resolution ----------------
    def retry_job(self, job_id: str) -> dict[str, Any]:
        job = self.get_job(job_id)
        if not job:
            return {"ok": False, "error": "Job không tồn tại."}
        st = job["state"]
        if st == JobState.SUBMISSION_UNKNOWN.value:
            return {
                "ok": False,
                "error_code": "SUBMISSION_UNKNOWN_GUARD",
                "error": (
                    "Job đang ở trạng thái SUBMISSION_UNKNOWN (chưa rõ đã gửi lệnh Tạo hay chưa). "
                    "Hãy kiểm tra kết quả trên provider và chọn resolve_submission_unknown() để tránh mất 2 lần tín dụng."
                ),
            }
        if st == JobState.DOWNLOAD_FAILED.value:
            return {
                "ok": False,
                "error_code": "USE_DOWNLOAD_RETRY",
                "error": "Media đã được tạo xong trên provider; hãy dùng retry_job_download() để chỉ tải lại file mà không tạo lại.",
            }
        if st not in (
            JobState.FAILED.value,
            JobState.CANCELLED.value,
            JobState.AUTH_REQUIRED.value,
            JobState.MODEL_UNAVAILABLE.value,
            JobState.SELECTOR_FAILED.value,
            JobState.RATE_LIMITED.value,
            JobState.INSUFFICIENT_CREDIT.value,
            JobState.MANUAL_INTERVENTION.value,
        ):
            return {"ok": False, "error": f"Không thể retry toàn bộ từ trạng thái '{st}'."}
        self.state_machine.transition(job_id, JobState.QUEUED, recovery_action="manual_retry", detail="Người dùng yêu cầu chạy lại tác vụ chưa gửi.")
        return {"ok": True, "job": self.get_job(job_id)}

    def retry_job_download(
        self,
        job_id: str,
        *,
        fetcher: Callable[[Path], dict[str, Any]] | None = None,
        allow_loopback_fixture: bool = False,
    ) -> dict[str, Any]:
        """Retry ONLY the download & validation phase for a `DOWNLOAD_FAILED` job (zero prompt re-submission!)."""
        job = self.get_job(job_id)
        if not job:
            return {"ok": False, "error": "Job không tồn tại."}
        if job["state"] not in (JobState.DOWNLOAD_FAILED.value, JobState.OUTPUT_READY.value):
            return {"ok": False, "error": f"Job không ở trạng thái chờ tải lại (hiện tại: {job['state']})."}

        self.state_machine.transition(job_id, JobState.DOWNLOADING, recovery_action="download_only_retry")
        with self.store.connect() as db:
            dl_row = db.execute(
                "SELECT download_id FROM automation_downloads WHERE job_id=? ORDER BY created_at DESC LIMIT 1",
                (job_id,),
            ).fetchone()

        if fetcher is None and job.get("resolved_engine") == "official_api" and job.get("provider_job_id"):
            provider = self.providers.get(job["provider"])
            op_name = job["provider_job_id"]

            def _api_retry_fetcher(tmp_part: Path) -> dict[str, Any]:
                st = provider.get_generation_status({"operation_name": op_name})
                if not st.get("ok") or st.get("status") != "output_ready":
                    return {"ok": False, "error": st.get("error") or "Google API operation chưa sẵn sàng."}
                return provider.download_outputs({"operation_result": st.get("operation_result")}, tmp_part)

            fetcher = _api_retry_fetcher

        if dl_row:
            fin = self.downloads.retry_download(
                dl_row["download_id"],
                fetcher=fetcher,
                media_type=job["kind"],
                requested_duration=float((job["settings"] or {}).get("duration") or 0.0),
                allow_loopback_fixture=allow_loopback_fixture,
            )
        elif fetcher is not None:
            dest_dir = Path(job["output_dir"]).resolve() if job["output_dir"] else (self.downloads.outputs_root / job["kind"])
            dest_dir.mkdir(parents=True, exist_ok=True)
            ext = ".png" if job["kind"] == "image" else ".mp4"
            temp_part = dest_dir / f".retry_{job_id}.part"
            f_res = fetcher(temp_part)
            if not f_res.get("ok"):
                temp_part.unlink(missing_ok=True)
                self.state_machine.transition(job_id, JobState.DOWNLOAD_FAILED, error_code="RETRY_DOWNLOAD_FAILED", detail=f_res.get("error", ""))
                return f_res
            self.state_machine.transition(job_id, JobState.VALIDATING_MEDIA)
            fin = self.downloads.finalize_from_temp(
                temp_part,
                dest_dir,
                f"{job['kind']}_{job_id}{ext}",
                media_type=job["kind"],
                job_id=job_id,
                scene_id=job["scene_id"],
                requested_duration=float((job["settings"] or {}).get("duration") or 0.0),
            )
        else:
            self.state_machine.transition(job_id, JobState.DOWNLOAD_FAILED, error_code="NO_DOWNLOAD_SOURCE", detail="Không có bản ghi download để tải lại.")
            return {"ok": False, "error": "Không tìm thấy nguồn tải để thử lại."}

        if fin.get("ok"):
            if self.get_job(job_id)["state"] == JobState.DOWNLOADING.value:
                self.state_machine.transition(job_id, JobState.VALIDATING_MEDIA)
            self.state_machine.transition(job_id, JobState.COMPLETED, output_path=fin["path"], recovery_action="download_retry_succeeded")
            self._record_scene_output(job, fin["path"], fin.get("media_id", ""))
            return {"ok": True, "job_id": job_id, "state": JobState.COMPLETED.value, "output_path": fin["path"]}

        if self.get_job(job_id)["state"] != JobState.DOWNLOAD_FAILED.value:
            self.state_machine.transition(job_id, JobState.DOWNLOAD_FAILED, error_code="RETRY_VALIDATION_FAILED", detail=fin.get("error", ""))
        return fin

    def resolve_submission_unknown(self, job_id: str, decision: str) -> dict[str, Any]:
        """Explicit user resolution for `SUBMISSION_UNKNOWN`: `'not_submitted'` | `'already_submitted'` | `'cancel'`."""
        job = self.get_job(job_id)
        if not job or job["state"] != JobState.SUBMISSION_UNKNOWN.value:
            return {"ok": False, "error": "Job không ở trạng thái SUBMISSION_UNKNOWN."}
        choice = str(decision or "").strip().lower()
        if choice == "not_submitted":
            self.state_machine.transition(job_id, JobState.QUEUED, recovery_action="user_confirmed_not_submitted")
        elif choice == "already_submitted":
            self.state_machine.transition(job_id, JobState.GENERATING, recovery_action="user_confirmed_already_submitted")
        elif choice == "cancel":
            self.state_machine.transition(job_id, JobState.CANCELLED, recovery_action="user_cancelled_unknown")
        else:
            return {"ok": False, "error": "Decision phải là 'not_submitted', 'already_submitted' hoặc 'cancel'."}
        return {"ok": True, "job": self.get_job(job_id)}

    def regenerate_job(self, job_id: str) -> dict[str, Any]:
        """Explicitly create a new generation run (`regenerate_of_job_id=job_id`) without touching old outputs."""
        orig = self.get_job(job_id)
        if not orig:
            return {"ok": False, "error": "Không tìm thấy job gốc để tạo lại."}
        return self.enqueue_job(
            prompt=orig["prompt"],
            kind=orig["kind"],
            provider=orig["provider"],
            model=orig["model"],
            engine=orig["engine"],
            account_id=orig["account_id"],
            references=orig["references"],
            settings=orig["settings"],
            priority=orig["priority"],
            project_id=orig["project_id"],
            scene_id=orig["scene_id"],
            output_dir=orig["output_dir"],
            regenerate=True,
            regenerate_of_job_id=job_id,
        )

    def pause_job(self, job_id: str) -> dict[str, Any]:
        self.state_machine.transition(job_id, JobState.PAUSED, detail="Người dùng tạm dừng")
        return {"ok": True, "job": self.get_job(job_id)}

    def resume_job(self, job_id: str) -> dict[str, Any]:
        self.state_machine.transition(job_id, JobState.QUEUED, detail="Người dùng tiếp tục")
        return {"ok": True, "job": self.get_job(job_id)}

    def cancel_job(self, job_id: str) -> dict[str, Any]:
        self.state_machine.transition(job_id, JobState.CANCELLED, detail="Người dùng hủy tác vụ")
        return {"ok": True, "job": self.get_job(job_id)}

    # ---------------- Query & Worker Loop ----------------
    @staticmethod
    def _format_job(row_dict: dict[str, Any]) -> dict[str, Any]:
        out = dict(row_dict)
        try:
            out["references"] = json.loads(out.get("reference_tokens_json") or "[]")
        except ValueError:
            out["references"] = []
        try:
            out["settings"] = json.loads(out.get("settings_json") or "{}")
        except ValueError:
            out["settings"] = {}
        try:
            out["checkpoint"] = json.loads(out.get("checkpoint_json") or "{}")
        except ValueError:
            out["checkpoint"] = {}
        # Honest progress reporting: indeterminate=True during GENERATING when provider provides no real percentage!
        out["indeterminate_progress"] = out.get("state") in (
            JobState.SUBMITTING.value,
            JobState.SUBMITTED.value,
            JobState.GENERATING.value,
        )
        return out

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self.store.connect() as db:
            row = db.execute("SELECT * FROM automation_jobs WHERE job_id=?", (job_id,)).fetchone()
        return self._format_job(dict(row)) if row else None

    def list_jobs(self, *, state: str = "", kind: str = "", provider: str = "", limit: int = 100) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if state:
            clauses.append("state=?")
            params.append(state.upper())
        if kind:
            clauses.append("kind=?")
            params.append(kind.lower())
        if provider:
            clauses.append("provider=?")
            params.append(provider.lower())
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.store.connect() as db:
            rows = db.execute(
                f"SELECT * FROM automation_jobs {where_sql} ORDER BY priority DESC, created_at DESC LIMIT ?",
                (*params, max(1, min(500, int(limit)))),
            ).fetchall()
        return [self._format_job(dict(r)) for r in rows]

    def queue_summary(self) -> dict[str, Any]:
        with self.store.connect() as db:
            counts = {
                r["state"]: int(r["cnt"])
                for r in db.execute("SELECT state, COUNT(*) AS cnt FROM automation_jobs GROUP BY state").fetchall()
            }
        hw = check_hardware_backpressure()
        return {
            "paused": self._paused,
            "worker_running": bool(self._worker_thread and self._worker_thread.is_alive()),
            "counts": counts,
            "total": sum(counts.values()),
            "active_sessions": self.sessions.active_sessions(),
            "hardware": hw,
            "limits": self.limits,
        }

    def provider_health_matrix(self) -> dict[str, Any]:
        engines = self.router.available_engines()
        providers_out = []
        for p_cfg in self.providers.list_all():
            pid = p_cfg["provider_id"]
            p_obj = self.providers.get(pid)
            hc = p_obj.health_check()
            disc = self.model_discovery.discover(pid)
            route = self.router.select_engine(pid, "auto")
            providers_out.append({
                **p_cfg,
                "health": hc,
                "recommended_engine": route.get("engine", ""),
                "model_selector_supported": bool(disc.get("model_selector_supported")),
                "models": disc.get("models") or [],
            })
        return {
            "engines": engines,
            "providers": providers_out,
            "stats": self.router.engine_stats(),
        }

    def install_extension(self, extension_id: str = "", *, skip_os_registration: bool = False) -> dict[str, Any]:
        res = install_native_messaging_host(
            self.store,
            self.data_dir,
            extension_id,
            skip_os_registration=skip_os_registration,
        )
        bridge_port = self.extension_engine.ensure_bridge_started(self.data_dir)
        return {
            **res,
            "bridge_port": bridge_port,
            "connected": self.extension_engine.is_connected(),
            "registered": self.extension_engine.is_registered(),
        }

    def open_extension_dir(
        self,
        *,
        launch_file_manager: bool = True,
        skip_os_registration: bool = False,
    ) -> dict[str, Any]:
        res = open_extension_folder(
            self.store,
            self.data_dir,
            launch_file_manager=launch_file_manager,
            skip_os_registration=skip_os_registration,
        )
        bridge_port = self.extension_engine.ensure_bridge_started(self.data_dir)
        return {
            **res,
            "bridge_port": bridge_port,
            "connected": self.extension_engine.is_connected(),
            "registered": self.extension_engine.is_registered(),
        }

    def extension_info(self) -> dict[str, Any]:
        ext_id = str(self.store.setting("automation_extension_id", "") or "").strip()
        manifest_p = str(self.store.setting("automation_extension_manifest", "") or "").strip()
        ext_dir = str((self.data_dir / "chrome_extension" / "hanamedia_assistant").resolve())
        return {
            "ok": True,
            "registered": self.extension_engine.is_registered(),
            "connected": self.extension_engine.is_connected(),
            "extension_id": ext_id,
            "extension_dir": ext_dir,
            "manifest_path": manifest_p,
        }

    def start_workers(self, *, headless: bool = False) -> None:
        with self._lock:
            self._paused = False
            if self._worker_thread and self._worker_thread.is_alive():
                return
            self._stop_event.clear()
            self._worker_thread = threading.Thread(
                target=self._worker_loop,
                kwargs={"headless": headless},
                name="hanamedia-automation-v2-orchestrator",
                daemon=True,
            )
            self._worker_thread.start()

    def start_requested(self, job_id: str) -> None:
        """Người dùng bấm «Tạo ảnh»: chạy việc đó. Việc cũ còn nằm chờ từ lần mở app trước (khi đó không có gì chạy chúng) được
        tạm dừng, không tự chạy hàng loạt gây tốn lượt."""
        with self._lock:
            alive = bool(self._worker_thread and self._worker_thread.is_alive())
        if not alive:
            with self.store.connect() as db:
                old = [r["job_id"] for r in db.execute(
                    "SELECT job_id FROM automation_jobs WHERE state='QUEUED' AND job_id<>?", (job_id,))]
            for stale in old:
                self.state_machine.transition(stale, JobState.PAUSED, detail="Việc cũ từ lần mở app trước, không tự chạy")
        job = self.get_job(job_id)
        if job and job["state"] == JobState.PAUSED.value:
            self.resume_job(job_id)
        elif job and job["state"] not in (JobState.QUEUED.value, JobState.COMPLETED.value, JobState.SUBMISSION_UNKNOWN.value):
            self.retry_job(job_id)  # lần trước dừng vì chưa đăng nhập, mất mạng…: bấm lại là thử lại
        self.start_workers(headless=False)

    def pause_queue(self) -> None:
        self._paused = True

    def resume_queue(self) -> None:
        self._paused = False

    def _worker_loop(self, *, headless: bool = False) -> None:
        while not self._stop_event.is_set():
            if self._paused:
                self._stop_event.wait(0.5)
                continue
            hw = check_hardware_backpressure()
            if hw["throttled"]:
                self.diagnostics.record_event("backpressure", "hardware_throttled", hw, severity="warn", persist_db=False)
                self._stop_event.wait(2.0)
                continue
            with self.store.connect() as db:
                nxt = db.execute(
                    "SELECT job_id FROM automation_jobs WHERE state='QUEUED' ORDER BY priority DESC, created_at ASC LIMIT 1"
                ).fetchone()
            if not nxt:
                self._stop_event.wait(0.5)
                continue
            try:
                self.execute_job(nxt["job_id"], headless=headless)
            except Exception as exc:  # noqa: BLE001
                self.diagnostics.record_event(
                    "worker_error",
                    "execute_job_exception",
                    {"job_id": nxt["job_id"], "error": redact_diagnostic_text(str(exc))},
                    severity="error",
                )

    def shutdown(self) -> None:
        self._stop_event.set()
        if self._worker_thread and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=5.0)
        self.sessions.close_all()
        self.extension_engine.close()
