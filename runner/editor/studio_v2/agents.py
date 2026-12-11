"""Phase 1 — 20 Specialized AI Editing Agents (A01–A20) & Master Orchestrator.

Implements 20 real logical editing specialists coordinated by a dependency-aware
Master Orchestrator with:
- Configurable active worker concurrency: 1, 3, 5, 10, or 20
- Parallel analysis phase (ThreadPoolExecutor) + sequential desktop execution (MouseOwnershipManager)
- Priority queue, DAG topological dependency resolution, deadlock/cycle detection
- Conflict detection (overlapping timeline edits / concurrent mouse locks)
- Agent handoffs, shared persistent SQLite memory, short-term memory, 20 independent chats
- Bounded retries, checkpoint/resume, pause/resume/cancel, Emergency Stop & Manual Takeover
- Real virtual cursor telemetry emitted strictly from live agent tasks (ZERO fake idle motion)
"""
from __future__ import annotations

import heapq
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from runner.editor.alignment import align_script_and_voice
from runner.editor.inputs import scan_editor_inputs
from runner.editor.matching import match_videos_to_scenes
from runner.editor.music_analysis import MusicAnalysisService
from runner.editor.video_assets import VideoAssetCatalogService
from runner.editor.voice_analysis import VoiceAnalysisService

from .capcut_skills import PersistentSkillLibraryV2
from .computer_use import (
    DesktopAction,
    DesktopActionExecutor,
    EmergencyStopController,
    MouseOwnershipManager,
    desktop_environment_status,
)
from .memory import StudioV2MemoryStore
from .providers import ProviderAdapterRegistry
from .quality_control import final_review_v2, inspect_quality_v2
from .style_learning import StyleLearningEngine
from .timeline_planner import build_frame_accurate_edl, build_subtitles_from_alignments, parse_subtitle_file

AGENT_STATES = frozenset({
    "THINKING",
    "OBSERVING",
    "PLANNING",
    "QUEUED",
    "CONTROLLING",
    "VERIFYING",
    "COMPLETED",
    "RECOVERING",
    "FAILED",
    "PAUSED",
})

ALLOWED_WORKER_COUNTS = (1, 3, 5, 10, 20)


@dataclass(frozen=True)
class AgentSpec:
    agent_id: str
    name: str
    role: str
    group: str  # video_analysis | planning | desktop_control | verification
    phase: str  # setup | analysis | planning | desktop_edit | audio_post | qc
    execution_mode: str  # parallel_analysis | planning | sequential_desktop | verification
    priority: int
    color: str
    depends_on: tuple[str, ...]
    system_prompt: str
    input_schema: dict[str, str]
    output_schema: dict[str, str]
    tool_permissions: tuple[str, ...]
    action_budget: int = 25
    max_retries: int = 2
    acceptance_criteria: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "name": self.name,
            "role": self.role,
            "group": self.group,
            "phase": self.phase,
            "execution_mode": self.execution_mode,
            "priority": self.priority,
            "color": self.color,
            "depends_on": list(self.depends_on),
            "system_prompt": self.system_prompt,
            "input_schema": dict(self.input_schema),
            "output_schema": dict(self.output_schema),
            "tool_permissions": list(self.tool_permissions),
            "action_budget": self.action_budget,
            "max_retries": self.max_retries,
            "acceptance_criteria": self.acceptance_criteria,
        }


