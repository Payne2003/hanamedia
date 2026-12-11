"""HANA AI EDITING STUDIO V2.0 — Unified Service Facade & System Telemetry.

Connects:
- StudioV2MemoryStore (SQLite WAL, checkpoints, backups, audit logs, metrics)
- ProviderAdapterRegistry (KeyVault + CLI + local vision/deterministic routing)
- StyleLearningEngine (real FFmpeg/PIL reference style learning + versioned feedback)
- PersistentSkillLibraryV2 (10 built-in CapCut skills + candidate->test->approve->rollback)
- Visual Computer Use Engine (15 components, MouseOwnershipManager, EmergencyStopController)
- MasterOrchestrator (20 specialized AI agents A01–A20, configurable 1/3/5/10/20 workers)
- Local FFmpeg Render & QC integration (so end-to-end video render + A19/A20 QC works on all OSes)
- Real System Monitor telemetry (CPU, RAM, GPU, API usage, active workers, desktop readiness)
"""
from __future__ import annotations

import os
import platform
import time
from pathlib import Path
from typing import Any

from runner.editor.render import render_timeline_video
from runner.hardware import ENCODERS, gpu_encoder, memory_gb

from .agents import (
    AGENT_SPECS,
    ALLOWED_WORKER_COUNTS,
    CursorEventBus,
    MasterOrchestrator,
    list_agent_specs,
    select_active_worker_slots,
)
from .capcut_skills import (
    CAPCUT_30_CAPABILITIES,
    VERIFIED_AUTOMATION_GITHUB_SOURCES,
    PersistentSkillLibraryV2,
)
from .computer_use import (
    ActionValidator,
    ActionVerificationEngine,
    CapCutWindowDetector,
    DesktopActionExecutor,
    DesktopVisionService,
    DragAndDropController,
    EmergencyStopController,
    KeyboardController,
    MouseController,
    MouseOwnershipManager,
    RecoveryManager,
    ScreenCaptureService,
    ScreenStateManager,
    TimelineVisualDetector,
    UIElementDetector,
    desktop_environment_status,
)
from .memory import StudioV2MemoryStore
from .providers import AGENT_GROUPS, ProviderAdapterRegistry
from .quality_control import final_review_v2, inspect_quality_v2
from .style_learning import StyleLearningEngine


def read_system_monitor(active_workers: int = 0, tokens_total: int = 0, desktop_env: dict[str, Any] | None = None) -> dict[str, Any]:
    """Read real host CPU, RAM, GPU, and worker metrics without fabricating numbers."""
    total_gb, avail_gb = memory_gb()
    cpu_load = 0.0
    try:
        load1 = os.getloadavg()[0]
        cores = max(1, os.cpu_count() or 1)
        cpu_load = round(min(100.0, (load1 / cores) * 100.0), 1)
    except (AttributeError, OSError):
        cpu_load = 0.0

    ram_total_mb = round((total_gb or 0.0) * 1024.0, 1)
    ram_used_mb = round(max(0.0, ((total_gb or 0.0) - (avail_gb or 0.0)) * 1024.0), 1) if total_gb else 0.0
    ram_pct = round((ram_used_mb / max(1.0, ram_total_mb)) * 100.0, 1) if ram_total_mb else 0.0

    enc = gpu_encoder()
    gpu_label = ENCODERS[enc][0] if enc in ENCODERS else "CPU (libx264)"

    return {
        "os": platform.system(),
        "cpu_cores": os.cpu_count() or 1,
        "cpu_percent": cpu_load,
        "ram_total_mb": ram_total_mb,
        "ram_used_mb": ram_used_mb,
        "ram_percent": ram_pct,
        "gpu_name": gpu_label,
        "gpu_encoder": enc or "libx264",
        "active_workers": int(active_workers),
        "tokens_total": int(tokens_total),
        "desktop_env": desktop_env or {},
        "timestamp": time.time(),
    }


