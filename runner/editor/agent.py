"""Sửa video bằng Agent CLI (Codex / Claude Code).

Cách chạy:
1. App tạo thư mục làm việc riêng cho dự án: <data>/editor/agent/<project_id>/ gồm
   - AGENTS.md (Codex) + CLAUDE.md (Claude Code): luật + bảng thao tác được phép,
   - project.json: kịch bản, đối chiếu thoại, kho video, timeline (clip_id), cảnh báo, QC gần nhất,
   - request.md: yêu cầu của người dùng.
2. Gọi `codex exec` hoặc `claude -p` trong thư mục đó. Agent đọc dữ liệu (có thể trích khung hình bằng ffmpeg vào frames/
   để xem), rồi ghi edit_ops.json = {"summary": "...", "ops": [...]}.
3. Chạy xong, app kiểm tra và áp lô thao tác lên timeline (tất cả hoặc không, 1 bước Undo). Agent không bao giờ được tự
   render hay sửa / xóa file nguồn: mọi thay đổi chỉ đi qua bộ thao tác JSON của app.
"""
from __future__ import annotations

import json
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from .ops import ops_reference

CLAUDE_EDITOR_TOOLS = ",".join(["Read", "Write", "Edit", "Glob", "Grep", "TodoWrite"] + [
    f"Bash({cmd}:*)" for cmd in ("ffprobe", "ffmpeg", "python", "python3", "py", "ls", "dir", "mkdir", "cat", "type", "head", "tail")])

RULES = """# HanaMedia AI Video Editor — Agent sửa timeline

Bạn là biên tập viên dựng phim. Nhiệm vụ: đọc `request.md` (yêu cầu của người dùng) và `project.json` (dữ liệu dự án),
rồi ghi kế hoạch sửa vào **`edit_ops.json`** trong thư mục này. App HanaMedia sẽ kiểm tra và áp các thao tác đó.

## Luật bắt buộc
1. CHỈ ghi file trong thư mục này (`edit_ops.json`, và ảnh khung hình trong `frames/` nếu cần xem hình).
2. KHÔNG sửa, ghi đè, đổi tên hay xóa bất kỳ file video / âm thanh nguồn nào. KHÔNG tự render video.
3. Chỉ dùng `clip_id`, `scene_id`, tên file có thật trong `project.json`. Không bịa id.
4. Không cắt chữ trong lời thoại, không đổi tốc độ lời thoại (track A1). Muốn bỏ thoại của cảnh thì dùng `delete_scene`.
5. Mỗi lô tối đa 200 thao tác; lỗi ở 1 thao tác thì cả lô bị bỏ — kiểm tra kỹ trước khi ghi.
6. Thiếu thông tin để làm đúng yêu cầu → vẫn ghi `edit_ops.json` với `"ops": []` và giải thích trong `summary`.

## Xem hình (tùy chọn)
Muốn xem 1 clip trông thế nào: `ffmpeg -ss <giây> -i "<đường dẫn clip>" -frames:v 1 frames/<tên>.jpg` rồi đọc ảnh đó.

## Định dạng edit_ops.json
```json
{
  "summary": "Giải thích ngắn bằng tiếng Việt: đã đổi gì và vì sao",
  "ops": [
    {"op": "replace", "clip_id": "clip_ab12cd34", "source": "canh_05_ho.mp4", "source_in": 0, "source_out": 6.5},
    {"op": "move_scene", "scene_id": "SCENE_004", "index": 1},
    {"op": "transition", "clip_id": "clip_ef56ab78", "type": "dip_to_black"},
    {"op": "track", "track_id": "A2", "volume_db": -20}
  ]
}
```

## Thao tác được phép
{OPS}

## Ghi chú dữ liệu
- Thời gian tính bằng giây. `source_in/source_out`: vị trí trên file nguồn; `timeline_in/timeline_out`: vị trí trong phim.
- V1 = hình chính, V2 = B-roll nối tiếp của cùng cảnh, A1 = thoại, A2 = nhạc nền, A3 = âm thanh gốc video, A4 = SFX.
- Khi sửa hình (trim, xóa, dời cảnh…), app tự dời thoại / nhạc / SFX của cảnh theo — không cần sửa tay track âm thanh.
- Cảnh `MISSING ASSET` chưa có video: dùng `replace` với một clip trong `video_catalog` (ưu tiên clip `used: false`).
- `match_candidates` liệt kê các clip điểm cao nhất cho từng cảnh (để chọn clip thay thế hợp nội dung).
"""