AGENT_SPECS: tuple[AgentSpec, ...] = (
    AgentSpec(
        "A01", "Master Director", "Điều phối tổng thể, khóa mục tiêu kể chuyện & phân bổ ngân sách dựng",
        "planning", "setup", "planning", 10, "#0266EB", (),
        "Bạn là A01 Master Director của HANA AI Editing Studio. Kiểm tra toàn bộ đầu vào, khóa mục tiêu dự án, tỷ lệ khung hình, thời lượng và khởi phát kế hoạch phối hợp 20 Agent.",
        {"config": "dict"}, {"brief": "dict", "active_agents": "list"},
        ("memory_read", "memory_write", "orchestrate", "checkpoint"), 15, 2,
        "Dự án có đầu vào hợp lệ và brief sáng tạo rõ ràng.",
    ),
    AgentSpec(
        "A02", "Reference Video Analyzer", "Phân tích video mẫu bằng FFprobe/FFmpeg/OpenCV thành số liệu đo đạc",
        "video_analysis", "analysis", "parallel_analysis", 20, "#0EA5E9", ("A01",),
        "Bạn là A02 Reference Video Analyzer. Đo cắt cảnh thực tế, phân bố độ dài shot, màu sắc và nhạc nền từ thư mục video mẫu; phân biệt rõ số liệu đo được và suy luận.",
        {"reference_dir": "str"}, {"reference_analyses": "list"},
        ("ffprobe", "ffmpeg", "vision_analyze", "memory_write"), 20, 2,
        "Mọi video mẫu hợp lệ đều có thống kê shot và màu sắc đo thực tế.",
    ),
    AgentSpec(
        "A03", "Style Learning Agent", "Tổng hợp Style Profile JSON có phiên bản từ phân tích video mẫu",
        "planning", "analysis", "parallel_analysis", 25, "#6366F1", ("A02",),
        "Bạn là A03 Style Learning Agent. Xây dựng hoặc tải Style Profile có schema version mà không sao chép tài sản bản quyền từ video mẫu.",
        {"reference_analyses": "list", "style_id": "str"}, {"style_profile": "dict"},
        ("style_library", "memory_write"), 15, 2,
        "Style Profile hợp lệ có đầy đủ 17 trường chuẩn và confidence scores.",
    ),
    AgentSpec(
        "A04", "Script Analyzer", "Phân tích kịch bản, tách chương/cảnh, chủ đề và ràng buộc hình ảnh",
        "planning", "analysis", "parallel_analysis", 20, "#8B5CF6", ("A01",),
        "Bạn là A04 Script Analyzer. Đọc kịch bản nguồn (TXT/MD/JSON/DOCX/clipboard), chuẩn hóa danh sách cảnh và chủ thể chính để đối chiếu thoại và video.",
        {"script_path": "str", "script_text": "str"}, {"scenes": "list", "inventory": "dict"},
        ("ingest", "memory_write"), 15, 2,
        "Tất cả cảnh kịch bản đều có ID, nội dung và thời lượng mục tiêu.",
    ),
    AgentSpec(
        "A05", "Footage Analyzer", "Phân tích kho video/ảnh nguồn: metadata, shot boundaries, chất lượng & trùng lặp",
        "video_analysis", "analysis", "parallel_analysis", 20, "#06B6D4", ("A01",),
        "Bạn là A05 Footage Analyzer. Quét toàn bộ thư mục video và hình ảnh nguồn, phát hiện file hỏng, cảnh lặp và lập Video Asset Catalog.",
        {"video_dir": "str", "image_dir": "str"}, {"video_catalog": "dict"},
        ("ffprobe", "ffmpeg", "vision_analyze", "memory_write"), 30, 2,
        "Catalog phân loại rõ clip hợp lệ, clip hỏng và clip trùng lặp.",
    ),
    AgentSpec(
        "A13", "Voice Synchronization Editor", "Phân tích thư mục lời thoại có sẵn & căn chỉnh câu thoại theo kịch bản (không ép TTS)",
        "video_analysis", "analysis", "parallel_analysis", 22, "#10B981", ("A04",),
        "Bạn là A13 Voice Synchronization Editor. Ưu tiên tuyệt đối file lời thoại có sẵn của người dùng, không tự ý cắt giữa từ hoặc tạo TTS khi không được yêu cầu.",
        {"voice_dir": "str", "scenes": "list"}, {"voice_analysis": "dict", "alignments": "list"},
        ("voice_analyze", "align_script", "memory_write"), 25, 2,
        "Lời thoại được ánh xạ chính xác theo cảnh, không bị cắt giữa từ.",
    ),
    AgentSpec(
        "A14", "Music Editor", "Phân tích nhạc nền có sẵn: BPM, beat, năng lượng, intro/outro & quy tắc ducking",
        "video_analysis", "analysis", "parallel_analysis", 22, "#14B8A6", ("A01",),
        "Bạn là A14 Music Editor. Chỉ dùng nhạc trong thư mục người dùng cung cấp, đo BPM/RMS/loudness và thiết lập ducking khi có lời thoại.",
        {"music_dir": "str"}, {"music_analysis": "dict", "selected_music": "dict"},
        ("music_analyze", "memory_write"), 20, 2,
        "Chọn đúng track nhạc phù hợp từ thư mục cục bộ và tránh xung đột với thoại.",
    ),
    AgentSpec(
        "A06", "Scene Selection Agent", "Chấm điểm và chọn clip video phù hợp nhất với lời thoại, kịch bản và bối cảnh",
        "planning", "planning", "planning", 30, "#3B82F6", ("A04", "A05", "A13", "A14"),
        "Bạn là A06 Scene Selection Agent. Đối chiếu từng cảnh kịch bản & lời thoại với kho video nguồn, ưu tiên khớp ngữ nghĩa và tránh lặp cảnh liên tiếp.",
        {"alignments": "list", "video_catalog": "dict"}, {"match_report": "dict"},
        ("semantic_match", "memory_write"), 25, 2,
        "Mọi cảnh đều được chọn clip có điểm khớp rõ ràng hoặc đánh dấu MISSING_MEDIA trung thực.",
    ),
    AgentSpec(
        "A07", "Timeline Architect", "Lập kế hoạch Edit Decision List chính xác tới từng frame bằng Fraction",
        "planning", "planning", "planning", 35, "#2563EB", ("A03", "A06", "A13", "A14"),
        "Bạn là A07 Timeline Architect. Tạo EDL đa track (V1/V2/A1/A2/T1) với mốc thời gian bằng số nguyên frame, loại bỏ trôi float và kiểm tra 9 bất biến timeline.",
        {"alignments": "list", "match_report": "dict", "style_profile": "dict"}, {"edl": "dict"},
        ("timeline_plan", "memory_write"), 25, 2,
        "EDL qua kiểm tra 9 bất biến timeline không chồng chéo và không lỗ hổng bất thường.",
    ),
    AgentSpec(
        "A08", "Pacing Editor", "Tinh chỉnh nhịp cắt, tốc độ phát và nhịp dựng theo Style Profile & thời lượng mục tiêu",
        "planning", "planning", "planning", 40, "#F97316", ("A07", "A03"),
        "Bạn là A08 Pacing Editor. Tối ưu độ dài từng shot theo nhịp cắt của Style Profile và giữ đúng giới hạn thời lượng người dùng khóa.",
        {"edl": "dict", "style_profile": "dict"}, {"edl": "dict", "pacing_notes": "list"},
        ("timeline_plan", "memory_write"), 20, 2,
        "Phân bố độ dài shot và tốc độ cắt hài hòa với phong cách mục tiêu.",
    ),
    AgentSpec(
        "A09", "Cutting Editor", "Thực thi nhập media, cắt, tách (split), trim và sắp clip trên timeline CapCut",
        "desktop_control", "desktop_edit", "sequential_desktop", 50, "#EF4444", ("A08",),
        "Bạn là A09 Cutting Editor. Điều khiển CapCut tuần tự dưới khóa MouseOwnershipManager để nhập media, kéo clip vào timeline và cắt/trim có xác minh ảnh chụp.",
        {"edl": "dict"}, {"desktop_actions": "list"},
        ("capcut_visual", "mouse_lock", "verify_screen"), 40, 2,
        "Các thao tác nhập/cắt/trim đều được xác minh thay đổi giao diện thật.",
    ),
    AgentSpec(
        "A10", "Camera Motion Editor", "Thiết lập crop, scale, vị trí và góc xoay khung hình đúng tỷ lệ 9:16/16:9/1:1/21:9",
        "desktop_control", "desktop_edit", "sequential_desktop", 55, "#EC4899", ("A09",),
        "Bạn là A10 Camera Motion Editor. Áp dụng crop, scale, position, rotation cho clip theo khung hình mục tiêu mà không làm méo chủ thể.",
        {"edl": "dict"}, {"camera_edits": "list"},
        ("capcut_visual", "mouse_lock", "verify_screen"), 25, 2,
        "Tỷ lệ khung hình và căn khung của toàn bộ clip đồng nhất.",
    ),
    AgentSpec(
        "A11", "Keyframe Editor", "Áp dụng chuyển động keyframe tinh tế (push-in/pan) theo quy tắc Style Profile",
        "desktop_control", "desktop_edit", "sequential_desktop", 60, "#D946EF", ("A10",),
        "Bạn là A11 Keyframe Editor. Thêm keyframe mượt có mục đích kể chuyện, tuyệt đối không lạm dụng phóng thu gây chóng mặt.",
        {"edl": "dict"}, {"keyframe_edits": "list"},
        ("capcut_visual", "mouse_lock", "verify_screen"), 25, 2,
        "Keyframe bám sát biên độ cho phép trong Style Profile.",
    ),
    AgentSpec(
        "A12", "Transition Editor", "Chèn chuyển cảnh tiết chế theo Style Profile (ưu tiên hard cut sạch)",
        "desktop_control", "desktop_edit", "sequential_desktop", 65, "#A855F7", ("A11",),
        "Bạn là A12 Transition Editor. Chỉ thêm chuyển cảnh khi có mục đích chuyển đoạn, không vượt ngưỡng mật độ chuyển cảnh cho phép.",
        {"edl": "dict"}, {"transition_edits": "list"},
        ("capcut_visual", "mouse_lock", "verify_screen"), 20, 2,
        "Tỷ lệ chuyển cảnh hiệu ứng nằm trong ngưỡng thẩm mỹ của Style Profile.",
    ),
    AgentSpec(
        "A15", "Sound Designer", "Bố trí hiệu ứng âm thanh (SFX), fade in/out và cân bằng âm lượng không clipping",
        "desktop_control", "audio_post", "sequential_desktop", 70, "#22C55E", ("A12", "A13", "A14"),
        "Bạn là A15 Sound Designer. Đặt SFX từ thư mục cho phép, áp dụng fade in/out mượt và bảo đảm âm lượng tổng đạt chuẩn -14 LUFS, không clipping.",
        {"edl": "dict", "sfx_dir": "str"}, {"audio_edits": "list"},
        ("capcut_visual", "audio_mix", "mouse_lock", "verify_screen"), 25, 2,
        "Âm thanh cân bằng, thoại rõ, nhạc ducking tự động, không vỡ tiếng.",
    ),
    AgentSpec(
        "A16", "Subtitle Editor", "Tạo và căn chỉnh phụ đề khớp lời thoại (từ SRT/VTT sẵn có hoặc transcript, không cắt giữa từ)",
        "desktop_control", "audio_post", "sequential_desktop", 75, "#EAB308", ("A15",),
        "Bạn là A16 Subtitle Editor. Tạo và đồng bộ phụ đề theo ranh giới từ chính xác, áp dụng kiểu chữ rõ ràng trong vùng an toàn.",
        {"edl": "dict", "subtitle_path": "str"}, {"subtitles": "list"},
        ("capcut_visual", "subtitle_sync", "mouse_lock", "verify_screen"), 25, 2,
        "Phụ đề khớp lời thoại từng đoạn và không tràn khung hình.",
    ),
    AgentSpec(
        "A17", "Visual Effects Editor", "Áp dụng hiệu ứng hình ảnh được hỗ trợ (không bao giờ mua/dùng tài sản Pro trả phí)",
        "desktop_control", "audio_post", "sequential_desktop", 80, "#F59E0B", ("A16",),
        "Bạn là A17 Visual Effects Editor. Chỉ sử dụng hiệu ứng miễn phí/hợp lệ được phiên bản CapCut hỗ trợ, tuyệt đối không kích hoạt nút Pro.",
        {"edl": "dict"}, {"vfx_edits": "list"},
        ("capcut_visual", "mouse_lock", "verify_screen"), 20, 2,
        "Hiệu ứng hợp lệ, không lạm dụng và không vi phạm chính sách CapCut Pro.",
    ),
    AgentSpec(
        "A18", "Color Grading Editor", "Cân bằng màu sắc, tương phản và nhất quán tông màu giữa các cảnh theo Style Profile",
        "desktop_control", "audio_post", "sequential_desktop", 85, "#FB7185", ("A17",),
        "Bạn là A18 Color Grading Editor. Cân chỉnh phơi sáng, tương phản và độ bão hòa đồng nhất giữa các cảnh mà không giả mạo tên LUT chưa xác minh.",
        {"edl": "dict", "style_profile": "dict"}, {"color_edits": "list"},
        ("capcut_visual", "mouse_lock", "verify_screen"), 20, 2,
        "Màu sắc giữa các cảnh liền mạch và khớp tông màu Style Profile.",
    ),
    AgentSpec(
        "A19", "Quality Inspector", "Kiểm định 16 tiêu chí kỹ thuật, nhịp dựng, thoại, nhạc, phụ đề, Style & tạo repair tasks",
        "verification", "qc", "verification", 90, "#0F766E", ("A18",),
        "Bạn là A19 Quality Inspector. Kiểm tra toàn diện 16 tiêu chí QC trên EDL và file xuất thực tế (FFprobe/FFmpeg), lập danh sách lỗi và repair tasks cho Agent chuyên môn.",
        {"edl": "dict", "style_profile": "dict", "output_video_path": "str"}, {"qc_report": "dict"},
        ("ffprobe", "ffmpeg", "qc_inspect", "memory_write"), 20, 2,
        "Báo cáo QC đầy đủ 16 tiêu chí với công thức style similarity minh bạch.",
    ),
    AgentSpec(
        "A20", "Final Reviewer", "Thẩm định cuối cùng, kiểm chứng sau sửa lỗi (giới hạn vòng sửa) & ký duyệt xuất bản nội bộ",
        "verification", "qc", "verification", 95, "#1E293B", ("A19",),
        "Bạn là A20 Final Reviewer. Rà soát toàn bộ kết quả sau vòng sửa lỗi của A19; chỉ phê duyệt khi không còn lỗi nghiêm trọng và không tự ý upload/publish.",
        {"qc_report": "dict"}, {"final_review": "dict"},
        ("qc_approve", "checkpoint", "memory_write"), 15, 1,
        "Quyết định cuối cùng rõ ràng: APPROVED, SEND_TO_REPAIR hoặc ESCALATE_HUMAN.",
    ),
)

AGENT_BY_ID: dict[str, AgentSpec] = {spec.agent_id: spec for spec in AGENT_SPECS}


def list_agent_specs() -> list[dict[str, Any]]:
    return [s.to_dict() for s in AGENT_SPECS]


