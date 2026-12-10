"""Persistent AI Video Editor Service — Project Lifecycle, Analysis, EDL, Timeline, Render Queue & QC."""
from __future__ import annotations

import copy
import json
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from .. import video_tools
from .agent import AgentEditRunner
from .alignment import align_script_and_voice
from .edl import EDITING_MODES, TRIM_PRESETS, generate_edl
from .inputs import scan_editor_inputs
from .matching import DEFAULT_MATCH_WEIGHTS, match_videos_to_scenes
from .music_analysis import MusicAnalysisService
from .ops import PROJECT_OPS, OpError, apply_ops, validate_ops
from .qc import run_video_qc
from .render import detect_available_encoders, render_timeline_video
from .timeline import MultitrackTimeline
from .video_assets import VideoAssetCatalogService
from .voice_analysis import VoiceAnalysisService


class VideoEditorService:
    """High-level facade coordinating AI Video Editor projects, caches, background renders, and QC."""

    def __init__(self, data_dir: str | Path, *, model_home=None):
        self.root = Path(data_dir).expanduser().resolve() / "editor"
        self.projects_dir = self.root / "projects"
        self.cache_dir = self.root / "cache"
        self.projects_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

        self.voice_service = VoiceAnalysisService(self.cache_dir)
        self.music_service = MusicAnalysisService(self.cache_dir)
        self.video_service = VideoAssetCatalogService(self.cache_dir)

        self._lock = threading.RLock()
        self._timelines: dict[str, MultitrackTimeline] = {}
        self._render_jobs: dict[str, dict[str, Any]] = {}
        self._cancel_events: dict[str, threading.Event] = {}
        self.model_home = model_home  # thư mục HanaMedia chứa cấu hình model cho Claude / Codex (tùy chọn)
        self.agent = AgentEditRunner(self, self.root / "agent")

    def _project_path(self, project_id: str) -> Path:
        safe = "".join(ch for ch in str(project_id) if ch.isalnum() or ch in ("-", "_"))
        if not safe:
            raise ValueError("Mã dự án không hợp lệ.")
        return self.projects_dir / f"{safe}.json"

    def _save_project(self, project: dict[str, Any]) -> dict[str, Any]:
        project["updated_at"] = time.time()
        path = self._project_path(project["project_id"])
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(project, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
        return project

    def list_projects(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for path in sorted(self.projects_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                out.append({
                    "project_id": data.get("project_id", path.stem),
                    "name": data.get("name", path.stem),
                    "status": data.get("status", "draft"),
                    "mode": data.get("mode", "documentary"),
                    "updated_at": data.get("updated_at", 0),
                    "scene_count": len(((data.get("inputs") or {}).get("script") or {}).get("scenes") or []),
                    "video_count": len((data.get("inputs") or {}).get("videos") or []),
                    "voice_count": len((data.get("inputs") or {}).get("voiceovers") or []),
                    "music_count": len((data.get("inputs") or {}).get("music") or []),
                    "last_output": data.get("last_output", ""),
                })
            except (OSError, ValueError):
                continue
        return out

    def get_project(self, project_id: str) -> dict[str, Any]:
        path = self._project_path(project_id)
        if not path.is_file():
            raise KeyError(f"Không tìm thấy dự án editor: {project_id}")
        return json.loads(path.read_text(encoding="utf-8"))

    def create_project(self, name: str, config: dict[str, Any] | None = None) -> dict[str, Any]:
        pid = f"ed_{uuid.uuid4().hex[:10]}"
        cfg = dict(config or {})
        project = {
            "project_id": pid,
            "name": str(name or "Dự án dựng video AI").strip(),
            "status": "draft",
            "mode": cfg.get("mode") if cfg.get("mode") in EDITING_MODES else "documentary",
            "trim_preset": cfg.get("trim_preset") if cfg.get("trim_preset") in TRIM_PRESETS else "custom",
            "config": cfg,
            "inputs": None,
            "voice_report": None,
            "music_report": None,
            "video_catalog": None,
            "alignment_report": None,
            "match_report": None,
            "edl": None,
            "timeline": None,
            "last_render": None,
            "last_qc": None,
            "last_output": "",
            "created_at": time.time(),
            "updated_at": time.time(),
        }
        return self._save_project(project)

    def scan_and_analyze(
        self,
        project_id: str,
        config: dict[str, Any] | None = None,
        *,
        use_asr: bool = True,
        language: str | None = None,
        device: str = "cpu",
        detect_shots: bool = True,
    ) -> dict[str, Any]:
        with self._lock:
            project = self.get_project(project_id)
            if config:
                project["config"].update(config)
            cfg = project["config"]
            inputs = scan_editor_inputs(cfg)
            project["inputs"] = inputs

            voice_report = (
                self.voice_service.analyze_folder(cfg["voiceover_folder"], language=language, device=device, use_asr=use_asr)
                if cfg.get("voiceover_folder")
                else {"files": [], "file_count": 0, "total_duration": 0.0}
            )
            music_report = (
                self.music_service.analyze_folder(cfg["music_folder"])
                if cfg.get("music_folder")
                else {"tracks": [], "track_count": 0}
            )
            video_catalog = (
                self.video_service.catalog_folder(cfg["video_folder"], detect_shots=detect_shots, descriptions=cfg.get("video_descriptions"))
                if cfg.get("video_folder")
                else {"clips": [], "clip_count": 0, "usable_count": 0}
            )
            alignment = align_script_and_voice(
                inputs["script"],
                voice_report,
                manual_overrides=cfg.get("manual_alignment_overrides"),
            )
            project["voice_report"] = voice_report
            project["music_report"] = music_report
            project["video_catalog"] = video_catalog
            project["alignment_report"] = alignment
            project["status"] = "analyzed"
            return self._save_project(project)

    def build_plan(
        self,
        project_id: str,
        *,
        mode: str | None = None,
        trim_preset: str | None = None,
        weights: dict[str, float] | None = None,
        allow_transitions: bool = False,
        allow_freeze_frame: bool = False,
        allow_speed_adjust: bool = False,
        lock_timeline_duration: bool = False,
        target_project_duration: float | None = None,
        original_audio_mode: str = "mute",
        ducking_db: float = -12.0,
        music_gain_db: float = -16.0,
        allow_reuse: bool = False,
        character_refs: list[str] | None = None,
    ) -> dict[str, Any]:
        """Run Smart Video Matching + Editing Agent EDL + Multitrack Timeline generation."""
        with self._lock:
            project = self.get_project(project_id)
            alignment = project.get("alignment_report") or {}
            video_catalog = project.get("video_catalog") or {}
            music_report = project.get("music_report") or {}
            tracks = list(music_report.get("tracks") or [])
            primary_track = tracks[0] if tracks else None

            match_report = match_videos_to_scenes(
                alignment.get("alignments") or [],
                video_catalog,
                weights=weights,
                music_track=primary_track,
                character_refs=character_refs,
                allow_reuse=allow_reuse,
            )
            chosen_mode = mode or project.get("mode") or "documentary"
            chosen_preset = trim_preset or project.get("trim_preset") or "custom"
            edl = generate_edl(
                alignments=alignment.get("alignments") or [],
                match_report=match_report,
                music_report=music_report,
                mode=chosen_mode,
                trim_preset=chosen_preset,
                allow_transitions=allow_transitions,
                allow_freeze_frame=allow_freeze_frame,
                allow_speed_adjust=allow_speed_adjust,
                lock_timeline_duration=lock_timeline_duration,
                target_project_duration=target_project_duration,
                original_audio_mode=original_audio_mode,
                ducking_db=ducking_db,
                music_gain_db=music_gain_db,
            )
            sfx_files = ((project.get("inputs") or {}).get("sfx") or [])
            ordinals = {a["scene_id"]: a.get("ordinal") for a in alignment.get("alignments") or []}
            tl = MultitrackTimeline.from_edl(edl, name=project["name"], sfx_files=sfx_files, scene_ordinals=ordinals)
            self._timelines[project_id] = tl
            project["mode"] = edl["mode"]
            project["trim_preset"] = edl["trim_preset"]
            project["match_report"] = match_report
            project["edl"] = edl
            project["timeline"] = copy.deepcopy(tl.state)
            project["status"] = "planned"
            return self._save_project(project)

    def _get_timeline(self, project_id: str) -> MultitrackTimeline:
        if project_id in self._timelines:
            return self._timelines[project_id]
        project = self.get_project(project_id)
        if not project.get("timeline"):
            raise ValueError("Dự án chưa có timeline — hãy chạy lập kế hoạch dựng (build_plan) trước.")
        tl = MultitrackTimeline(project["timeline"])
        self._timelines[project_id] = tl
        return tl

    def edit_timeline(self, project_id: str, action: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """Apply manual user edits (trim, split, replace, reorder, delete, track control, undo, redo)."""
        body = payload or {}
        with self._lock:
            tl = self._get_timeline(project_id)
            if action == "trim":
                tl.trim_clip(body["clip_id"], source_in=body.get("source_in"), source_out=body.get("source_out"))
            elif action == "split":
                tl.split_clip(body["clip_id"], float(body["split_offset_sec"]))
            elif action == "replace":
                tl.replace_clip(body["clip_id"], body["new_source"], source_in=float(body.get("source_in", 0.0)), source_out=body.get("source_out"))
            elif action == "reorder":
                tl.reorder_clip(body["track_id"], body["clip_id"], int(body["new_index"]))
            elif action == "delete":
                tl.ripple_delete(body["clip_id"])
            elif action == "track_control":
                tl.set_track_control(body["track_id"], muted=body.get("muted"), solo=body.get("solo"), volume_db=body.get("volume_db"))
            elif action in ("move_scene", "delete_scene", "speed", "freeze", "transition", "gain", "add_audio"):
                return self.apply_ops(project_id, [{**body, "op": action}], source="ui")
            elif action == "undo":
                tl.undo()
            elif action == "redo":
                tl.redo()
            else:
                raise ValueError(f"Thao tác timeline không hỗ trợ: {action}")
            project = self.get_project(project_id)
            project["timeline"] = copy.deepcopy(tl.state)
            return self._save_project(project)

    # ---- bộ thao tác JSON (giao diện, API, Agent CLI) ----
    @staticmethod
    def _media_duration(path: Path) -> float:
        res = video_tools.run([video_tools.ffmpeg(), "-hide_banner", "-i", str(path)], timeout=30)
        import re as _re

        m = _re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", res.stderr or "")
        return int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else 0.0

    def resolve_media(self, project: dict[str, Any], ref: str, exts: frozenset[str]) -> tuple[str, float]:
        """Tên file trong kho dự án (video_catalog, thoại, nhạc, SFX) hoặc đường dẫn đầy đủ → (đường dẫn, thời lượng)."""
        ref = str(ref or "").strip()
        if not ref:
            raise OpError("Thiếu file nguồn.")
        known: list[tuple[str, float]] = []
        for c in (project.get("video_catalog") or {}).get("clips") or []:
            if not c.get("corrupted"):
                known.append((str(c.get("path")), float(c.get("duration") or 0.0)))
        for t in (project.get("music_report") or {}).get("tracks") or []:
            known.append((str(t.get("path")), float(t.get("duration") or 0.0)))
        for f in (project.get("voice_report") or {}).get("files") or []:
            known.append((str(f.get("path")), float(f.get("duration") or 0.0)))
        inputs = project.get("inputs") or {}
        for key in ("sfx", "videos", "voiceovers", "music"):
            for f in inputs.get(key) or []:
                known.append((str(f.get("path")), 0.0))
        low = ref.lower()
        for path, dur in known:
            pp = Path(path)
            if pp.suffix.lower() in exts and low in (path.lower(), pp.name.lower(), pp.stem.lower()):
                if not pp.is_file():
                    raise OpError(f"File {pp.name} không còn trên máy.")
                return str(pp.resolve()), dur or self._media_duration(pp)
        cand = Path(ref).expanduser()
        if cand.is_absolute() and cand.is_file():
            if cand.suffix.lower() not in exts:
                raise OpError(f"{cand.name}: định dạng không phù hợp cho track này.")
            return str(cand.resolve()), self._media_duration(cand)
        raise OpError(f"Không tìm thấy file «{ref}» trong kho dự án (dùng tên file trong video_catalog hoặc đường dẫn đầy đủ).")

    def apply_ops(self, project_id: str, ops: Any, *, source: str = "api", summary: str = "") -> dict[str, Any]:
        """Áp lô thao tác JSON (xem runner/editor/ops.py). Tất cả hoặc không; 1 bước Undo; ghi lịch sử sửa."""
        checked = validate_ops(ops)
        with self._lock:
            backup = self.get_project(project_id)
            cached = self._timelines.get(project_id)
            try:
                return self._apply_checked(project_id, checked, source=source, summary=summary)
            except Exception:
                # lập lại kế hoạch đã ghi mà thao tác sau lỗi → trả dự án về nguyên trạng (tất cả hoặc không)
                self._save_project(backup)
                if cached is not None:
                    self._timelines[project_id] = cached
                else:
                    self._timelines.pop(project_id, None)
                raise

    def _apply_checked(self, project_id: str, checked: list[dict[str, Any]], *, source: str, summary: str) -> dict[str, Any]:
        project = self.get_project(project_id)
        first = checked[0]
        if first["op"] in PROJECT_OPS:
            allowed = PROJECT_OPS[first["op"]]["optional"]
            opts = {k: first[k] for k in allowed if k in first}
            for key in ("ducking_db", "music_gain_db"):
                if key in opts:
                    opts[key] = float(opts[key])
            if "character_refs" in opts and not isinstance(opts["character_refs"], list):
                raise OpError("character_refs phải là danh sách tên.")
            self.build_plan(project_id, **opts)
            project = self.get_project(project_id)
        done = ["Lập lại kế hoạch dựng"] if first["op"] in PROJECT_OPS else []
        if any(op["op"] not in PROJECT_OPS for op in checked):
            tl = self._get_timeline(project_id)
            done += apply_ops(tl, checked, resolve_media=lambda ref, exts: self.resolve_media(project, ref, exts))
            project["timeline"] = copy.deepcopy(tl.state)
        history = list(project.get("edit_history") or [])
        history.append({"at": time.time(), "source": source, "summary": str(summary or "")[:500], "ops": done})
        project["edit_history"] = history[-100:]
        if project.get("status") in ("completed", "qc_failed", "render_error", "cancelled"):
            project["status"] = "edited"
        saved = self._save_project(project)
        saved["applied_ops"] = done
        return saved

    def export_otio(self, project_id: str) -> dict[str, Any]:
        tl = self._get_timeline(project_id)
        return tl.to_otio_dict()

    def render_sync(
        self,
        project_id: str,
        *,
        output_filename: str = "final_edit.mp4",
        resolution: str = "1080p",
        aspect_ratio: str = "16:9",
        fps: float = 30.0,
        codec: str = "h264",
        use_hardware: bool = False,
        audio_options: dict[str, Any] | None = None,
        run_qc_after: bool = True,
        cancel_event: threading.Event | None = None,
        on_progress=None,
    ) -> dict[str, Any]:
        project = self.get_project(project_id)
        if not project.get("timeline"):
            raise ValueError("Dự án chưa có timeline để render.")
        out_dir = Path((project.get("config") or {}).get("output_folder") or (self.root / "outputs" / project_id)).expanduser().resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        safe_name = Path(output_filename or "final_edit.mp4").name
        if not safe_name.lower().endswith((".mp4", ".mkv", ".mov")):
            safe_name += ".mp4"
        out_path = out_dir / safe_name

        render_res = render_timeline_video(
            project["timeline"],
            out_path,
            resolution=resolution,
            aspect_ratio=aspect_ratio,
            fps=fps,
            codec=codec,
            use_hardware=use_hardware,
            audio_options=audio_options,
            cancel_event=cancel_event,
            on_progress=on_progress,
        )
        qc_res = None
        if render_res.get("ok") and run_qc_after:
            scenes_expected = len(((project.get("inputs") or {}).get("script") or {}).get("scenes") or [])
            qc_res = run_video_qc(
                out_path,
                timeline_state=project["timeline"],
                expected_width=render_res.get("width"),
                expected_height=render_res.get("height"),
                expected_aspect=aspect_ratio,
                expected_scenes=scenes_expected or None,
                target_lufs=float((audio_options or {}).get("target_lufs", -14.0)),
            )

        with self._lock:
            proj = self.get_project(project_id)
            proj["last_render"] = render_res
            proj["last_qc"] = qc_res
            if render_res.get("ok"):
                proj["last_output"] = str(out_path)
                # Critical QC errors block marking project as completed
                proj["status"] = "completed" if (not qc_res or qc_res.get("passed")) else "qc_failed"
            elif render_res.get("cancelled"):
                proj["status"] = "cancelled"
            else:
                proj["status"] = "render_error"
            self._save_project(proj)
        return {"render": render_res, "qc": qc_res, "status": proj["status"]}

    def start_background_render(self, project_id: str, **kwargs: Any) -> dict[str, Any]:
        job_id = f"rnd_{uuid.uuid4().hex[:10]}"
        cancel = threading.Event()
        job = {
            "job_id": job_id,
            "project_id": project_id,
            "status": "running",
            "progress": 0.0,
            "message": "Đang khởi tạo render...",
            "started_at": time.time(),
            "finished_at": None,
            "result": None,
            "error": "",
        }
        with self._lock:
            self._render_jobs[job_id] = job
            self._cancel_events[job_id] = cancel

        def _worker() -> None:
            def _cb(pct: float, msg: str) -> None:
                with self._lock:
                    job["progress"] = pct
                    job["message"] = msg
            try:
                res = self.render_sync(project_id, cancel_event=cancel, on_progress=_cb, **kwargs)
                with self._lock:
                    job["result"] = res
                    job["status"] = "cancelled" if res["render"].get("cancelled") else ("completed" if res["render"].get("ok") else "error")
                    job["progress"] = 100.0 if res["render"].get("ok") else job["progress"]
                    job["finished_at"] = time.time()
            except Exception as exc:
                with self._lock:
                    job["status"] = "error"
                    job["error"] = str(exc)
                    job["finished_at"] = time.time()

        threading.Thread(target=_worker, name=f"hana-editor-render-{job_id}", daemon=True).start()
        return dict(job)

    def get_render_job(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            if job_id not in self._render_jobs:
                raise KeyError(f"Không tìm thấy tác vụ render: {job_id}")
            return dict(self._render_jobs[job_id])

    def cancel_render_job(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            ev = self._cancel_events.get(job_id)
            if not ev:
                raise KeyError(f"Không tìm thấy tác vụ render: {job_id}")
            ev.set()
            self._render_jobs[job_id]["message"] = "Đang hủy render..."
            return dict(self._render_jobs[job_id])

    # ---- Agent CLI (Codex / Claude Code) ----
    def start_agent_edit(self, project_id: str, engine: str, instruction: str, *, auto_apply: bool = True) -> dict[str, Any]:
        return self.agent.start(project_id, engine, instruction, auto_apply=auto_apply)

    def agent_status(self, project_id: str) -> dict[str, Any]:
        return self.agent.status(project_id)

    def stop_agent_edit(self, project_id: str) -> dict[str, Any]:
        return self.agent.stop(project_id)

    def apply_agent_proposal(self, project_id: str) -> dict[str, Any]:
        return self.agent.apply_proposal(project_id)

    def prepare_agent_workspace(self, project_id: str, instruction: str = "") -> dict[str, Any]:
        return self.agent.prepare_manual(project_id, instruction)

    def apply_agent_file(self, project_id: str) -> dict[str, Any]:
        return self.agent.apply_file(project_id)

    @staticmethod
    def capabilities() -> dict[str, Any]:
        from .ops import OP_SPECS

        return {
            "edit_ops": sorted(list(OP_SPECS) + list(PROJECT_OPS)),
            "agent_engines": ["codex", "claude"],
            "editing_modes": list(EDITING_MODES),
            "trim_presets": TRIM_PRESETS,
            "default_match_weights": DEFAULT_MATCH_WEIGHTS,
            "encoders": detect_available_encoders(),
            "tts_required": False,
            "ai_music_required": False,
        }