def rules_text() -> str:
    return RULES.replace("{OPS}", ops_reference())


def _clip_row(tid: str, c: dict[str, Any]) -> dict[str, Any]:
    row = {
        "track": tid,
        "clip_id": c.get("clip_id"),
        "scene_id": c.get("scene_id"),
        "source": c.get("source", ""),
        "source_in": c.get("source_in"),
        "source_out": c.get("source_out"),
        "timeline_in": c.get("timeline_in"),
        "timeline_out": c.get("timeline_out"),
    }
    for key in ("status", "transition", "speed_factor", "freeze_tail_sec", "gain_db", "confidence", "reason"):
        if key in c:
            row[key] = c[key]
    return row


def build_context(project: dict[str, Any]) -> dict[str, Any]:
    """Dữ liệu gọn cho Agent đọc (không chép nguyên báo cáo phân tích nặng)."""
    tl = project.get("timeline") or {}
    tracks = tl.get("tracks") or {}
    used = {str(c.get("source")) for tid in ("V1", "V2", "V3") for c in (tracks.get(tid) or {}).get("clips") or []}
    catalog = []
    for c in (project.get("video_catalog") or {}).get("clips") or []:
        catalog.append({
            "name": c.get("name"), "path": c.get("path"), "duration": c.get("duration"),
            "resolution": f"{c.get('width', 0)}x{c.get('height', 0)}", "aspect_ratio": c.get("aspect_ratio"),
            "description": c.get("semantic_description", ""), "shot_boundaries": c.get("shot_boundaries", [])[:20],
            "corrupted": bool(c.get("corrupted")), "duplicate_of": c.get("duplicate_of", ""),
            "visual_quality": c.get("visual_quality"), "used": c.get("path") in used,
        })
    scenes = []
    for a in (project.get("alignment_report") or {}).get("alignments") or []:
        scenes.append({
            "scene_id": a.get("scene_id"), "ordinal": a.get("ordinal"), "chapter": a.get("chapter"),
            "script_text": a.get("script_text", ""), "prompt": a.get("prompt", ""),
            "voice_duration": a.get("duration"), "voice_confidence": a.get("confidence"),
            "needs_confirmation": a.get("needs_confirmation", False),
        })
    candidates = {}
    for m in (project.get("match_report") or {}).get("matches") or []:
        candidates[m.get("scene_id")] = [
            {"clip": c.get("clip_name"), "score": c.get("total_score")} for c in (m.get("candidates") or [])[:3]
        ]
    inputs = project.get("inputs") or {}
    last_qc = project.get("last_qc") or {}
    return {
        "project": {"project_id": project.get("project_id"), "name": project.get("name"), "mode": project.get("mode"),
                    "trim_preset": project.get("trim_preset"), "status": project.get("status")},
        "scenes": scenes,
        "timeline": {
            "total_duration": max([float(c.get("timeline_out") or 0) for tr in tracks.values() for c in tr.get("clips") or []] or [0.0]),
            "tracks": {tid: {"muted": (tracks.get(tid) or {}).get("muted"), "solo": (tracks.get(tid) or {}).get("solo"),
                             "volume_db": (tracks.get(tid) or {}).get("volume_db"),
                             "clips": [_clip_row(tid, c) for c in (tracks.get(tid) or {}).get("clips") or []]}
                       for tid in ("V1", "V2", "V3", "A1", "A2", "A3", "A4")},
            "sfx_library": tl.get("sfx_library") or [],
        },
        "video_catalog": catalog,
        "music": [{"name": t.get("name"), "path": t.get("path"), "duration": t.get("duration"), "bpm": t.get("bpm"),
                   "mood": t.get("mood")} for t in (project.get("music_report") or {}).get("tracks") or []],
        "sfx_files": [{"name": f.get("name"), "path": f.get("path")} for f in inputs.get("sfx") or []],
        "match_candidates": candidates,
        "edl_warnings": (project.get("edl") or {}).get("warnings") or [],
        "last_qc": {"status": last_qc.get("status"), "critical_issues": last_qc.get("critical_issues"),
                    "warnings": last_qc.get("warnings")} if last_qc else None,
    }