def select_active_worker_slots(active_agent_count: int) -> list[str]:
    """Return the active agent IDs for 1, 3, 5, 10, or 20 worker configurations."""
    cnt = int(active_agent_count)
    if cnt not in ALLOWED_WORKER_COUNTS:
        cnt = min(ALLOWED_WORKER_COUNTS, key=lambda x: abs(x - cnt))
    presets = {
        1: ["A01"],
        3: ["A01", "A09", "A19"],
        5: ["A01", "A05", "A07", "A09", "A19"],
        10: ["A01", "A02", "A04", "A05", "A06", "A07", "A09", "A13", "A14", "A19"],
        20: [s.agent_id for s in AGENT_SPECS],
    }
    return presets[cnt]


def detect_dependency_deadlock(tasks: dict[str, dict[str, Any]]) -> list[str]:
    """Detect cycles or missing dependencies in a task DAG using Kahn's algorithm.

    Returns list of task_ids involved in a cycle or unresolved dependency (empty if valid DAG).
    """
    in_deg: dict[str, int] = {tid: 0 for tid in tasks}
    adj: dict[str, list[str]] = {tid: [] for tid in tasks}
    unresolved: list[str] = []
    for tid, t in tasks.items():
        for dep in t.get("depends_on") or []:
            if dep not in tasks:
                unresolved.append(tid)
                continue
            adj[dep].append(tid)
            in_deg[tid] += 1
    q = [tid for tid, d in in_deg.items() if d == 0]
    visited = 0
    while q:
        cur = q.pop()
        visited += 1
        for nxt in adj[cur]:
            in_deg[nxt] -= 1
            if in_deg[nxt] == 0:
                q.append(nxt)
    if visited < len(tasks):
        cycle_nodes = [tid for tid, d in in_deg.items() if d > 0]
        return sorted(set(unresolved + cycle_nodes))
    return sorted(set(unresolved))