class EditingStudioV2Service:
    """Top-level backend service for HANA AI EDITING STUDIO V2.0."""

    def __init__(self, data_dir: str | Path, key_vault: Any = None):
        self.data_dir = Path(data_dir).expanduser().resolve()
        self.root_dir = self.data_dir / "editor_v2"
        self.root_dir.mkdir(parents=True, exist_ok=True)

        self.memory = StudioV2MemoryStore(self.root_dir / "studio_v2.sqlite3")
        self.providers = ProviderAdapterRegistry(self.data_dir, key_vault=key_vault)
        self.style_engine = StyleLearningEngine(self.root_dir / "style_cache")
        self.skill_library = PersistentSkillLibraryV2(self.memory)
        self.emergency_stop = EmergencyStopController(hotkey="ctrl+alt+shift+esc")
        self.mouse_lock = MouseOwnershipManager(self.emergency_stop)
        self.cursor_bus = CursorEventBus()

        self.screen_capture = ScreenCaptureService()
        self.vision_service = DesktopVisionService()
        self.window_detector = CapCutWindowDetector()
        self.element_detector = UIElementDetector(self.vision_service)
        self.timeline_detector = TimelineVisualDetector()
        self.mouse_controller = MouseController(self.emergency_stop, self.mouse_lock)
        self.keyboard_controller = KeyboardController(self.emergency_stop)
        self.drag_controller = DragAndDropController(self.mouse_controller, self.emergency_stop)
        self.screen_state = ScreenStateManager(self.screen_capture)
        self.action_validator = ActionValidator()
        self.action_verifier = ActionVerificationEngine(self.vision_service)
        self.recovery_manager = RecoveryManager()

        def _on_cursor(ev: dict[str, Any]) -> None:
            coords = ev.get("coords")
            ex = ev.get("x")
            ey = ev.get("y")
            if ex is None and isinstance(coords, (tuple, list)) and len(coords) >= 2:
                ex, ey = coords[0], coords[1]
            state = ev.get("state")
            self.cursor_bus.update(
                ev["agent_id"],
                state=state,
                x=ex,
                y=ey,
                target_label=ev.get("target_label") or ev.get("action") or "",
                has_mouse_lock=bool(ev.get("has_mouse_lock")) or (state == "CONTROLLING"),
                active=state in ("OBSERVING", "CONTROLLING", "VERIFYING", "PLANNING"),
            )

        self.desktop_executor = DesktopActionExecutor(
            screen_state=self.screen_state,
            window_detector=self.window_detector,
            element_detector=self.element_detector,
            mouse=self.mouse_controller,
            keyboard=self.keyboard_controller,
            drag_drop=self.drag_controller,
            validator=self.action_validator,
            verifier=self.action_verifier,
            ownership=self.mouse_lock,
            recovery=self.recovery_manager,
            emergency_stop=self.emergency_stop,
            on_cursor_event=_on_cursor,
        )
        self.orchestrator = MasterOrchestrator(
            memory=self.memory,
            providers=self.providers,
            style_engine=self.style_engine,
            skill_library=self.skill_library,
            desktop_executor=self.desktop_executor,
            emergency_stop=self.emergency_stop,
            mouse_lock=self.mouse_lock,
            cursor_bus=self.cursor_bus,
        )

    # ---- Status & Capabilities ----
    def status(self) -> dict[str, Any]:
        env = desktop_environment_status(self.desktop_executor.window_detector)
        return {
            "name": "HANA AI EDITING STUDIO V2.0",
            "subtitle": "Multi-Agent Visual CapCut Editing System",
            "agent_count": len(AGENT_SPECS),
            "allowed_worker_counts": list(ALLOWED_WORKER_COUNTS),
            "agents": list_agent_specs(),
            "agent_groups": list(AGENT_GROUPS),
            "desktop_env": env,
            "emergency_stop": self.emergency_stop.status(),
            "manual_takeover": self.mouse_lock.manual_takeover_active,
            "mouse_owner": self.mouse_lock.current_owner,
            "capcut_30_capabilities": CAPCUT_30_CAPABILITIES,
            "verified_github_sources": VERIFIED_AUTOMATION_GITHUB_SOURCES,
            "providers": self.providers.list_providers(),
            "styles_count": len(self.memory.list_styles()),
            "skills_count": len(self.skill_library.list_skills()),
        }

    def monitor(self, project_id: str = "") -> dict[str, Any]:
        tokens = 0
        metrics: dict[str, Any] = {}
        if project_id:
            try:
                metrics = self.memory.summarize_metrics(project_id)
                tokens = int(metrics.get("tokens_total", 0))
            except Exception:
                pass
        env = desktop_environment_status(self.desktop_executor.window_detector)
        info = read_system_monitor(
            active_workers=self.orchestrator.active_workers(),
            tokens_total=tokens,
            desktop_env=env,
        )
        info["emergency_stop"] = self.emergency_stop.status()
        info["manual_takeover"] = self.mouse_lock.manual_takeover_active
        info["mouse_owner"] = self.mouse_lock.current_owner
        info["project_metrics"] = metrics
        return info

    # ---- Projects ----
    def create_project(
        self,
        *,
        name: str = "HANA AI Editing Studio Project",
        active_agent_count: int = 5,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        cfg = dict(config or {})
        cfg.setdefault("aspect_ratio", "16:9")
        cfg.setdefault("video_style", "documentary")
        cfg.setdefault("fps", 30)
        cfg.setdefault("use_asr", True)
        proj = self.memory.create_project(name=name, config=cfg, active_agent_count=active_agent_count)
        self.orchestrator.build_project_dag(proj["project_id"], cfg)
        return self.get_project(proj["project_id"])

    def list_projects(self) -> list[dict[str, Any]]:
        return self.memory.list_projects()

    def get_project(self, project_id: str) -> dict[str, Any]:
        proj = self.memory.get_project(project_id)
        mems = self.memory.get_agent_memories(project_id)
        tasks = self.memory.list_tasks(project_id)
        actions = self.memory.list_actions(project_id, limit=200)
        checkpoints = self.memory.list_checkpoints(project_id)
        metrics = self.memory.summarize_metrics(project_id)
        active_slots = set(select_active_worker_slots(proj.get("active_agent_count", 5)))

        agent_cards = []
        for spec in AGENT_SPECS:
            mem = mems.get(spec.agent_id) or {}
            ag_tasks = [t for t in tasks if t["agent_id"] == spec.agent_id]
            done = sum(1 for t in ag_tasks if t["status"] == "COMPLETED")
            prog = int(round((done / max(1, len(ag_tasks))) * 100)) if ag_tasks else 0
            prov_info = self.providers.resolve_for_group(spec.group)
            agent_cards.append({
                "agent_id": spec.agent_id,
                "name": spec.name,
                "role": spec.role,
                "group": spec.group,
                "phase": spec.phase,
                "color": spec.color,
                "active_slot": spec.agent_id in active_slots,
                "state": mem.get("state", "QUEUED"),
                "current_task": mem.get("last_task") or (ag_tasks[0]["title"] if ag_tasks else ""),
                "progress": prog,
                "model": f"{prov_info['provider_id']}:{prov_info['model']}",
                "tokens_used": int(mem.get("tokens_used", 0)),
                "actions_used": int(mem.get("actions_used", 0)),
                "confidence": float(mem.get("confidence", 0.0)),
                "error": mem.get("last_error", ""),
            })

        return {
            **proj,
            "agents": agent_cards,
            "tasks": tasks,
            "actions": actions,
            "checkpoints": checkpoints,
            "metrics": metrics,
            "cursors": self.cursor_bus.snapshot(),
            "emergency_stop": self.emergency_stop.status(),
            "manual_takeover": self.mouse_lock.manual_takeover_active,
        }

    # ---- Orchestration Controls ----
    def run_project(
        self,
        project_id: str,
        *,
        active_agent_count: int | None = None,
        execute_capcut_desktop: bool = False,
        background: bool = True,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if self.emergency_stop.is_stopped:
            return {"ok": False, "error": "Emergency Stop đang bật — vui lòng reset trước khi chạy."}
        if self.mouse_lock.manual_takeover_active:
            self.mouse_lock.set_manual_takeover(False)
        if isinstance(config, dict) and config:
            existing = self.memory.get_project(project_id)
            merged_cfg = dict(existing.get("config") or {})
            merged_cfg.update(config)
            self.memory.update_project(project_id, config=merged_cfg)
        self.desktop_executor.recovery.reset()
        if background:
            return self.orchestrator.start_background(
                project_id,
                active_agent_count=active_agent_count,
                execute_capcut_desktop=execute_capcut_desktop,
            )
        return self.orchestrator.run_project(
            project_id,
            active_agent_count=active_agent_count,
            execute_capcut_desktop=execute_capcut_desktop,
        )

    def pause_project(self, project_id: str) -> dict[str, Any]:
        return self.orchestrator.pause(project_id)

    def resume_project(self, project_id: str) -> dict[str, Any]:
        return self.orchestrator.resume(project_id)

    def stop_project(self, project_id: str) -> dict[str, Any]:
        return self.orchestrator.stop(project_id)

    def trigger_emergency_stop(self, reason: str = "user_emergency_stop", project_id: str = "") -> dict[str, Any]:
        res = self.emergency_stop.trigger(reason=reason)
        if project_id:
            self.orchestrator.stop(project_id)
            self.memory.update_project(project_id, status="emergency_stopped", state={"emergency_stopped": True})
            self.memory.audit(project_id, "user", "emergency_stop", {"reason": reason})
        return {"ok": True, **res}

    def reset_emergency_stop(self, project_id: str = "") -> dict[str, Any]:
        self.emergency_stop.reset()
        self.desktop_executor.recovery.reset()
        if project_id:
            self.memory.update_project(project_id, state={"emergency_stopped": False})
            self.memory.audit(project_id, "user", "emergency_stop_reset", {})
        return {"ok": True, "emergency_stop": self.emergency_stop.status()}

    def set_manual_takeover(self, project_id: str, active: bool) -> dict[str, Any]:
        self.mouse_lock.set_manual_takeover(bool(active))
        if active:
            self.orchestrator.pause(project_id)
        else:
            self.orchestrator.resume(project_id)
        self.memory.update_project(project_id, state={"manual_takeover": bool(active)})
        self.memory.audit(project_id, "user", "manual_takeover", {"active": bool(active)})
        return {"ok": True, "manual_takeover": bool(active)}

    def retry_failed_tasks(
        self,
        project_id: str,
        *,
        execute_capcut_desktop: bool | None = None,
    ) -> dict[str, Any]:
        if self.emergency_stop.is_stopped:
            return {"ok": False, "error": "Emergency Stop đang bật — vui lòng reset trước khi chạy lại.", "reset_count": 0}
        if self.mouse_lock.manual_takeover_active:
            self.mouse_lock.set_manual_takeover(False)
        proj = self.memory.get_project(project_id)
        use_capcut = (
            bool(execute_capcut_desktop)
            if execute_capcut_desktop is not None
            else bool((proj.get("state") or {}).get("execute_capcut_desktop", False))
        )
        tasks = self.memory.list_tasks(project_id)
        reset_count = 0
        for t in tasks:
            if t["status"] in ("FAILED", "CANCELLED", "PAUSED"):
                t["status"] = "PENDING"
                t["retries"] = 0
                t["error"] = ""
                self.memory.upsert_task(t)
                reset_count += 1
        self.desktop_executor.recovery.reset()
        self.memory.audit(project_id, "user", "retry_failed_tasks", {"reset_count": reset_count, "execute_capcut_desktop": use_capcut})
        if reset_count:
            self.orchestrator.start_background(project_id, execute_capcut_desktop=use_capcut)
        return {"ok": True, "reset_count": reset_count, "execute_capcut_desktop": use_capcut}

    def save_checkpoint(self, project_id: str, label: str = "manual_checkpoint") -> dict[str, Any]:
        return self.memory.save_checkpoint(project_id, label=label)

    def restore_checkpoint(self, checkpoint_id: str) -> dict[str, Any]:
        return self.memory.restore_checkpoint(checkpoint_id)

    def backup_project_db(self) -> str:
        return str(self.memory.backup_database(self.root_dir / "backups"))

    # ---- 20 Independent Agent Chats ----
    def list_chat(self, project_id: str, agent_id: str | None = None) -> list[dict[str, Any]]:
        return self.memory.list_messages(project_id, agent_id=agent_id, limit=150)

    def send_chat(self, project_id: str, agent_id: str, message: str) -> dict[str, Any]:
        return self.orchestrator.chat_with_agent(project_id, agent_id, message)

    # ---- Style Library ----
    def list_styles(self) -> list[dict[str, Any]]:
        return self.memory.list_styles()

    def learn_style(
        self,
        *,
        style_name: str,
        reference_videos: list[str],
        target_duration: float | None = None,
        notes: str = "",
    ) -> dict[str, Any]:
        profile = self.style_engine.create_style_profile(
            style_name=style_name,
            reference_videos=reference_videos,
            target_duration=target_duration,
            notes=notes,
        )
        return self.memory.save_style(profile)

    def feedback_style(self, style_id: str, feedback: dict[str, Any]) -> dict[str, Any]:
        existing = self.memory.get_style(style_id)
        updated = self.style_engine.apply_user_feedback(existing, feedback)
        return self.memory.save_style(updated)

    def import_style(self, profile: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(profile, dict) or not profile.get("style_id") or not profile.get("style_name"):
            raise ValueError("Style Profile JSON phải có style_id và style_name.")
        return self.memory.save_style(profile)

    # ---- Persistent Skill Library V2 ----
    def list_skills(self, category: str = "") -> list[dict[str, Any]]:
        return self.skill_library.list_skills(category=category)

    def observe_skill_correction(
        self,
        *,
        base_skill_id: str,
        before_state: str,
        after_state: str,
        agent_decision: str,
        actual_user_action: dict[str, Any] | list[dict[str, Any]],
        outcome_note: str,
    ) -> dict[str, Any]:
        action_dict = actual_user_action if isinstance(actual_user_action, dict) else {"steps": list(actual_user_action or [])}
        return self.skill_library.observe_user_correction(
            base_skill_id=base_skill_id,
            before_state=before_state,
            after_state=after_state,
            agent_decision=agent_decision,
            actual_user_action=action_dict,
            outcome_note=outcome_note,
        )

    def test_skill(self, candidate_id: str) -> dict[str, Any]:
        return self.skill_library.validate_and_test_candidate(candidate_id)

    def approve_skill(self, candidate_id: str, *, approver: str = "user") -> dict[str, Any]:
        return self.skill_library.approve_and_activate_candidate(candidate_id, actor=approver)

    def rollback_skill(self, skill_id: str) -> dict[str, Any]:
        return self.skill_library.rollback_skill(skill_id)

    # ---- Local FFmpeg Render & A19/A20 QC ----
    def render_local_and_qc(self, project_id: str, *, output_path: str | None = None, overwrite: bool = False) -> dict[str, Any]:
        """Render the planned V2 EDL locally with FFmpeg and run A19 Quality Inspector + A20 Final Reviewer."""
        proj = self.memory.get_project(project_id)
        edl = (proj.get("state") or {}).get("edl")
        if not edl or not edl.get("clips"):
            raise ValueError("Dự án chưa có EDL — vui lòng chạy hệ thống Agent trước khi xuất video.")

        out_dir = Path(proj["config"].get("output_dir") or (self.root_dir / "exports" / project_id)).expanduser().resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        out_file = Path(output_path).expanduser().resolve() if output_path else (out_dir / f"{project_id}_v2.mp4")
        if out_file.exists() and not overwrite:
            # Never overwrite an existing export without explicit permission!
            out_file = out_dir / f"{project_id}_v2_{int(time.time())}.mp4"

        # Adapt V2 EDL clips to local FFmpeg renderer format
        v1 = [c for c in edl["clips"] if c.get("target_track") == "V1" and c.get("source_path") and Path(c["source_path"]).is_file()]
        a1 = [c for c in edl["clips"] if c.get("target_track") == "A1" and c.get("source_path") and Path(c["source_path"]).is_file()]
        a2 = [c for c in edl["clips"] if c.get("target_track") == "A2" and c.get("source_path") and Path(c["source_path"]).is_file()]
        if not v1:
            raise ValueError("Không có clip video nguồn hợp lệ trên track V1 để xuất MP4.")

        timeline_state = {
            "fps": edl.get("fps", 30),
            "aspect": edl.get("aspect_ratio", "16:9"),
            "tracks": {
                "V1": {
                    "muted": False,
                    "solo": False,
                    "volume_db": 0.0,
                    "clips": [
                        {
                            "clip_id": c["clip_id"],
                            "source": c["source_path"],
                            "source_in": c.get("source_start", 0.0),
                            "source_out": max(0.5, float(c.get("source_end", 1.0))),
                            "timeline_in": c.get("timeline_start", 0.0),
                            "timeline_out": c.get("timeline_end", 1.0),
                            "transition": c.get("transition", "hard_cut"),
                        }
                        for c in v1
                    ],
                },
                "A1": {
                    "muted": False,
                    "solo": False,
                    "volume_db": 0.0,
                    "clips": [
                        {
                            "clip_id": c["clip_id"],
                            "source": c["source_path"],
                            "source_in": c.get("source_start", 0.0),
                            "source_out": c.get("source_end", 1.0),
                            "timeline_in": c.get("timeline_start", 0.0),
                            "timeline_out": c.get("timeline_end", 1.0),
                        }
                        for c in a1
                    ],
                },
                "A2": {
                    "muted": False,
                    "solo": False,
                    "volume_db": -16.0,
                    "clips": [
                        {
                            "clip_id": c["clip_id"],
                            "source": c["source_path"],
                            "source_in": c.get("source_start", 0.0),
                            "source_out": c.get("source_end", 1.0),
                            "timeline_in": c.get("timeline_start", 0.0),
                            "timeline_out": c.get("timeline_end", 1.0),
                        }
                        for c in a2
                    ],
                },
            },
        }
        render_res = render_timeline_video(
            timeline_state,
            out_file,
            resolution="720p",
            aspect_ratio=str(edl.get("aspect_ratio") or "16:9"),
            fps=float(edl.get("fps") or 30),
        )
        qc = inspect_quality_v2(
            edl=edl,
            style_profile=(proj.get("state") or {}).get("style_profile"),
            output_video_path=out_file,
            expected_scenes=len(v1),
        )
        review = final_review_v2(qc)
        self.memory.update_project(
            project_id,
            state={
                "output_video_path": str(out_file),
                "qc_report": qc,
                "final_review": review,
            },
        )
        self.memory.audit(project_id, "system", "local_render_qc", {"output": str(out_file), "qc_passed": qc["passed"]})
        return {
            "ok": True,
            "output_path": str(out_file),
            "render": render_res,
            "qc_report": qc,
            "final_review": review,
        }