class AgentEditRunner:
    """Chạy Codex / Claude Code trên thư mục làm việc của dự án và áp kết quả khi xong."""

    def __init__(self, service, root: Path):
        self.service = service
        self.root = root
        self.runs: dict[str, dict[str, Any]] = {}
        self.lock = threading.RLock()

    def workspace(self, project_id: str) -> Path:
        self.service._project_path(project_id)  # kiểm tra mã dự án hợp lệ
        path = self.root / project_id
        (path / "frames").mkdir(parents=True, exist_ok=True)
        (path / "runs").mkdir(exist_ok=True)
        return path

    def prepare(self, project_id: str, instruction: str) -> Path:
        project = self.service.get_project(project_id)
        if not project.get("timeline"):
            raise ValueError("Dự án chưa có timeline — hãy Phân tích rồi Lập kế hoạch dựng trước khi nhờ Agent sửa.")
        ws = self.workspace(project_id)
        text = rules_text()
        (ws / "AGENTS.md").write_text(text, encoding="utf-8")
        (ws / "CLAUDE.md").write_text(text, encoding="utf-8")
        (ws / "GEMINI.md").write_text(text, encoding="utf-8")
        (ws / "project.json").write_text(json.dumps(build_context(project), ensure_ascii=False, indent=1), encoding="utf-8")
        (ws / "request.md").write_text(f"# Yêu cầu của người dùng\n\n{instruction.strip()}\n", encoding="utf-8")
        (ws / "edit_ops.json").unlink(missing_ok=True)
        return ws

    @staticmethod
    def prompt(instruction: str) -> str:
        return (
            "Bạn đang ở thư mục làm việc của HanaMedia AI Video Editor. Đọc AGENTS.md / GEMINI.md (luật + thao tác được phép), "
            "project.json (dữ liệu dự án) và request.md. Thực hiện yêu cầu dưới đây bằng cách ghi edit_ops.json đúng định dạng "
            "— không sửa file nguồn, không render.\n\nYÊU CẦU: " + instruction.strip() + "\n"
        )

    def command(self, engine: str, ws: Path, exe: str) -> list[str]:
        from ..agent_cli import model_for

        home = None
        try:
            home = self.service.model_home() if self.service.model_home else None
        except Exception:  # noqa: BLE001 — thiếu cấu hình model thì dùng mặc định của CLI
            home = None
        model = model_for(engine, home)
        if engine == "claude":
            args = [exe, "-p", "--permission-mode", "acceptEdits", "--allowedTools", CLAUDE_EDITOR_TOOLS,
                    "--output-format", "stream-json", "--verbose"]
            if model:
                args += ["--model", model]
            return args
        if engine == "gemini":
            args = [exe, "-p", "", "--output-format", "stream-json", "--approval-mode", "auto_edit"]
            if model:
                args += ["-m", model]
            return args
        args = [exe, "exec", "--json", "-s", "workspace-write", "--skip-git-repo-check", "-C", str(ws)]
        if model:
            args += ["-m", model]
        return args + ["-"]

    def running(self, project_id: str) -> bool:
        run = self.runs.get(project_id)
        return bool(run and run["process"].poll() is None)

    def start(self, project_id: str, engine: str, instruction: str, *, auto_apply: bool = True) -> dict[str, Any]:
        from ..agent_cli import ENGINE_NAMES, ENGINES, find
        if engine not in ENGINES:
            raise ValueError("Chọn Claude Code, Codex hoặc Gemini CLI.")
        instruction = str(instruction or "").strip()
        if not instruction:
            raise ValueError("Nhập yêu cầu sửa video cho Agent (vd: «thay clip cảnh 3 bằng cảnh có con hổ, bỏ cảnh 7»).")
        if len(instruction) > 8000:
            raise ValueError("Yêu cầu quá dài (tối đa 8000 ký tự).")
        from ..workflows import line_parser_for, pump_stream, run_env

        exe = find(engine)
        if not exe:
            raise ValueError(f"Máy chưa cài {ENGINE_NAMES[engine]} (lệnh {engine})."
                             + " Cài và đăng nhập ở Skill Center › Cài đặt & đồng bộ.")
        with self.lock:
            if self.running(project_id):
                raise ValueError("Agent đang sửa dự án này — chờ xong hoặc bấm Dừng.")
            ws = self.prepare(project_id, instruction)
            log_path = ws / "runs" / f"{time.strftime('%Y%m%d-%H%M%S')}-{engine}.log"
            log = open(log_path, "w", encoding="utf-8", errors="replace")
            log.write(f"# {ENGINE_NAMES[engine]} · sửa video · bắt đầu {time.strftime('%H:%M:%S %d/%m/%Y')}\n"
                      f"# Yêu cầu: {instruction[:300]}\n\n")
            log.flush()
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            try:
                process = subprocess.Popen(self.command(engine, ws, exe), cwd=str(ws), stdin=subprocess.PIPE,
                                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=flags,
                                           text=True, encoding="utf-8", errors="replace", env=run_env())
            except Exception:
                log.close()
                raise
            try:
                process.stdin.write(self.prompt(instruction))
                process.stdin.close()
            except OSError:
                pass
            run = {"process": process, "engine": engine, "log": log_path, "handle": log, "started": time.time(),
                   "instruction": instruction, "auto_apply": bool(auto_apply), "state": "running", "result": None, "error": ""}
            self.runs[project_id] = run
            threading.Thread(target=pump_stream, args=(process.stdout, log, line_parser_for(engine)),
                             daemon=True).start()
            threading.Thread(target=self._finish, args=(project_id, run), daemon=True).start()
        return self.status(project_id)

    def _finish(self, project_id: str, run: dict[str, Any]) -> None:
        process = run["process"]
        process.wait()
        time.sleep(0.3)
        log = run["handle"]

        def note(text: str) -> None:
            try:
                log.write(text + "\n")
                log.flush()
            except (OSError, ValueError):
                pass
        note(f"\n# Agent kết thúc (mã {process.returncode}) · {time.strftime('%H:%M:%S')}")
        try:
            if run.get("stopped"):
                run["state"] = "stopped"
                return
            ops_file = self.root / project_id / "edit_ops.json"
            if not ops_file.is_file():
                run["state"] = "error"
                run["error"] = "Agent không tạo edit_ops.json — xem nhật ký để biết lý do."
                note("✕ " + run["error"])
                return
            try:
                data = json.loads(ops_file.read_text(encoding="utf-8-sig"))
            except ValueError as exc:
                run["state"] = "error"
                run["error"] = f"edit_ops.json không phải JSON hợp lệ: {exc}"
                note("✕ " + run["error"])
                return
            summary = str((data or {}).get("summary") or "") if isinstance(data, dict) else ""
            ops = data.get("ops") if isinstance(data, dict) else data
            run["proposal"] = {"summary": summary[:2000], "ops": ops if isinstance(ops, list) else []}
            if not run["proposal"]["ops"]:
                run["state"] = "no_changes"
                note(f"• Agent không đề xuất thay đổi. {summary}")
                return
            if not run["auto_apply"]:
                run["state"] = "proposed"
                note(f"• Agent đề xuất {len(ops)} thao tác — chờ bạn bấm Áp dụng.")
                return
            try:
                res = self.service.apply_ops(project_id, ops, source=f"agent:{run['engine']}", summary=summary)
                run["state"] = "applied"
                run["result"] = res.get("applied_ops")
                note(f"✓ Đã áp {len(res.get('applied_ops') or [])} thao tác lên timeline. {summary}")
            except (ValueError, KeyError) as exc:
                run["state"] = "error"
                run["error"] = f"Không áp được kế hoạch của Agent: {exc}"
                note("✕ " + run["error"])
        finally:
            try:
                log.close()
            except OSError:
                pass

    def apply_proposal(self, project_id: str) -> dict[str, Any]:
        run = self.runs.get(project_id)
        if not run or run.get("state") != "proposed":
            raise ValueError("Không có đề xuất nào của Agent đang chờ áp dụng.")
        res = self.service.apply_ops(project_id, run["proposal"]["ops"], source=f"agent:{run['engine']}",
                                     summary=run["proposal"].get("summary", ""))
        run["state"] = "applied"
        run["result"] = res.get("applied_ops")
        return res

    def prepare_manual(self, project_id: str, instruction: str) -> dict[str, Any]:
        """Chuẩn bị thư mục để người dùng tự chạy Codex / Claude trong terminal; xong thì bấm «Áp dụng edit_ops.json»."""
        instruction = str(instruction or "").strip() or "Xem project.json và đề xuất các sửa đổi giúp phim mạch lạc, đúng kịch bản hơn."
        ws = self.prepare(project_id, instruction)
        quoted = self.prompt(instruction).replace('"', "'").replace("\n", " ").strip()
        return {
            "workspace": str(ws),
            "commands": {
                "codex": f'cd "{ws}" && codex exec -s workspace-write --skip-git-repo-check "{quoted}"',
                "claude": f'cd "{ws}" && claude -p --permission-mode acceptEdits "{quoted}"',
                "gemini": f'cd "{ws}" && gemini -p "{quoted}" --approval-mode auto_edit',
            },
        }

    def apply_file(self, project_id: str) -> dict[str, Any]:
        ops_file = self.workspace(project_id) / "edit_ops.json"
        if not ops_file.is_file():
            raise ValueError("Chưa có edit_ops.json trong thư mục Agent của dự án.")
        try:
            data = json.loads(ops_file.read_text(encoding="utf-8-sig"))
        except ValueError as exc:
            raise ValueError(f"edit_ops.json không phải JSON hợp lệ: {exc}") from None
        summary = str(data.get("summary") or "") if isinstance(data, dict) else ""
        return self.service.apply_ops(project_id, data, source="agent:manual", summary=summary)

    def stop(self, project_id: str) -> dict[str, Any]:
        run = self.runs.get(project_id)
        if run and run["process"].poll() is None:
            run["stopped"] = True
            run["process"].terminate()
        return self.status(project_id)

    def status(self, project_id: str) -> dict[str, Any]:
        run = self.runs.get(project_id)
        info: dict[str, Any] = {"running": False, "state": "idle", "engine": "", "log": "", "error": "", "proposal": None,
                                "applied": None, "instruction": ""}
        if not run:
            return info
        alive = run["process"].poll() is None
        log_text = ""
        try:
            raw = Path(run["log"]).read_text(encoding="utf-8", errors="replace")
            log_text = raw[-6000:]
        except OSError:
            pass
        info.update(running=alive, state="running" if alive else run.get("state", "done"), engine=run["engine"], log=log_text,
                    error=run.get("error", ""), proposal=run.get("proposal"), applied=run.get("result"),
                    instruction=run.get("instruction", ""), started=run.get("started"))
        return info