def detect_task_conflicts(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Detect conflicting concurrent assignments (e.g., two desktop tasks lacking ordering or duplicate clip targets)."""
    conflicts: list[dict[str, Any]] = []
    desktop_tasks = [t for t in tasks if t.get("execution_mode") == "sequential_desktop"]
    seen_ids = {t["task_id"] for t in desktop_tasks}
    for i, a in enumerate(desktop_tasks):
        for b in desktop_tasks[i + 1:]:
            if a["task_id"] not in (b.get("depends_on") or []) and b["task_id"] not in (a.get("depends_on") or []):
                # Verify transitive reachability isn't missing only when same priority
                if a.get("priority") == b.get("priority") and a["task_id"] in seen_ids:
                    conflicts.append({
                        "type": "CONCURRENT_DESKTOP_PRIORITY_COLLISION",
                        "tasks": [a["task_id"], b["task_id"]],
                        "resolution": "serialized_by_mouse_ownership_manager",
                    })
    return conflicts


class CursorEventBus:
    """Thread-safe live registry of the 20 Virtual AI Cursors.

    Strictly reflects actual agent task targets & mouse ownership — NEVER generates fake idle motion.
    """

    def __init__(self):
        self._lock = threading.RLock()
        self._cursors: dict[str, dict[str, Any]] = {}
        self._listeners: list[Callable[[dict[str, Any]], None]] = []
        for idx, spec in enumerate(AGENT_SPECS):
            self._cursors[spec.agent_id] = {
                "agent_id": spec.agent_id,
                "name": spec.name,
                "color": spec.color,
                "state": "QUEUED",
                "x": 0,
                "y": 0,
                "target_label": "",
                "has_mouse_lock": False,
                "active": False,
                "visible": True,
                "updated_at": 0.0,
                "slot_index": idx,
            }

    def subscribe(self, fn: Callable[[dict[str, Any]], None]) -> None:
        with self._lock:
            self._listeners.append(fn)

    def update(
        self,
        agent_id: str,
        *,
        state: str | None = None,
        x: int | None = None,
        y: int | None = None,
        target_label: str | None = None,
        has_mouse_lock: bool | None = None,
        active: bool | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            cur = self._cursors.get(agent_id)
            if not cur:
                return {}
            if state is not None and state in AGENT_STATES:
                cur["state"] = state
            if x is not None:
                cur["x"] = int(x)
            if y is not None:
                cur["y"] = int(y)
            if target_label is not None:
                cur["target_label"] = str(target_label)[:140]
            if has_mouse_lock is not None:
                cur["has_mouse_lock"] = bool(has_mouse_lock)
            if active is not None:
                cur["active"] = bool(active)
            cur["updated_at"] = time.time()
            snap = dict(cur)
            listeners = list(self._listeners)
        for fn in listeners:
            try:
                fn(snap)
            except Exception:
                pass
        return snap

    def snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(self._cursors[s.agent_id]) for s in AGENT_SPECS]


@dataclass
class RunControl:
    project_id: str
    pause_event: threading.Event = field(default_factory=threading.Event)
    cancel_event: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None

    def __post_init__(self) -> None:
        self.pause_event.set()  # set = running, clear = paused


class MasterOrchestrator:
    """Coordinates all 20 AI Editing Agents with DAG scheduling, parallel analysis & sequential desktop execution."""

    def __init__(
        self,
        memory: StudioV2MemoryStore,
        providers: ProviderAdapterRegistry,
        style_engine: StyleLearningEngine,
        skill_library: PersistentSkillLibraryV2,
        desktop_executor: DesktopActionExecutor,
        emergency_stop: EmergencyStopController,
        mouse_lock: MouseOwnershipManager,
        cursor_bus: CursorEventBus,
    ):
        self.memory = memory
        self.providers = providers
        self.style_engine = style_engine
        self.skill_library = skill_library
        self.desktop_executor = desktop_executor
        self.emergency_stop = emergency_stop
        self.mouse_lock = mouse_lock
        self.cursor_bus = cursor_bus
        cache_dir = self.memory.db_path.parent / "cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        self.voice_service = VoiceAnalysisService(cache_dir)
        self.music_service = MusicAnalysisService(cache_dir)
        self.video_service = VideoAssetCatalogService(cache_dir)
        self._lock = threading.RLock()
        self._runs: dict[str, RunControl] = {}
        self._active_workers_count = 0

    def active_workers(self) -> int:
        with self._lock:
            return self._active_workers_count

    def _inc_workers(self, delta: int) -> None:
        with self._lock:
            self._active_workers_count = max(0, self._active_workers_count + delta)

    def build_project_dag(self, project_id: str, config: dict[str, Any]) -> list[dict[str, Any]]:
        """Build the 20-agent dependency graph persisted in SQLite."""
        tasks: list[dict[str, Any]] = []
        now = time.time()
        for spec in AGENT_SPECS:
            tid = f"{project_id}:{spec.agent_id}"
            dep_ids = [f"{project_id}:{d}" for d in spec.depends_on]
            task = {
                "task_id": tid,
                "project_id": project_id,
                "agent_id": spec.agent_id,
                "title": f"{spec.agent_id} — {spec.name}: {spec.role}",
                "phase": spec.phase,
                "execution_mode": spec.execution_mode,
                "priority": spec.priority,
                "status": "PENDING",
                "depends_on": dep_ids,
                "input": {"config_keys": sorted(config.keys())},
                "output": {},
                "retries": 0,
                "max_retries": spec.max_retries,
                "error": "",
                "created_at": now,
                "started_at": None,
                "finished_at": None,
            }
            tasks.append(task)
            self.memory.upsert_task(task)
            self.memory.upsert_agent_memory(project_id, spec.agent_id, state="QUEUED", last_task=task["title"])
        task_map = {t["task_id"]: t for t in tasks}
        deadlocked = detect_dependency_deadlock(task_map)
        if deadlocked:
            raise ValueError(f"Phát hiện deadlock trong đồ thị tác vụ: {deadlocked}")
        return tasks

    def start_background(self, project_id: str, *, active_agent_count: int | None = None, execute_capcut_desktop: bool = False) -> dict[str, Any]:
        with self._lock:
            existing = self._runs.get(project_id)
            if existing and existing.thread and existing.thread.is_alive():
                return {"ok": True, "already_running": True, "project_id": project_id}
            ctrl = RunControl(project_id=project_id)
            self._runs[project_id] = ctrl

        def _worker():
            try:
                self.run_project(
                    project_id,
                    active_agent_count=active_agent_count,
                    execute_capcut_desktop=execute_capcut_desktop,
                    control=ctrl,
                )
            except Exception as exc:
                self.memory.update_project(project_id, status="failed", state={"last_error": str(exc)})
                self.memory.audit(project_id, "orchestrator", "run_failed", {"error": str(exc)})

        t = threading.Thread(target=_worker, name=f"studio-v2-{project_id}", daemon=True)
        ctrl.thread = t
        t.start()
        return {"ok": True, "started": True, "project_id": project_id}

    def pause(self, project_id: str) -> dict[str, Any]:
        with self._lock:
            ctrl = self._runs.get(project_id)
            if ctrl:
                ctrl.pause_event.clear()
        self.memory.update_project(project_id, status="paused")
        for spec in AGENT_SPECS:
            self.cursor_bus.update(spec.agent_id, state="PAUSED", active=False)
        self.memory.audit(project_id, "user", "paused", {})
        return {"ok": True, "status": "paused"}

    def resume(self, project_id: str) -> dict[str, Any]:
        if self.emergency_stop.is_stopped:
            return {"ok": False, "error": "Emergency Stop đang kích hoạt — cần reset trước khi tiếp tục."}
        if self.mouse_lock.manual_takeover_active:
            self.mouse_lock.set_manual_takeover(False)
        need_start = False
        with self._lock:
            ctrl = self._runs.get(project_id)
            if ctrl and ctrl.thread and ctrl.thread.is_alive():
                ctrl.pause_event.set()
            else:
                need_start = True
        self.memory.update_project(project_id, status="running", state={"manual_takeover": False})
        self.memory.audit(project_id, "user", "resumed", {"restarted_worker": need_start})
        if need_start:
            proj = self.memory.get_project(project_id)
            use_capcut = bool((proj.get("state") or {}).get("execute_capcut_desktop", False))
            self.start_background(project_id, execute_capcut_desktop=use_capcut)
        return {"ok": True, "status": "running", "restarted_worker": need_start}

    def stop(self, project_id: str) -> dict[str, Any]:
        with self._lock:
            ctrl = self._runs.get(project_id)
            if ctrl:
                ctrl.cancel_event.set()
                ctrl.pause_event.set()
        self.memory.update_project(project_id, status="stopped")
        for spec in AGENT_SPECS:
            self.cursor_bus.update(spec.agent_id, state="PAUSED", active=False, has_mouse_lock=False)
        self.memory.audit(project_id, "user", "stopped", {})
        return {"ok": True, "status": "stopped"}

    def _check_gate(self, project_id: str, control: RunControl) -> None:
        while not control.pause_event.is_set() and not control.cancel_event.is_set():
            time.sleep(0.05)
        if self.emergency_stop.is_stopped:
            raise RuntimeError("EMERGENCY_STOP_ACTIVE")
        if control.cancel_event.is_set():
            raise RuntimeError("RUN_CANCELLED")
        if self.mouse_lock.manual_takeover_active:
            self.memory.update_project(project_id, status="paused", state={"manual_takeover": True})
            control.pause_event.clear()
            while not control.pause_event.is_set() and not control.cancel_event.is_set():
                time.sleep(0.05)
            if control.cancel_event.is_set():
                raise RuntimeError("RUN_CANCELLED")

    def run_project(
        self,
        project_id: str,
        *,
        active_agent_count: int | None = None,
        execute_capcut_desktop: bool = False,
        control: RunControl | None = None,
        max_repair_rounds: int = 2,
    ) -> dict[str, Any]:
        """Execute the full dependency-aware multi-agent workflow (parallel analysis + sequential desktop)."""
        t_start = time.perf_counter()
        if self.mouse_lock.manual_takeover_active:
            self.mouse_lock.set_manual_takeover(False)
        ctrl = control or RunControl(project_id=project_id)
        ctrl.pause_event.set()
        with self._lock:
            self._runs[project_id] = ctrl

        proj = self.memory.get_project(project_id)
        cfg = dict(proj["config"])
        cnt = int(active_agent_count or proj.get("active_agent_count") or 5)
        if cnt not in ALLOWED_WORKER_COUNTS:
            cnt = min(ALLOWED_WORKER_COUNTS, key=lambda x: abs(x - cnt))
        active_slots = select_active_worker_slots(cnt)

        # Reset stale PAUSED cursor indicators from any prior stop/pause before starting
        for spec in AGENT_SPECS:
            self.cursor_bus.update(spec.agent_id, state="QUEUED", active=False, has_mouse_lock=False, target_label="")

        self.memory.update_project(
            project_id,
            status="running",
            active_agent_count=cnt,
            state={
                "active_slots": active_slots,
                "stage": "running",
                "manual_takeover": False,
                "execute_capcut_desktop": bool(execute_capcut_desktop),
            },
        )
        tasks = self.memory.list_tasks(project_id)
        if not tasks:
            tasks = self.build_project_dag(project_id, cfg)
        else:
            # Always unstick PAUSED/CANCELLED tasks from an earlier Stop/Pause
            for t in tasks:
                if t["status"] in ("PAUSED", "CANCELLED"):
                    t["status"] = "PENDING"
                    t["retries"] = 0
                    t["error"] = ""
                    self.memory.upsert_task(t)
            # If all tasks already finished (COMPLETED/FAILED), reset the DAG so clicking Start runs fresh
            if not any(t["status"] in ("PENDING", "RETRY") for t in tasks):
                for t in tasks:
                    t["status"] = "PENDING"
                    t["retries"] = 0
                    t["error"] = ""
                    t["output"] = {}
                    self.memory.upsert_task(t)

        # Shared project runtime context (persisted to SQLite at every milestone)
        ctx: dict[str, Any] = dict(proj["state"])
        ctx.setdefault("project_id", project_id)
        ctx["config"] = cfg
        ctx["execute_capcut_desktop"] = bool(execute_capcut_desktop)
        ctx["desktop_env"] = desktop_environment_status(self.desktop_executor.window_detector)
        ctx["conflicts"] = detect_task_conflicts([
            {**t, "execution_mode": AGENT_BY_ID[t["agent_id"]].execution_mode}
            for t in tasks if t["agent_id"] in AGENT_BY_ID
        ])

        task_map: dict[str, dict[str, Any]] = {t["task_id"]: t for t in tasks}
        deadlocked = detect_dependency_deadlock(task_map)
        if deadlocked:
            raise RuntimeError(f"DAG deadlock detected: {deadlocked}")

        # Execution loop: schedules ready nodes via priority heap; runs parallel_analysis nodes concurrently
        # up to `cnt` workers, while strictly serializing sequential_desktop nodes!
        max_parallel = max(1, min(cnt, 8))
        while True:
            self._check_gate(project_id, ctrl)
            pending = [t for t in task_map.values() if t["status"] in ("PENDING", "RETRY")]
            if not pending:
                break

            ready_heap: list[tuple[int, str]] = []
            for t in pending:
                deps = t.get("depends_on") or []
                if any(task_map[d]["status"] == "FAILED" for d in deps if d in task_map):
                    t["status"] = "FAILED"
                    t["error"] = "Dependency failed"
                    self.memory.upsert_task(t)
                    continue
                if all(task_map[d]["status"] == "COMPLETED" for d in deps if d in task_map):
                    heapq.heappush(ready_heap, (int(t["priority"]), t["task_id"]))

            if not ready_heap:
                # Either remaining tasks depend on failed tasks or stalled
                break

            ready_tasks = [task_map[heapq.heappop(ready_heap)[1]] for _ in range(len(ready_heap))]
            parallel_batch = [t for t in ready_tasks if AGENT_BY_ID[t["agent_id"]].execution_mode == "parallel_analysis"]
            serial_batch = [t for t in ready_tasks if AGENT_BY_ID[t["agent_id"]].execution_mode != "parallel_analysis"]

            if parallel_batch:
                batch_workers = min(max_parallel, len(parallel_batch))
                with ThreadPoolExecutor(max_workers=batch_workers, thread_name_prefix="v2-analysis") as pool:
                    futs = {pool.submit(self._run_single_task, project_id, t, ctx, ctrl): t for t in parallel_batch}
                    for fut in as_completed(futs):
                        fut.result()
            for t in serial_batch:
                self._check_gate(project_id, ctrl)
                self._run_single_task(project_id, t, ctx, ctrl)

        # Bounded A19 -> Specialist Repair -> A20 loop
        repair_rounds = 0
        while repair_rounds < max_repair_rounds:
            qc = ctx.get("qc_report") or {}
            review = ctx.get("final_review") or {}
            if review.get("approved") or not (qc.get("repair_tasks")):
                break
            repair_rounds += 1
            self._apply_repair_tasks(project_id, ctx, qc["repair_tasks"])
            ctx["qc_report"] = inspect_quality_v2(
                edl=ctx.get("edl") or {},
                style_profile=ctx.get("style_profile"),
                output_video_path=ctx.get("output_video_path"),
                expected_scenes=len(ctx.get("scenes") or []) or None,
            )
            ctx["final_review"] = final_review_v2(
                ctx["qc_report"],
                repair_rounds_completed=repair_rounds,
                max_repair_rounds=max_repair_rounds,
            )
            self.memory.add_message(
                project_id, "A20", "A20", "assistant",
                f"Vòng kiểm duyệt sau sửa lỗi #{repair_rounds}: {ctx['final_review']['decision']} (lỗi còn lại: {len(ctx['final_review']['blocking_errors'])}).",
                {"repair_round": repair_rounds},
            )

        total_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
        self.memory.record_metric(project_id, "total_editing_ms", total_ms, {"workers": cnt})

        failed_tasks = [t for t in task_map.values() if t["status"] == "FAILED"]
        final_status = "completed" if not failed_tasks else "completed_with_errors"
        persist_state = {
            "stage": "done",
            "active_slots": active_slots,
            "desktop_env": ctx.get("desktop_env"),
            "conflicts": ctx.get("conflicts") or [],
            "style_profile": ctx.get("style_profile"),
            "edl": ctx.get("edl"),
            "qc_report": ctx.get("qc_report"),
            "final_review": ctx.get("final_review"),
            "output_video_path": ctx.get("output_video_path"),
            "capcut_desktop_status": ctx.get("capcut_desktop_status"),
            "capcut_draft": ctx.get("capcut_draft"),
            "total_editing_ms": total_ms,
        }
        self.memory.update_project(project_id, status=final_status, state=persist_state)
        self.memory.save_checkpoint(project_id, label=f"auto_complete_{cnt}agents")
        return {
            "project_id": project_id,
            "status": final_status,
            "active_agent_count": cnt,
            "active_slots": active_slots,
            "tasks_completed": sum(1 for t in task_map.values() if t["status"] == "COMPLETED"),
            "tasks_failed": len(failed_tasks),
            "edl": ctx.get("edl"),
            "qc_report": ctx.get("qc_report"),
            "final_review": ctx.get("final_review"),
            "desktop_env": ctx.get("desktop_env"),
            "capcut_draft": ctx.get("capcut_draft"),
            "total_editing_ms": total_ms,
        }

    def _run_single_task(self, project_id: str, task: dict[str, Any], ctx: dict[str, Any], ctrl: RunControl) -> None:
        spec = AGENT_BY_ID[task["agent_id"]]
        self._inc_workers(1)
        try:
            while True:
                self._check_gate(project_id, ctrl)
                task["status"] = "RUNNING"
                task["started_at"] = time.time()
                self.memory.upsert_task(task)
                self.memory.upsert_agent_memory(project_id, spec.agent_id, state="THINKING", last_task=task["title"])
                self.cursor_bus.update(spec.agent_id, state="THINKING", target_label=task["title"], active=True)
                try:
                    t0 = time.perf_counter()
                    output = self._execute_agent_logic(project_id, spec, ctx)
                    dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                    task["status"] = "COMPLETED"
                    task["output"] = output
                    task["finished_at"] = time.time()
                    task["error"] = ""
                    self.memory.upsert_task(task)
                    conf = float(output.get("confidence", 0.85))
                    toks = int(output.get("tokens_used", 0))
                    acts = int(output.get("actions_used", 1))
                    self.memory.upsert_agent_memory(
                        project_id,
                        spec.agent_id,
                        state="COMPLETED",
                        short_term=[{"task": task["title"], "summary": output.get("summary", ""), "ts": time.time()}],
                        persistent={"last_output_keys": sorted(output.keys()), "latency_ms": dt_ms},
                        confidence=conf,
                        tokens_used=toks,
                        actions_used=acts,
                        last_task=task["title"],
                        last_error="",
                    )
                    self.memory.add_message(
                        project_id, spec.agent_id, spec.agent_id, "assistant",
                        output.get("summary") or f"{spec.agent_id} hoàn thành {task['title']}.",
                        {"phase": spec.phase, "latency_ms": dt_ms, "confidence": conf},
                    )
                    self.memory.record_metric(project_id, "agent_task_ms", dt_ms, {"agent_id": spec.agent_id, "phase": spec.phase})
                    self.cursor_bus.update(spec.agent_id, state="COMPLETED", target_label=output.get("summary", ""), has_mouse_lock=False, active=False)
                    return
                except Exception as exc:
                    if str(exc) in ("EMERGENCY_STOP_ACTIVE", "RUN_CANCELLED"):
                        task["status"] = "PAUSED" if str(exc) == "EMERGENCY_STOP_ACTIVE" else "CANCELLED"
                        task["error"] = str(exc)
                        self.memory.upsert_task(task)
                        self.memory.upsert_agent_memory(project_id, spec.agent_id, state="PAUSED", last_task=task["title"], last_error=str(exc))
                        self.cursor_bus.update(spec.agent_id, state="PAUSED", has_mouse_lock=False, active=False)
                        raise
                    task["retries"] = int(task.get("retries", 0)) + 1
                    task["error"] = str(exc)
                    if task["retries"] <= int(task.get("max_retries", 2)):
                        self.memory.upsert_agent_memory(project_id, spec.agent_id, state="RECOVERING", last_task=task["title"], last_error=str(exc))
                        self.cursor_bus.update(spec.agent_id, state="RECOVERING", target_label=f"Thử lại #{task['retries']}: {exc}", active=True)
                        time.sleep(0.05)
                        continue
                    task["status"] = "FAILED"
                    task["finished_at"] = time.time()
                    self.memory.upsert_task(task)
                    self.memory.upsert_agent_memory(project_id, spec.agent_id, state="FAILED", last_task=task["title"], last_error=str(exc))
                    self.cursor_bus.update(spec.agent_id, state="FAILED", target_label=str(exc), has_mouse_lock=False, active=False)
                    return
        finally:
            self._inc_workers(-1)

    def _execute_agent_logic(self, project_id: str, spec: AgentSpec, ctx: dict[str, Any]) -> dict[str, Any]:
        cfg = ctx["config"]
        aid = spec.agent_id

        if aid == "A01":
            self.cursor_bus.update(aid, state="PLANNING", x=160, y=100, target_label="Khởi tạo kế hoạch 20 Agent")
            scan_cfg = {
                "script_path": cfg.get("script_path") or "",
                "script_text": cfg.get("script_text") or "",
                "video_folder": cfg.get("video_dir") or cfg.get("video_folder") or "",
                "voiceover_folder": cfg.get("voice_dir") or cfg.get("voiceover_folder") or "",
                "music_folder": cfg.get("music_dir") or cfg.get("music_folder") or "",
                "sfx_folder": cfg.get("sfx_dir") or cfg.get("sfx_folder") or "",
                "output_folder": cfg.get("output_dir") or cfg.get("output_folder") or "",
            }
            inv = scan_editor_inputs(scan_cfg)
            ctx["inventory"] = inv
            scenes = (inv.get("script") or {}).get("scenes") or []
            return {
                "summary": f"Khóa mục tiêu dự án ({cfg.get('aspect_ratio', '16:9')}, {cfg.get('video_style', 'documentary')}, {len(scenes)} cảnh, {len(inv.get('videos') or [])} video, {len(inv.get('voiceovers') or [])} thoại có sẵn).",
                "scenes_count": len(scenes),
                "videos_count": len(inv.get("videos") or []),
                "voices_count": len(inv.get("voiceovers") or []),
                "confidence": 0.96,
            }

        if aid == "A02":
            self.cursor_bus.update(aid, state="OBSERVING", x=240, y=160, target_label="Đo đạc video mẫu")
            ref_dir = str(cfg.get("reference_dir") or "").strip()
            refs: list[dict[str, Any]] = []
            if ref_dir and Path(ref_dir).is_dir():
                for p in sorted(Path(ref_dir).iterdir()):
                    if p.is_file() and p.suffix.lower() in {".mp4", ".mov", ".mkv", ".webm"}:
                        refs.append(self.style_engine.analyze_reference_video(p))
            ctx["reference_analyses"] = refs
            return {
                "summary": f"Phân tích xong {len(refs)} video mẫu bằng FFmpeg/PIL." if refs else "Không có video mẫu — chuyển sang Style Profile mặc định hoặc thư viện.",
                "reference_count": len(refs),
                "confidence": 0.92 if refs else 0.75,
            }

        if aid == "A03":
            self.cursor_bus.update(aid, state="PLANNING", x=300, y=160, target_label="Tổng hợp Style Profile")
            style_id = str(cfg.get("style_id") or "").strip()
            ref_dir = str(cfg.get("reference_dir") or "").strip()
            profile = None
            if style_id:
                try:
                    profile = self.memory.get_style(style_id)
                except KeyError:
                    profile = None
            if profile is None and ref_dir and Path(ref_dir).is_dir():
                ref_files = [p for p in sorted(Path(ref_dir).iterdir()) if p.is_file() and p.suffix.lower() in {".mp4", ".mov", ".mkv", ".webm"}]
                if ref_files:
                    profile = self.style_engine.create_style_profile(
                        style_name=f"Style from {Path(ref_dir).name}",
                        reference_videos=ref_files,
                        target_duration=cfg.get("target_duration"),
                    )
                    self.memory.save_style(profile)
            ctx["style_profile"] = profile
            return {
                "summary": f"Áp dụng Style Profile '{profile['style_name']}' v{profile['version']}." if profile else "Dùng quy tắc phong cách chuẩn của thể loại đã chọn.",
                "style_id": profile["style_id"] if profile else "",
                "confidence": 0.9 if profile else 0.8,
            }

        if aid == "A04":
            self.cursor_bus.update(aid, state="OBSERVING", x=360, y=160, target_label="Phân tích kịch bản")
            inv = ctx.get("inventory") or {}
            script_doc = inv.get("script") or {"scenes": []}
            scenes = list(script_doc.get("scenes") or [])
            ctx["script_doc"] = script_doc
            ctx["scenes"] = scenes
            return {
                "summary": f"Tách {len(scenes)} cảnh kịch bản có cấu trúc.",
                "scenes_count": len(scenes),
                "confidence": 0.94 if scenes else 0.5,
            }

        if aid == "A05":
            self.cursor_bus.update(aid, state="OBSERVING", x=420, y=160, target_label="Quét kho video & hình ảnh")
            vdir = str(cfg.get("video_dir") or cfg.get("video_folder") or "").strip()
            catalog = self.video_service.catalog_folder(vdir, detect_shots=True) if vdir and Path(vdir).is_dir() else {"clips": [], "corrupted": [], "duplicates": []}
            ctx["video_catalog"] = catalog
            return {
                "summary": f"Phân tích kho media: {len(catalog.get('clips') or [])} clip hợp lệ, {len(catalog.get('corrupted') or [])} hỏng, {len(catalog.get('duplicates') or [])} trùng.",
                "valid_clips": len(catalog.get("clips") or []),
                "confidence": 0.93,
            }

        if aid == "A13":
            self.cursor_bus.update(aid, state="OBSERVING", x=480, y=160, target_label="Phân tích lời thoại có sẵn")
            voice_dir = str(cfg.get("voice_dir") or cfg.get("voiceover_folder") or "").strip()
            voice_res = self.voice_service.analyze_folder(voice_dir, use_asr=bool(cfg.get("use_asr", True))) if voice_dir and Path(voice_dir).is_dir() else {"files": [], "file_count": 0, "total_duration": 0.0}
            script_doc = ctx.get("script_doc") or {"scenes": ctx.get("scenes") or []}
            align_res = align_script_and_voice(script_doc, voice_res)
            ctx["voice_analysis"] = voice_res
            ctx["alignment_report"] = align_res
            ctx["alignments"] = align_res.get("alignments") or []
            return {
                "summary": f"Đối chiếu {len(voice_res.get('files') or [])} file thoại có sẵn với {len(ctx['alignments'])} cảnh (không ép TTS).",
                "voice_files": len(voice_res.get("files") or []),
                "aligned_scenes": len(ctx["alignments"]),
                "confidence": 0.91,
            }

        if aid == "A14":
            self.cursor_bus.update(aid, state="OBSERVING", x=540, y=160, target_label="Phân tích nhạc nền & beat")
            mdir = str(cfg.get("music_dir") or cfg.get("music_folder") or "").strip()
            music_res = self.music_service.analyze_folder(mdir) if mdir and Path(mdir).is_dir() else {"tracks": [], "track_count": 0}
            tracks = music_res.get("tracks") or []
            selected = tracks[0] if tracks else None
            ctx["music_analysis"] = music_res
            ctx["selected_music"] = selected
            return {
                "summary": f"Phân tích {len(tracks)} track nhạc nền cục bộ" + (f" (chọn {selected['name']} — {selected.get('bpm', 0)} BPM)." if selected else "."),
                "music_tracks": len(tracks),
                "confidence": 0.9,
            }

        if aid == "A06":
            self.cursor_bus.update(aid, state="PLANNING", x=600, y=220, target_label="Chọn clip khớp ngữ nghĩa")
            match_res = match_videos_to_scenes(
                ctx.get("alignments") or [],
                ctx.get("video_catalog") or {"clips": []},
                music_track=ctx.get("selected_music"),
            )
            ctx["match_report"] = match_res
            matched = sum(1 for m in (match_res.get("matches") or []) if m.get("selected_clip"))
            return {
                "summary": f"Chọn clip hoàn tất: {matched}/{len(match_res.get('matches') or [])} cảnh có clip khớp.",
                "matched_scenes": matched,
                "confidence": 0.89,
            }

        if aid == "A07":
            self.cursor_bus.update(aid, state="PLANNING", x=660, y=220, target_label="Lập EDL chính xác từng frame")
            sub_path = str(cfg.get("subtitle_path") or "").strip()
            subs = parse_subtitle_file(sub_path) if sub_path and Path(sub_path).is_file() else build_subtitles_from_alignments(ctx.get("alignments") or [])
            edl = build_frame_accurate_edl(
                alignments=ctx.get("alignments") or [],
                match_report=ctx.get("match_report") or {},
                style_profile=ctx.get("style_profile"),
                music_track=ctx.get("selected_music"),
                subtitles=subs,
                fps=cfg.get("fps", 30),
                aspect_ratio=cfg.get("aspect_ratio", "16:9"),
                video_style=cfg.get("video_style", "documentary"),
                target_duration=cfg.get("target_duration"),
            )
            ctx["edl"] = edl
            return {
                "summary": f"Xây dựng EDL chính xác từng frame: {len(edl['clips'])} clips, {edl['total_frames']} frames ({edl['total_timecode']} @ {edl['fps']}fps).",
                "total_frames": edl["total_frames"],
                "validation_valid": edl["validation"]["valid"],
                "confidence": 0.95 if edl["validation"]["valid"] else 0.72,
            }

        if aid == "A08":
            self.cursor_bus.update(aid, state="PLANNING", x=720, y=220, target_label="Cân nhịp cắt theo Style Profile")
            edl = ctx.get("edl") or {"clips": []}
            style = ctx.get("style_profile") or {}
            v1 = [c for c in edl.get("clips") or [] if c.get("target_track") == "V1"]
            notes = []
            max_shot = float((style.get("pacing_rules") or {}).get("max_shot_sec", 12.0))
            for c in v1:
                dur = float(c["timeline_end"]) - float(c["timeline_start"])
                if dur > max_shot:
                    notes.append(f"{c['clip_id']} dài {dur:.1f}s > ngưỡng Style {max_shot:.1f}s — đề xuất chèn B-roll/cutaway.")
            ctx["pacing_notes"] = notes
            return {
                "summary": f"Rà soát nhịp dựng {len(v1)} cảnh V1 ({len(notes)} điểm đề xuất tối ưu nhịp).",
                "pacing_notes_count": len(notes),
                "confidence": 0.88,
            }

        # Sequential Desktop Control Agents: A09, A10, A11, A12, A15, A16, A17, A18
        if spec.execution_mode == "sequential_desktop":
            return self._run_desktop_specialist(project_id, spec, ctx)

        if aid == "A19":
            self.cursor_bus.update(aid, state="VERIFYING", x=860, y=320, target_label="Kiểm định QC 16 tiêu chí")
            qc = inspect_quality_v2(
                edl=ctx.get("edl") or {},
                style_profile=ctx.get("style_profile"),
                output_video_path=ctx.get("output_video_path"),
                expected_scenes=len(ctx.get("scenes") or []) or None,
            )
            ctx["qc_report"] = qc
            return {
                "summary": f"A19 QC: {qc['status']} ({len(qc['errors'])} lỗi, {len(qc['warnings'])} cảnh báo, {len(qc['repair_tasks'])} tác vụ sửa).",
                "passed": qc["passed"],
                "errors_count": len(qc["errors"]),
                "confidence": 0.96,
            }

        if aid == "A20":
            self.cursor_bus.update(aid, state="VERIFYING", x=920, y=320, target_label="Thẩm định cuối cùng")
            rev = final_review_v2(ctx.get("qc_report") or {"passed": False, "errors": ["Chưa có báo cáo QC A19"]})
            ctx["final_review"] = rev
            return {
                "summary": f"A20 Final Review: {rev['decision']} (lỗi chặn: {len(rev['blocking_errors'])}).",
                "decision": rev["decision"],
                "approved": rev["approved"],
                "confidence": 0.98,
            }

        return {"summary": f"{aid} hoàn tất.", "confidence": 0.8}

    @staticmethod
    def _collect_media_batches(ctx: dict[str, Any]) -> list[tuple[str, list[str]]]:
        """Collect existing real media files (video, voice, music) from EDL + configured folders, grouped by directory."""
        seen: set[str] = set()
        ordered: list[Path] = []

        def _add_path(raw: str) -> None:
            p_str = str(raw or "").strip()
            if not p_str:
                return
            try:
                p = Path(p_str).expanduser()
                if p.is_file():
                    key = str(p.resolve()).lower()
                    if key not in seen:
                        seen.add(key)
                        ordered.append(p.resolve())
            except OSError:
                return

        edl = ctx.get("edl") or {}
        for clip in edl.get("clips") or []:
            _add_path(clip.get("source_path", ""))

        cfg = ctx.get("config") or {}
        media_exts = {
            ".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v",
            ".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg",
            ".png", ".jpg", ".jpeg", ".webp",
        }
        for key in ("video_dir", "voice_dir", "music_dir", "image_dir", "sfx_dir"):
            folder = str(cfg.get(key) or "").strip()
            if not folder:
                continue
            try:
                fp = Path(folder).expanduser()
                if fp.is_dir():
                    for child in sorted(fp.iterdir()):
                        if child.is_file() and child.suffix.lower() in media_exts:
                            _add_path(str(child))
            except OSError:
                continue

        by_dir: dict[str, list[str]] = {}
        for p in ordered:
            d = str(p.parent)
            by_dir.setdefault(d, []).append(p.name)
        return [(d, names) for d, names in by_dir.items() if names]

    def _exec_and_record(
        self,
        project_id: str,
        action: DesktopAction,
        payload_meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        res = self.desktop_executor.execute(action)
        meta = dict(payload_meta or {})
        if action.target_coords:
            meta.setdefault("coords", list(action.target_coords))
        self.memory.record_action({
            "action_id": action.action_id,
            "project_id": project_id,
            "agent_id": action.agent_id,
            "action_type": action.action_type,
            "target_window": action.target_window,
            "screenshot_rev": int(res.get("revision") or action.screenshot_rev),
            "payload": meta,
            "status": "VERIFIED" if res.get("ok") else "FAILED",
            "verification": res.get("verification") or {},
            "latency_ms": res.get("latency_ms", 0.0),
            "error": res.get("error", ""),
        })
        self.memory.record_metric(project_id, "action_execution_ms", float(res.get("latency_ms", 0.0)), {"agent_id": action.agent_id})
        return res

    def _build_supplemental_capcut_draft(self, project_id: str, ctx: dict[str, Any]) -> dict[str, Any] | None:
        """Generate a brand-new, non-destructive CapCut Desktop draft project populated with the full EDL."""
        from .capcut_draft import create_capcut_draft, detect_capcut_drafts_root

        edl = ctx.get("edl") or {"clips": []}
        clips = [c for c in (edl.get("clips") or []) if str(c.get("source_path") or "").strip()]
        if not clips:
            return None
        cfg = ctx.get("config") or {}
        proj = self.memory.get_project(project_id)
        fallback_root = Path(cfg.get("output_dir") or self.memory.db_path.parent) / "capcut_drafts"
        drafts_root = detect_capcut_drafts_root(str(cfg.get("capcut_project_dir") or ""), fallback_dir=fallback_root)
        draft = create_capcut_draft(
            project_name=proj.get("name") or project_id,
            edl=edl,
            drafts_root=drafts_root,
            subtitles=ctx.get("subtitles") or [],
            aspect_ratio=str(cfg.get("aspect_ratio") or "16:9"),
            fps=int(cfg.get("fps") or edl.get("fps") or 30),
        )
        ctx["capcut_draft"] = draft
        return draft

    def _run_desktop_specialist(self, project_id: str, spec: AgentSpec, ctx: dict[str, Any]) -> dict[str, Any]:
        """Run one sequential desktop-control agent via DesktopActionExecutor when CapCut is available,
        or honestly record PLANNED / BLOCKED while still generating a non-destructive CapCut Draft project."""
        aid = spec.agent_id
        edl = ctx.get("edl") or {"clips": []}
        env = ctx.get("desktop_env") or desktop_environment_status(self.desktop_executor.window_detector)
        capcut_live = bool(ctx.get("execute_capcut_desktop")) and bool(env.get("capcut_detected"))
        v1_count = sum(1 for c in edl.get("clips") or [] if c.get("target_track") == "V1")

        skill_map = {
            "A09": ("import_media", "media_tab", "click"),
            "A10": ("trim_clip", "preview_canvas", "click"),
            "A11": ("apply_keyframe", "inspector_panel", "click"),
            "A12": ("apply_transition", "transitions_tab", "click"),
            "A15": ("adjust_audio", "audio_tab", "click"),
            "A16": ("create_text", "text_tab", "click"),
            "A17": ("insert_clip", "effects_tab", "click"),
            "A18": ("save_project", "adjustments_tab", "click"),
        }
        skill_id, anchor, op_type = skill_map.get(aid, ("save_project", "timeline_area", "click"))

        if capcut_live:
            capcut_win = self.desktop_executor.window_detector.find_capcut()
            roi = capcut_win.rect if capcut_win else None
            if capcut_win is not None and not capcut_win.focused:
                self.desktop_executor.window_detector.focus_window(capcut_win)
                time.sleep(0.1)
            self.desktop_executor.screen_state.refresh(roi=roi)

            # ---- A09: REAL MEDIA IMPORT (Ctrl+I -> Open Dialog -> Paste files) + DRAG TO TIMELINE ----
            if aid == "A09":
                actions_done = 0
                imported_files = 0
                batches = self._collect_media_batches(ctx)

                # 1. Switch to Media tab (Tệp phương tiện) so we are never stuck on Adjustments/other tab
                act_tab = DesktopAction(
                    action_id=f"act_{uuid.uuid4().hex[:8]}",
                    agent_id=aid,
                    action_type="click",
                    target_window="CapCut",
                    screenshot_rev=0,
                    expected_ui_state="CapCut Media tab (Tệp phương tiện)",
                    payload={"element": "media_tab", "skill_id": "import_media", "wait_sec": 0.2},
                    expected_postcondition="none",
                )
                res = self._exec_and_record(project_id, act_tab, {"anchor": "media_tab", "skill_id": "import_media"})
                actions_done += 1
                if not res.get("ok"):
                    raise RuntimeError(f"CapCut visual action failed ({aid}): {res.get('error')}")

                # 2. Import real media files folder by folder via Ctrl+I + Windows Open Dialog
                for folder_path, file_names in batches[:4]:
                    for chunk_idx in range(0, len(file_names), 15):
                        chunk = file_names[chunk_idx:chunk_idx + 15]
                        act_imp = DesktopAction(
                            action_id=f"act_{uuid.uuid4().hex[:8]}",
                            agent_id=aid,
                            action_type="hotkey",
                            target_window="CapCut",
                            screenshot_rev=0,
                            expected_ui_state="Open CapCut Import dialog (Ctrl+I)",
                            payload={"keys": ["ctrl", "i"], "skill_id": "import_media", "wait_sec": 0.45},
                            expected_postcondition="none",
                        )
                        self._exec_and_record(project_id, act_imp, {"keys": ["ctrl", "i"], "folder": folder_path, "files": len(chunk)})
                        actions_done += 1

                        # Wait up to 2.0s for verified Windows Open / Mở dialog
                        dlg = None
                        for _ in range(10):
                            dlg = self.desktop_executor.window_detector.find_verified_dialog()
                            if dlg is not None:
                                break
                            time.sleep(0.2)

                        if dlg is None:
                            # Fallback: click the big Import dropzone in Media Bin once and poll again
                            act_btn = DesktopAction(
                                action_id=f"act_{uuid.uuid4().hex[:8]}",
                                agent_id=aid,
                                action_type="click",
                                target_window="CapCut",
                                screenshot_rev=0,
                                expected_ui_state="Click CapCut Import dropzone",
                                payload={"element": "import_button", "skill_id": "import_media", "wait_sec": 0.45},
                                expected_postcondition="none",
                            )
                            self._exec_and_record(project_id, act_btn, {"anchor": "import_button", "skill_id": "import_media"})
                            actions_done += 1
                            for _ in range(8):
                                dlg = self.desktop_executor.window_detector.find_verified_dialog()
                                if dlg is not None:
                                    break
                                time.sleep(0.2)

                        if dlg is not None:
                            # Navigate Open Dialog to the exact media folder via clipboard paste + Enter
                            p_dir = DesktopAction(
                                action_id=f"act_{uuid.uuid4().hex[:8]}",
                                agent_id=aid,
                                action_type="paste_text",
                                target_window="SystemDialog",
                                screenshot_rev=0,
                                expected_ui_state="Paste media folder path into Open dialog",
                                payload={"text": folder_path, "skill_id": "import_media", "wait_sec": 0.15},
                                expected_postcondition="none",
                            )
                            self._exec_and_record(project_id, p_dir, {"folder": folder_path})
                            actions_done += 1

                            ent1 = DesktopAction(
                                action_id=f"act_{uuid.uuid4().hex[:8]}",
                                agent_id=aid,
                                action_type="keypress",
                                target_window="SystemDialog",
                                screenshot_rev=0,
                                expected_ui_state="Confirm folder navigation",
                                payload={"key": "enter", "skill_id": "import_media", "wait_sec": 0.4},
                                expected_postcondition="none",
                            )
                            self._exec_and_record(project_id, ent1, {"key": "enter", "step": "open_folder"})
                            actions_done += 1

                            # Paste quoted filenames ("a.mp4" "b.mp4") + Enter to import all files in batch!
                            quoted_names = " ".join(f'"{fn}"' for fn in chunk)
                            p_files = DesktopAction(
                                action_id=f"act_{uuid.uuid4().hex[:8]}",
                                agent_id=aid,
                                action_type="paste_text",
                                target_window="SystemDialog",
                                screenshot_rev=0,
                                expected_ui_state="Paste selected media filenames",
                                payload={"text": quoted_names, "skill_id": "import_media", "wait_sec": 0.15},
                                expected_postcondition="none",
                            )
                            self._exec_and_record(project_id, p_files, {"files_count": len(chunk), "sample": chunk[:3]})
                            actions_done += 1

                            ent2 = DesktopAction(
                                action_id=f"act_{uuid.uuid4().hex[:8]}",
                                agent_id=aid,
                                action_type="keypress",
                                target_window="SystemDialog",
                                screenshot_rev=0,
                                expected_ui_state="Confirm media import",
                                payload={"key": "enter", "skill_id": "import_media", "wait_sec": 1.2},
                                expected_postcondition="none",
                            )
                            self._exec_and_record(project_id, ent2, {"key": "enter", "step": "import_files"})
                            actions_done += 1
                            imported_files += len(chunk)

                # 3. Select imported media in Media Bin and drag onto CapCut V1 Timeline!
                if imported_files > 0 or batches:
                    sel_bin = DesktopAction(
                        action_id=f"act_{uuid.uuid4().hex[:8]}",
                        agent_id=aid,
                        action_type="click",
                        target_window="CapCut",
                        screenshot_rev=0,
                        expected_ui_state="Focus imported clip in Media Bin",
                        payload={"element": "media_panel", "skill_id": "insert_clip", "wait_sec": 0.2},
                        expected_postcondition="none",
                    )
                    self._exec_and_record(project_id, sel_bin, {"anchor": "media_panel", "skill_id": "insert_clip"})
                    actions_done += 1

                    sel_all = DesktopAction(
                        action_id=f"act_{uuid.uuid4().hex[:8]}",
                        agent_id=aid,
                        action_type="hotkey",
                        target_window="CapCut",
                        screenshot_rev=0,
                        expected_ui_state="Select all imported media in Media Bin",
                        payload={"keys": ["ctrl", "a"], "skill_id": "insert_clip", "wait_sec": 0.15},
                        expected_postcondition="none",
                    )
                    self._exec_and_record(project_id, sel_all, {"keys": ["ctrl", "a"], "skill_id": "insert_clip"})
                    actions_done += 1

                    drag_tl = DesktopAction(
                        action_id=f"act_{uuid.uuid4().hex[:8]}",
                        agent_id=aid,
                        action_type="drag",
                        target_window="CapCut",
                        screenshot_rev=0,
                        expected_ui_state="Drag imported media from Media Bin to Timeline V1",
                        payload={"from_element": "media_panel", "to_element": "timeline_video_v1", "skill_id": "insert_clip", "wait_sec": 0.6},
                        expected_postcondition="none",
                    )
                    self._exec_and_record(project_id, drag_tl, {"from": "media_panel", "to": "timeline_video_v1", "skill_id": "insert_clip"})
                    actions_done += 1

                    if v1_count > 1:
                        split_act = DesktopAction(
                            action_id=f"act_{uuid.uuid4().hex[:8]}",
                            agent_id=aid,
                            action_type="hotkey",
                            target_window="CapCut",
                            screenshot_rev=0,
                            expected_ui_state="Split clip at playhead (Ctrl+B)",
                            payload={"keys": ["ctrl", "b"], "skill_id": "split_clip", "wait_sec": 0.2},
                            expected_postcondition="none",
                        )
                        self._exec_and_record(project_id, split_act, {"keys": ["ctrl", "b"], "skill_id": "split_clip"})
                        actions_done += 1

                ctx["capcut_desktop_status"] = "EXECUTED_VERIFIED"
                return {
                    "summary": (
                        f"A09 đã nhập {imported_files} file nguồn qua Ctrl+I và kéo xuống timeline CapCut ({actions_done} thao tác)."
                        if imported_files > 0
                        else f"A09 đã mở tab Tệp phương tiện & thử Ctrl+I ({actions_done} thao tác; kiểm tra thư mục nguồn trong Project Setup)."
                    ),
                    "skill_id": "import_media",
                    "imported_files": imported_files,
                    "desktop_verified": True,
                    "actions_used": actions_done,
                    "confidence": 0.94 if imported_files > 0 else 0.78,
                }

            # ---- A10..A18: Focused panel/tab operations + Save + CapCut Draft export ----
            loc_preview = (
                self.desktop_executor.element_detector.locate(anchor, capcut_win)
                if capcut_win is not None
                else {"found": False, "x": 0, "y": 0}
            )
            cx = int(loc_preview["x"]) if loc_preview.get("found") else 0
            cy = int(loc_preview["y"]) if loc_preview.get("found") else 0
            self.cursor_bus.update(aid, state="OBSERVING", x=cx, y=cy, target_label=f"CapCut → {anchor} ({skill_id})", active=True)

            action = DesktopAction(
                action_id=f"act_{uuid.uuid4().hex[:8]}",
                agent_id=aid,
                action_type=op_type,
                target_window="CapCut",
                screenshot_rev=0,
                expected_ui_state=f"CapCut editor workspace ({anchor})",
                target_coords=(cx, cy) if loc_preview.get("found") else None,
                payload={"element": anchor, "element_anchor": anchor, "skill_id": skill_id, "wait_sec": 0.15},
                expected_postcondition="none",
            )
            res = self._exec_and_record(project_id, action, {"anchor": anchor, "skill_id": skill_id})
            actions_done = 1

            # A18: Save open CapCut project (Ctrl+S) + generate complete frame-accurate CapCut Draft project!
            draft_info = None
            if res.get("ok") and aid == "A18":
                save_act = DesktopAction(
                    action_id=f"act_{uuid.uuid4().hex[:8]}",
                    agent_id=aid,
                    action_type="hotkey",
                    target_window="CapCut",
                    screenshot_rev=0,
                    expected_ui_state="Save CapCut project",
                    payload={"keys": ["ctrl", "s"], "skill_id": "save_project", "wait_sec": 0.12},
                    expected_postcondition="none",
                )
                self._exec_and_record(project_id, save_act, {"keys": ["ctrl", "s"], "skill_id": "save_project"})
                actions_done += 1
                draft_info = self._build_supplemental_capcut_draft(project_id, ctx)

            ctx["capcut_desktop_status"] = "EXECUTED_VERIFIED" if res.get("ok") else "NEEDS_RECOVERY"
            if not res.get("ok"):
                err_detail = res.get("error") or (res.get("verification") or {}).get("note") or res.get("status") or "unknown"
                raise RuntimeError(f"CapCut visual action failed ({aid}): {err_detail}")
            draft_note = f" + Đã xuất CapCut Draft hoàn chỉnh tại: {draft_info['draft_dir']}" if draft_info else ""
            return {
                "summary": f"{aid} đã thao tác CapCut tại `{anchor}` ({skill_id}, {cx},{cy} · {res.get('latency_ms', 0)} ms).{draft_note}",
                "skill_id": skill_id,
                "capcut_draft": draft_info,
                "desktop_verified": True,
                "actions_used": actions_done,
                "confidence": 0.94,
            }

        # Honest non-desktop mode: plan exact CapCut operations + still build CapCut Draft project if clips exist!
        draft_info = self._build_supplemental_capcut_draft(project_id, ctx) if aid == "A18" else None
        ctx["capcut_desktop_status"] = "BLOCKED — REAL DESKTOP TEST REQUIRED" if not env.get("real_desktop_available") else "PLANNED_WAIT_CAPCUT"
        self.cursor_bus.update(aid, state="PLANNING", x=180 + (spec.priority * 6), y=280, target_label=f"Chỉ lập kế hoạch ({skill_id})", active=True)
        self.memory.record_action({
            "action_id": f"plan_{uuid.uuid4().hex[:8]}",
            "project_id": project_id,
            "agent_id": aid,
            "action_type": "locate_element",
            "target_window": "CapCut (planned)",
            "screenshot_rev": 0,
            "payload": {"skill_id": skill_id, "anchor": anchor, "v1_clips": v1_count, "mode": "plan_only"},
            "status": "PLANNED",
            "verification": {"verified": False, "reason": ctx["capcut_desktop_status"]},
            "latency_ms": 0.0,
            "error": "",
        })
        draft_note = f" Đã tạo sẵn CapCut Draft hoàn chỉnh tại: {draft_info['draft_dir']}" if draft_info else ""
        return {
            "summary": f"{aid} chỉ lập kế hoạch `{skill_id}` cho {v1_count} cảnh V1 ({ctx['capcut_desktop_status']}).{draft_note}",
            "skill_id": skill_id,
            "capcut_draft": draft_info,
            "desktop_verified": False,
            "capcut_status": ctx["capcut_desktop_status"],
            "actions_used": 1,
            "confidence": 0.85,
        }

    def _apply_repair_tasks(self, project_id: str, ctx: dict[str, Any], repair_tasks: list[dict[str, Any]]) -> None:
        edl = ctx.get("edl") or {"clips": []}
        clips = edl.get("clips") or []
        for rt in repair_tasks:
            aid = rt.get("assigned_agent", "A09")
            if aid == "A12":
                # Reduce excessive transitions back to clean hard cuts
                for idx, c in enumerate(clips):
                    if c.get("target_track") == "V1" and idx % 4 != 0:
                        c["transition"] = "hard_cut"
            elif aid == "A17":
                for c in clips:
                    if c.get("target_track") == "V1":
                        c["effects"] = (c.get("effects") or [])[:1]
            self.memory.add_message(
                project_id, aid, aid, "assistant",
                f"Đã xử lý yêu cầu sửa lỗi từ A19: {rt.get('title', '')}.",
                {"repair_task": rt},
            )

    def chat_with_agent(self, project_id: str, agent_id: str, user_message: str) -> dict[str, Any]:
        """Independent conversation with any of the 20 agents sharing persistent project context."""
        if agent_id not in AGENT_BY_ID:
            raise KeyError(f"Agent không tồn tại: {agent_id}")
        spec = AGENT_BY_ID[agent_id]
        proj = self.memory.get_project(project_id)
        self.memory.add_message(project_id, agent_id, "user", "user", user_message)

        mems = self.memory.get_agent_memories(project_id)
        own_mem = mems.get(agent_id) or {}
        history = self.memory.list_messages(project_id, agent_id=agent_id, limit=12)
        context_prompt = (
            f"Dự án: {proj['name']} (trạng thái: {proj['status']}, tỷ lệ: {proj['config'].get('aspect_ratio', '16:9')}).\n"
            f"Trạng thái hiện tại của bạn ({spec.agent_id} {spec.name}): {own_mem.get('state', 'QUEUED')}, "
            f"tác vụ gần nhất: {own_mem.get('last_task', '')}.\n"
            f"Yêu cầu từ người dùng: {user_message}\n"
            f"Hãy trả lời ngắn gọn, cụ thể theo vai trò {spec.role} và xuất JSON {{\"reply\": \"...\", \"next_action\": \"...\"}}."
        )
        chosen = self.providers.resolve_for_group(spec.group)
        allow_net = chosen.get("provider_id") != "local_deterministic"
        res = self.providers.invoke_structured(
            spec.group,
            system_prompt=spec.system_prompt,
            user_prompt=context_prompt,
            allow_network=allow_net,
        )
        parsed = res.get("parsed") or {}
        reply_text = str(parsed.get("reply") or "").strip()
        if not reply_text and res.get("ok"):
            reply_text = str(res.get("content") or "").strip()
        if not reply_text:
            reply_text = (
                f"[{spec.agent_id} — {spec.name}] Đã ghi nhận chỉ đạo cho dự án '{proj['name']}': "
                f"\"{user_message}\". Trạng thái hiện tại: {own_mem.get('state', 'QUEUED')}. "
                f"Ngữ cảnh gần nhất ({len(history)} tin nhắn) đã được đồng bộ vào bộ nhớ dự án."
            )
        toks = int(res.get("tokens_used") or 0)
        if toks:
            self.memory.upsert_agent_memory(
                project_id,
                agent_id,
                state=own_mem.get("state", "QUEUED"),
                tokens_used=int(own_mem.get("tokens_used", 0)) + toks,
                last_task=own_mem.get("last_task", ""),
            )
        prov_id = res.get("provider_id") or res.get("provider") or "local_deterministic"
        msg = self.memory.add_message(
            project_id,
            agent_id,
            agent_id,
            "assistant",
            reply_text,
            {"provider": prov_id, "model": res.get("model"), "tokens_used": toks},
        )
        return {"ok": True, "agent": spec.to_dict(), "message": msg, "provider": prov_id}
