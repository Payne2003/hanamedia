"""HanaMedia AI Video Editor Service — Persistent Facade for Projects, Library, Unified Commands,
Undo/Redo, Timecode Notes, AI CLI Drafts (with Conflict Detection), Online Assets, and MP4 Export.
"""
from __future__ import annotations

import copy
import io
import json
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from .ai_adapters import (
    EditorAgentAdapter,
    apply_plan_to_draft,
    build_agent_prompt,
    create_default_adapters,
    parse_agent_plan,
)
from .commands import COMMAND_SPECS, CommandError, execute_command
from .exporter import export_timeline_mp4, render_preview_frame_image
from .media_library import import_online_asset, probe_asset, scan_folder_assets, search_online_assets
from .schema import (
    ASPECT_RATIOS,
    EFFECT_PRESETS,
    SCHEMA_VERSION,
    TEXT_TEMPLATES,
    compute_timeline_duration,
    migrate_legacy_v1,
    new_project_state,
)


class VideoEditorService:
    """Thread-safe persistent service backing the rebuilt HanaMedia AI Video Editor."""

    def __init__(
        self,
        data_dir: str | Path,
        *,
        model_home=None,
        adapters: dict[str, EditorAgentAdapter] | None = None,
    ):
        self.data_dir = Path(data_dir).expanduser().resolve()
        self.root = self.data_dir / "editor"
        self.projects_dir = self.root / "projects"
        self.thumbs_dir = self.root / "thumbs"
        self.online_cache_dir = self.root / "online_cache"
        self.exports_dir = self.root / "exports"
        for d in (self.projects_dir, self.thumbs_dir, self.online_cache_dir, self.exports_dir):
            d.mkdir(parents=True, exist_ok=True)

        self._lock = threading.RLock()
        self.model_home = model_home
        self.adapters: dict[str, EditorAgentAdapter] = (
            dict(adapters) if adapters is not None else create_default_adapters(model_home=model_home)
        )
        # In-memory bounded undo/redo stacks keyed by (project_id, draft_id)
        self._undo: dict[tuple[str, str], list[dict[str, Any]]] = {}
        self._redo: dict[tuple[str, str], list[dict[str, Any]]] = {}
        self._max_history = 60

        # Active AI chat runs & export jobs
        self._agent_runs: dict[str, dict[str, Any]] = {}
        self._agent_stops: dict[str, threading.Event] = {}
        self._agent_procs: dict[str, Any] = {}

        self._export_jobs: dict[str, dict[str, Any]] = {}
        self._export_cancels: dict[str, threading.Event] = {}

    # ------------------------------------------------------------------ Persistence & Legacy Migration
    def _project_path(self, project_id: str) -> Path:
        safe = "".join(ch for ch in str(project_id or "") if ch.isalnum() or ch in ("-", "_"))
        if not safe:
            raise ValueError("Mã dự án không hợp lệ.")
        return self.projects_dir / f"{safe}.json"

    def _save_project(self, project: dict[str, Any]) -> dict[str, Any]:
        project["updated_at"] = time.time()
        project["schema"] = SCHEMA_VERSION
        path = self._project_path(project["project_id"])
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(project, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
        return project

    def _load_project(self, project_id: str) -> dict[str, Any]:
        path = self._project_path(project_id)
        if not path.is_file():
            raise KeyError(f"Không tìm thấy dự án editor: {project_id}")
        raw = json.loads(path.read_text(encoding="utf-8"))
        if raw.get("schema") != SCHEMA_VERSION:
            bak = path.with_suffix(".v1.bak")
            if not bak.exists():
                shutil.copyfile(path, bak)
            migrated = migrate_legacy_v1(raw)
            self._save_project(migrated)
            return migrated
        return raw

    def _decorate(self, project: dict[str, Any]) -> dict[str, Any]:
        out = copy.deepcopy(project)
        pid = out["project_id"]
        did = str(out.get("active_draft_id") or "")
        out["duration"] = compute_timeline_duration(out.get("timeline"))
        out["can_undo"] = bool(self._undo.get((pid, did)))
        out["can_redo"] = bool(self._redo.get((pid, did)))
        out["effect_presets"] = list(EFFECT_PRESETS.values())
        out["text_templates"] = list(TEXT_TEMPLATES)
        out["agent_run"] = self.get_agent_run(pid)
        return out

    def capabilities(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA_VERSION,
            "aspect_ratios": list(ASPECT_RATIOS.keys()),
            "commands": list(COMMAND_SPECS.keys()),
            "effect_presets": list(EFFECT_PRESETS.values()),
            "text_templates": list(TEXT_TEMPLATES),
            "agents": self.agent_status(),
        }

    def list_projects(self) -> list[dict[str, Any]]:
        with self._lock:
            items: list[dict[str, Any]] = []
            for p in sorted(self.projects_dir.glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True):
                try:
                    raw = json.loads(p.read_text(encoding="utf-8"))
                    proj = raw if raw.get("schema") == SCHEMA_VERSION else migrate_legacy_v1(raw)
                    items.append({
                        "project_id": proj.get("project_id", p.stem),
                        "name": proj.get("name", p.stem),
                        "aspect_ratio": proj.get("aspect_ratio", "16:9"),
                        "version": int(proj.get("version") or 1),
                        "duration": compute_timeline_duration(proj.get("timeline")),
                        "asset_count": len((proj.get("library") or {}).get("assets") or []),
                        "pending_drafts": sum(1 for d in (proj.get("drafts") or []) if d.get("status") == "pending"),
                        "updated_at": float(proj.get("updated_at") or p.stat().st_mtime),
                    })
                except (OSError, ValueError):
                    continue
            return items

    def create_project(self, name: str = "Dự án dựng video mới", *, aspect_ratio: str = "16:9", fps: float = 30.0) -> dict[str, Any]:
        with self._lock:
            proj = new_project_state(name=name, aspect_ratio=aspect_ratio, fps=fps)
            self._save_project(proj)
            return self._decorate(proj)

    def get_project(self, project_id: str) -> dict[str, Any]:
        with self._lock:
            return self._decorate(self._load_project(project_id))

    def delete_project(self, project_id: str) -> dict[str, Any]:
        with self._lock:
            path = self._project_path(project_id)
            if not path.is_file():
                raise KeyError(f"Không tìm thấy dự án: {project_id}")
            path.unlink()
            return {"ok": True, "deleted": project_id}

    # ------------------------------------------------------------------ Media Library & Online Assets
    def _merge_assets(self, project: dict[str, Any], new_assets: list[dict[str, Any]]) -> list[dict[str, Any]]:
        lib = project.setdefault("library", {"assets": [], "folders": []})
        existing = {str(a.get("path") or "").lower(): a for a in lib.get("assets") or []}
        added: list[dict[str, Any]] = []
        for a in new_assets:
            key = str(a.get("path") or "").lower()
            if key in existing:
                continue
            lib["assets"].append(a)
            existing[key] = a
            added.append(a)
        return added

    def import_files(self, project_id: str, paths: list[str | Path]) -> dict[str, Any]:
        probed: list[dict[str, Any]] = []
        errors: list[str] = []
        for raw in paths or []:
            try:
                probed.append(probe_asset(raw, self.thumbs_dir, source="local", license_name="local"))
            except ValueError as exc:
                errors.append(str(exc))
        with self._lock:
            proj = self._load_project(project_id)
            added = self._merge_assets(proj, probed)
            self._save_project(proj)
            return {"ok": True, "added": added, "errors": errors, "project": self._decorate(proj)}

    def import_folder(self, project_id: str, folder: str | Path, *, recursive: bool = False, role: str = "") -> dict[str, Any]:
        folder_path = str(Path(str(folder or "")).expanduser().resolve())
        assets = scan_folder_assets(folder_path, self.thumbs_dir, recursive=recursive)
        clean_role = str(role or "").strip().lower()
        if clean_role in ("video", "voiceover", "music"):
            for a in assets:
                a["role"] = clean_role
        with self._lock:
            proj = self._load_project(project_id)
            added = self._merge_assets(proj, assets)
            if clean_role in ("video", "voiceover", "music"):
                # Also tag already-merged assets coming from this folder
                for a in proj["library"].get("assets") or []:
                    if str(a.get("path") or "").startswith(folder_path):
                        a["role"] = clean_role
                proj["library"].setdefault("role_folders", {})[clean_role] = folder_path
            folders = proj["library"].setdefault("folders", [])
            if folder_path not in folders:
                folders.append(folder_path)
            self._save_project(proj)
            return {"ok": True, "folder": folder_path, "role": clean_role, "scanned": len(assets), "added": added, "project": self._decorate(proj)}

    def search_online(self, query: str, *, provider: str = "wikimedia", kind: str = "all", limit: int = 12) -> dict[str, Any]:
        return search_online_assets(query, provider=provider, kind=kind, limit=limit)

    def import_online(self, project_id: str, item: dict[str, Any]) -> dict[str, Any]:
        imported = import_online_asset(item, self.online_cache_dir, self.thumbs_dir)
        with self._lock:
            proj = self._load_project(project_id)
            if imported.get("kind") == "effect_preset":
                return {"ok": True, "imported": imported, "project": self._decorate(proj)}
            added = self._merge_assets(proj, [imported])
            self._save_project(proj)
            return {"ok": True, "imported": imported, "added": added, "project": self._decorate(proj)}

    # ------------------------------------------------------------------ Unified Command Execution + Undo/Redo
    def _target_for_edit(self, proj: dict[str, Any], draft_id: str) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any] | None]:
        if draft_id:
            draft = next((d for d in (proj.get("drafts") or []) if d.get("draft_id") == draft_id), None)
            if not draft:
                raise KeyError(f"Không tìm thấy bản nháp: {draft_id}")
            if draft.get("status") not in ("pending", "conflict"):
                raise CommandError("Bản nháp này đã kết thúc (đã duyệt hoặc đã bỏ), không thể chỉnh sửa tiếp.")
            return draft["timeline"], draft, draft
        return proj["timeline"], proj, None

    def _push_undo(self, project_id: str, draft_id: str, timeline: dict[str, Any], aspect_ratio: str) -> None:
        key = (project_id, draft_id)
        stack = self._undo.setdefault(key, [])
        stack.append({"timeline": copy.deepcopy(timeline), "aspect_ratio": aspect_ratio})
        if len(stack) > self._max_history:
            del stack[0]
        self._redo[key] = []

    def execute(
        self,
        project_id: str,
        cmd_type: str,
        params: dict[str, Any] | None = None,
        *,
        draft_id: str = "",
    ) -> dict[str, Any]:
        with self._lock:
            proj = self._load_project(project_id)
            tl, meta_holder, draft_obj = self._target_for_edit(proj, str(draft_id or ""))
            snapshot_tl = copy.deepcopy(tl)
            snapshot_ar = str(meta_holder.get("aspect_ratio") or proj.get("aspect_ratio") or "16:9")

            res = execute_command(
                tl,
                cmd_type,
                params,
                library=proj.get("library"),
                meta=meta_holder,
                notes=proj.get("notes"),
            )
            if res.get("mutated"):
                self._push_undo(project_id, str(draft_id or ""), snapshot_tl, snapshot_ar)
                if draft_obj is not None:
                    draft_obj["duration"] = compute_timeline_duration(tl)
                else:
                    proj["version"] = int(proj.get("version") or 1) + 1
                self._save_project(proj)
            return {"ok": True, "result": res, "project": self._decorate(proj)}

    def undo(self, project_id: str, *, draft_id: str = "") -> dict[str, Any]:
        with self._lock:
            proj = self._load_project(project_id)
            did = str(draft_id or "")
            key = (project_id, did)
            stack = self._undo.get(key) or []
            if not stack:
                raise CommandError("Không còn thao tác nào để hoàn tác (Undo).")
            tl, meta_holder, draft_obj = self._target_for_edit(proj, did)
            self._redo.setdefault(key, []).append({
                "timeline": copy.deepcopy(tl),
                "aspect_ratio": str(meta_holder.get("aspect_ratio") or "16:9"),
            })
            prev = stack.pop()
            if draft_obj is not None:
                draft_obj["timeline"] = prev["timeline"]
                draft_obj["aspect_ratio"] = prev["aspect_ratio"]
                draft_obj["duration"] = compute_timeline_duration(prev["timeline"])
            else:
                proj["timeline"] = prev["timeline"]
                proj["aspect_ratio"] = prev["aspect_ratio"]
                proj["version"] = int(proj.get("version") or 1) + 1
            self._save_project(proj)
            return {"ok": True, "project": self._decorate(proj)}

    def redo(self, project_id: str, *, draft_id: str = "") -> dict[str, Any]:
        with self._lock:
            proj = self._load_project(project_id)
            did = str(draft_id or "")
            key = (project_id, did)
            stack = self._redo.get(key) or []
            if not stack:
                raise CommandError("Không còn thao tác nào để làm lại (Redo).")
            tl, meta_holder, draft_obj = self._target_for_edit(proj, did)
            self._undo.setdefault(key, []).append({
                "timeline": copy.deepcopy(tl),
                "aspect_ratio": str(meta_holder.get("aspect_ratio") or "16:9"),
            })
            nxt = stack.pop()
            if draft_obj is not None:
                draft_obj["timeline"] = nxt["timeline"]
                draft_obj["aspect_ratio"] = nxt["aspect_ratio"]
                draft_obj["duration"] = compute_timeline_duration(nxt["timeline"])
            else:
                proj["timeline"] = nxt["timeline"]
                proj["aspect_ratio"] = nxt["aspect_ratio"]
                proj["version"] = int(proj.get("version") or 1) + 1
            self._save_project(proj)
            return {"ok": True, "project": self._decorate(proj)}

    # ------------------------------------------------------------------ Timecode Notes
    def add_note(self, project_id: str, timecode: float, text: str, *, draft_id: str = "", author: str = "user") -> dict[str, Any]:
        with self._lock:
            proj = self._load_project(project_id)
            res = execute_command(
                proj["timeline"],
                "add_note",
                {"timecode": timecode, "text": text, "draft_id": draft_id, "author": author},
                notes=proj["notes"],
            )
            self._save_project(proj)
            return {"ok": True, "note": res["note"], "project": self._decorate(proj)}

    def toggle_note(self, project_id: str, note_id: str, resolved: bool) -> dict[str, Any]:
        with self._lock:
            proj = self._load_project(project_id)
            for n in proj.get("notes") or []:
                if n.get("note_id") == note_id:
                    n["resolved"] = bool(resolved)
                    self._save_project(proj)
                    return {"ok": True, "note": n, "project": self._decorate(proj)}
            raise KeyError(f"Không tìm thấy ghi chú: {note_id}")

    def delete_note(self, project_id: str, note_id: str) -> dict[str, Any]:
        with self._lock:
            proj = self._load_project(project_id)
            before = len(proj.get("notes") or [])
            proj["notes"] = [n for n in (proj.get("notes") or []) if n.get("note_id") != note_id]
            if len(proj["notes"]) == before:
                raise KeyError(f"Không tìm thấy ghi chú: {note_id}")
            self._save_project(proj)
            return {"ok": True, "project": self._decorate(proj)}

    # ------------------------------------------------------------------ AI CLI Chat, Drafts & Conflict Detection
    def agent_status(self) -> dict[str, dict[str, Any]]:
        return {aid: adapter.status() for aid, adapter in self.adapters.items()}

    def get_agent_run(self, project_id: str) -> dict[str, Any]:
        with self._lock:
            r = self._agent_runs.get(project_id)
            return copy.deepcopy(r) if r else {"status": "idle", "agent": "", "steps": [], "progress": 0, "error": ""}

    def stop_agent_chat(self, project_id: str) -> dict[str, Any]:
        with self._lock:
            ev = self._agent_stops.get(project_id)
            if ev is not None:
                ev.set()
            proc = self._agent_procs.get(project_id)
            if proc is not None:
                try:
                    proc.terminate()
                except OSError:
                    pass
            run = self._agent_runs.get(project_id)
            if run and run.get("status") == "running":
                run["status"] = "stopping"
        return self.get_agent_run(project_id)

    def start_agent_chat(
        self,
        project_id: str,
        agent_id: str,
        message: str,
        *,
        model: str = "",
        attachments: list[str] | None = None,
        background: bool = True,
    ) -> dict[str, Any]:
        aid = str(agent_id or "claude").strip().lower()
        if aid not in self.adapters:
            raise ValueError(f"Agent không được hỗ trợ: '{aid}'. Chọn 'claude', 'codex' hoặc 'gemini'.")
        msg = str(message or "").strip()
        raw_files = [str(p).strip() for p in (attachments or []) if str(p or "").strip()]
        if not msg and not raw_files:
            raise ValueError("Hãy nhập yêu cầu hoặc đính kèm tệp cho AI.")
        if not msg and raw_files:
            msg = "Hãy sử dụng các tệp đính kèm để dựng bản nháp phù hợp."
        chosen_model = str(model or "").strip()
        adapter = self.adapters[aid]

        # Pre-process attachments outside the project lock (probing media / reading small text files)
        from .media_library import classify_media_path

        text_exts = {".txt", ".md", ".srt", ".vtt", ".json", ".csv", ".yaml", ".yml"}
        probed_media: list[dict[str, Any]] = []
        attached_texts: list[dict[str, str]] = []
        att_meta: list[dict[str, Any]] = []

        for raw_p in raw_files[:12]:
            fp = Path(raw_p).expanduser()
            if not fp.is_file():
                continue
            resolved = fp.resolve()
            mkind = classify_media_path(resolved)
            if mkind:
                try:
                    asset = probe_asset(resolved, self.thumbs_dir, source="chat_attachment", license_name="local")
                    probed_media.append(asset)
                    att_meta.append({
                        "name": resolved.name,
                        "kind": mkind,
                        "path": str(resolved),
                        "asset_id": asset["asset_id"],
                    })
                except ValueError:
                    continue
            elif resolved.suffix.lower() in text_exts:
                try:
                    content = resolved.read_text(encoding="utf-8", errors="replace")[:16000]
                    attached_texts.append({"name": resolved.name, "content": content})
                    att_meta.append({
                        "name": resolved.name,
                        "kind": "document",
                        "path": str(resolved),
                        "asset_id": "",
                    })
                except OSError:
                    continue
            else:
                att_meta.append({
                    "name": resolved.name,
                    "kind": "file",
                    "path": str(resolved),
                    "asset_id": "",
                })

        with self._lock:
            cur_run = self._agent_runs.get(project_id)
            if cur_run and cur_run.get("status") == "running":
                raise ValueError("AI đang xử lý yêu cầu trước đó — hãy đợi xong hoặc bấm Dừng.")
            proj = self._load_project(project_id)
            # Merge any attached media into the project library so the AI can reference their asset_id
            attached_media_brief: list[dict[str, Any]] = []
            if probed_media:
                self._merge_assets(proj, probed_media)
                by_path = {str(Path(a.get("path", "")).resolve()): a for a in (proj["library"].get("assets") or []) if a.get("path")}
                for item in att_meta:
                    if item["kind"] in ("video", "audio", "image"):
                        real_asset = by_path.get(item["path"])
                        if real_asset:
                            item["asset_id"] = real_asset["asset_id"]
                            attached_media_brief.append({
                                "asset_id": real_asset["asset_id"],
                                "kind": real_asset["kind"],
                                "name": real_asset["name"],
                                "duration": real_asset.get("duration", 0.0),
                            })

            # Determine base timeline (continue refining active pending draft or start from main timeline)
            active_did = str(proj.get("active_draft_id") or "")
            active_draft = next((d for d in (proj.get("drafts") or []) if d.get("draft_id") == active_did and d.get("status") == "pending"), None)
            base_tl = copy.deepcopy(active_draft["timeline"]) if active_draft else copy.deepcopy(proj["timeline"])
            base_ar = str(active_draft["aspect_ratio"]) if active_draft else str(proj.get("aspect_ratio") or "16:9")
            base_ver = int(active_draft["base_version"]) if active_draft else int(proj.get("version") or 1)

            proj["chat"].append({
                "msg_id": f"msg_{uuid.uuid4().hex[:8]}",
                "role": "user",
                "agent": aid,
                "model": chosen_model,
                "text": msg,
                "attachments": att_meta,
                "draft_id": active_did,
                "highlights": [],
                "steps": [],
                "created_at": time.time(),
            })
            self._save_project(proj)

            stop_ev = threading.Event()
            self._agent_stops[project_id] = stop_ev
            self._agent_runs[project_id] = {
                "status": "running",
                "agent": aid,
                "agent_name": adapter.display_name,
                "model": chosen_model,
                "progress": 10,
                "steps": ["Đang đọc thư viện tài nguyên, tệp đính kèm, ghi chú và timeline hiện tại…"],
                "draft_id": "",
                "error": "",
                "started_at": time.time(),
            }
            proj_snapshot = copy.deepcopy(proj)

        def _worker() -> None:
            def _step(pct: int, text: str) -> None:
                with self._lock:
                    r = self._agent_runs.get(project_id)
                    if r:
                        r["progress"] = pct
                        r["steps"].append(text)

            try:
                from .style_analyzer import analyze_project_media_for_ai

                analysis_dir = self.root / "cache" / "analysis"
                _step(15, "Đang phân tích khung hình, nhịp cắt, màu sắc & khoảng lặng âm thanh từ video…")
                media_analysis, sheet_paths = analyze_project_media_for_ai(
                    proj_snapshot,
                    base_tl,
                    attached_media_brief,
                    analysis_dir,
                    max_videos=5,
                )
                prompt = build_agent_prompt(
                    proj_snapshot,
                    msg,
                    base_timeline=base_tl,
                    attached_media=attached_media_brief,
                    attached_texts=attached_texts,
                    media_analysis=media_analysis,
                )
                model_tag = f" ({chosen_model})" if chosen_model else ""
                vision_note = f" + {len(sheet_paths)} tờ ảnh khung hình" if sheet_paths else ""
                _step(35, f"Đang gửi hồ sơ style{vision_note} sang {adapter.display_name}{model_tag} CLI (chỉ đọc)…")
                cli_res = adapter.invoke(
                    prompt,
                    cwd=self.root,
                    model_override=chosen_model,
                    image_paths=sheet_paths,
                    extra_dirs=[str(analysis_dir.resolve())] if sheet_paths else [],
                    stop_event=stop_ev,
                    on_process=lambda p: self._agent_procs.__setitem__(project_id, p),
                )
                used_model = str(cli_res.get("model") or chosen_model or aid)
                _step(70, "Đang kiểm tra và áp dụng các lệnh dựng lên bản nháp có phiên bản…")
                plan = parse_agent_plan(cli_res.get("stdout", ""))

                with self._lock:
                    fresh = self._load_project(project_id)
                    draft = apply_plan_to_draft(
                        fresh,
                        plan,
                        agent_id=aid,
                        instruction=msg,
                        base_timeline=base_tl,
                        base_aspect_ratio=base_ar,
                        base_version=base_ver,
                        model_used=used_model,
                    )
                    fresh["drafts"].append(draft)
                    fresh["active_draft_id"] = draft["draft_id"]
                    fresh["chat"].append({
                        "msg_id": f"msg_{uuid.uuid4().hex[:8]}",
                        "role": "assistant",
                        "agent": aid,
                        "model": used_model,
                        "text": draft["summary"],
                        "draft_id": draft["draft_id"],
                        "highlights": draft["highlights"],
                        "steps": [f"{c['type']} ({len(c.get('params') or {})} tham số)" for c in draft["commands_applied"]],
                        "rejected": draft["commands_rejected"],
                        "created_at": time.time(),
                    })
                    self._save_project(fresh)
                    self._agent_runs[project_id].update({
                        "status": "completed",
                        "progress": 100,
                        "model": used_model,
                        "draft_id": draft["draft_id"],
                        "finished_at": time.time(),
                    })
                    self._agent_runs[project_id]["steps"].append(
                        f"Đã tạo Bản nháp v{draft['version_num']} ({len(draft['commands_applied'])} lệnh thành công, "
                        f"{len(draft['commands_rejected'])} lệnh bị chặn). Chờ bạn xem và duyệt."
                    )
            except Exception as exc:
                err_txt = str(exc)
                with self._lock:
                    status_val = "stopped" if stop_ev.is_set() else "error"
                    self._agent_runs[project_id].update({
                        "status": status_val,
                        "error": err_txt,
                        "finished_at": time.time(),
                    })
                    self._agent_runs[project_id]["steps"].append(f"Kết thúc ({status_val}): {err_txt}")
                    try:
                        fresh = self._load_project(project_id)
                        fresh["chat"].append({
                            "msg_id": f"msg_{uuid.uuid4().hex[:8]}",
                            "role": "system",
                            "agent": aid,
                            "model": chosen_model,
                            "text": err_txt,
                            "draft_id": "",
                            "highlights": [],
                            "steps": [],
                            "created_at": time.time(),
                        })
                        self._save_project(fresh)
                    except Exception:
                        pass

        if background:
            threading.Thread(target=_worker, name=f"editor-ai-{project_id}", daemon=True).start()
        else:
            _worker()
        return {"ok": True, "run": self.get_agent_run(project_id), "project": self.get_project(project_id)}

    def select_draft(self, project_id: str, draft_id: str = "") -> dict[str, Any]:
        with self._lock:
            proj = self._load_project(project_id)
            did = str(draft_id or "")
            if did and not any(d.get("draft_id") == did for d in (proj.get("drafts") or [])):
                raise KeyError(f"Không tìm thấy bản nháp: {did}")
            proj["active_draft_id"] = did
            self._save_project(proj)
            return {"ok": True, "project": self._decorate(proj)}

    def approve_draft(self, project_id: str, draft_id: str, *, force: bool = False) -> dict[str, Any]:
        """Approve a versioned AI draft onto the main timeline, detecting conflicts if main changed since AI started."""
        with self._lock:
            proj = self._load_project(project_id)
            draft = next((d for d in (proj.get("drafts") or []) if d.get("draft_id") == draft_id), None)
            if not draft:
                raise KeyError(f"Không tìm thấy bản nháp: {draft_id}")
            if draft.get("status") == "approved":
                return {"ok": True, "conflict": False, "project": self._decorate(proj)}

            cur_ver = int(proj.get("version") or 1)
            base_ver = int(draft.get("base_version") or 1)
            if cur_ver != base_ver and not force:
                draft["status"] = "conflict"
                self._save_project(proj)
                return {
                    "ok": False,
                    "conflict": True,
                    "base_version": base_ver,
                    "current_version": cur_ver,
                    "error": (
                        f"Xung đột phiên bản: Timeline chính đã thay đổi từ v{base_ver} lên v{cur_ver} "
                        "sau khi AI bắt đầu tạo bản nháp. Chọn 'Vẫn áp dụng' nếu muốn ghi đè, hoặc bỏ bản nháp / nhờ AI dựng lại."
                    ),
                    "project": self._decorate(proj),
                }

            self._push_undo(project_id, "", proj["timeline"], str(proj.get("aspect_ratio") or "16:9"))
            proj["timeline"] = copy.deepcopy(draft["timeline"])
            proj["aspect_ratio"] = str(draft.get("aspect_ratio") or proj.get("aspect_ratio") or "16:9")
            proj["version"] = cur_ver + 1
            draft["status"] = "approved"
            draft["approved_at"] = time.time()
            proj["active_draft_id"] = ""
            proj["chat"].append({
                "msg_id": f"msg_{uuid.uuid4().hex[:8]}",
                "role": "system",
                "agent": draft.get("agent", ""),
                "text": f"✓ Đã duyệt và áp dụng Bản nháp v{draft['version_num']} vào timeline chính (v{proj['version']}).",
                "draft_id": draft_id,
                "highlights": [],
                "steps": [],
                "created_at": time.time(),
            })
            self._save_project(proj)
            return {"ok": True, "conflict": False, "project": self._decorate(proj)}

    def discard_draft(self, project_id: str, draft_id: str) -> dict[str, Any]:
        with self._lock:
            proj = self._load_project(project_id)
            draft = next((d for d in (proj.get("drafts") or []) if d.get("draft_id") == draft_id), None)
            if not draft:
                raise KeyError(f"Không tìm thấy bản nháp: {draft_id}")
            draft["status"] = "discarded"
            if proj.get("active_draft_id") == draft_id:
                proj["active_draft_id"] = ""
            self._save_project(proj)
            return {"ok": True, "project": self._decorate(proj)}

    # ------------------------------------------------------------------ Preview & Export MP4
    def preview_frame_bytes(
        self,
        project_id: str,
        timecode: float,
        *,
        draft_id: str = "",
        include_text: bool = False,
        max_height: int = 420,
    ) -> bytes:
        with self._lock:
            proj = self._load_project(project_id)
        tl = proj["timeline"]
        ar = proj.get("aspect_ratio", "16:9")
        if draft_id:
            d = next((x for x in (proj.get("drafts") or []) if x.get("draft_id") == draft_id), None)
            if d:
                tl = d["timeline"]
                ar = d.get("aspect_ratio", ar)
        img = render_preview_frame_image(
            proj, timecode, timeline=tl, aspect_ratio=ar, max_height=max_height, include_text=include_text
        )
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=85)
        return buf.getvalue()

    def start_export(
        self,
        project_id: str,
        *,
        output_path: str = "",
        draft_id: str = "",
        resolution: str = "720p",
        fps: float | None = None,
        background: bool = True,
    ) -> dict[str, Any]:
        with self._lock:
            proj = self._load_project(project_id)
            tl = proj["timeline"]
            ar = proj.get("aspect_ratio", "16:9")
            if draft_id:
                d = next((x for x in (proj.get("drafts") or []) if x.get("draft_id") == draft_id), None)
                if not d:
                    raise KeyError(f"Không tìm thấy bản nháp: {draft_id}")
                tl = d["timeline"]
                ar = d.get("aspect_ratio", ar)

            if output_path:
                out_file = Path(output_path).expanduser().resolve()
            else:
                safe_name = "".join(ch if (ch.isalnum() or ch in ("-", "_")) else "_" for ch in str(proj["name"]))[:40] or project_id
                out_file = self.exports_dir / f"{safe_name}_{time.strftime('%Y%m%d_%H%M%S')}.mp4"

            job_id = f"exp_{uuid.uuid4().hex[:10]}"
            cancel_ev = threading.Event()
            self._export_cancels[job_id] = cancel_ev
            job = {
                "job_id": job_id,
                "project_id": project_id,
                "status": "running",
                "progress": 0,
                "message": "Đang khởi tạo tiến trình xuất MP4…",
                "output_path": str(out_file),
                "result": None,
                "error": "",
                "started_at": time.time(),
            }
            self._export_jobs[job_id] = job
            proj_copy = copy.deepcopy(proj)
            tl_copy = copy.deepcopy(tl)

        def _run() -> None:
            def _prog(pct: int, msg: str) -> None:
                with self._lock:
                    self._export_jobs[job_id]["progress"] = pct
                    self._export_jobs[job_id]["message"] = msg

            try:
                res = export_timeline_mp4(
                    proj_copy,
                    out_file,
                    timeline=tl_copy,
                    aspect_ratio=ar,
                    resolution=resolution,
                    fps=fps,
                    cancel_event=cancel_ev,
                    progress_cb=_prog,
                )
                with self._lock:
                    self._export_jobs[job_id].update({
                        "status": "completed",
                        "progress": 100,
                        "message": f"Xuất xong: {res['path']}",
                        "result": res,
                        "finished_at": time.time(),
                    })
                    fresh = self._load_project(project_id)
                    fresh["last_export"] = res
                    self._save_project(fresh)
            except Exception as exc:
                with self._lock:
                    self._export_jobs[job_id].update({
                        "status": "cancelled" if cancel_ev.is_set() else "failed",
                        "error": str(exc),
                        "message": str(exc),
                        "finished_at": time.time(),
                    })

        if background:
            threading.Thread(target=_run, name=f"editor-export-{job_id}", daemon=True).start()
        else:
            _run()
        return self.get_export_job(job_id)

    def get_export_job(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._export_jobs.get(job_id)
            if not job:
                raise KeyError(f"Không tìm thấy tác vụ xuất video: {job_id}")
            return copy.deepcopy(job)

    def cancel_export(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            ev = self._export_cancels.get(job_id)
            if ev is not None:
                ev.set()
            return self.get_export_job(job_id)
