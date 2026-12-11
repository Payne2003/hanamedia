"""Phân công Agent ↔ Skill (9 agent), tương thích 4 slot cũ của workflow.json.

Slot cũ:  conductor (Master Agent) · analyst (Agent 1) · writer (Agent 2) · studio (Agent 3)
Ánh xạ:   Master → conductor · Analysis → analyst · Prompt → writer · Rendering → studio.
          Content / Character / Narration / Editing / QC chạy như kỹ năng phụ do Master gọi (không cần slot riêng),
          nên workflow.json cũ không phải sửa và các workflow cũ chạy như trước.
Phân công lưu ở <HanaMedia>/skillcenter/agents.json; khi lưu, kỹ năng đầu tiên của 4 agent có slot được ghi lại vào
workflow.json (giữ đồng bộ với Không gian Agent 3D).
"""
import json
import time
from pathlib import Path

from . import manifest as mf

AGENTS = (
    {"id": "master", "name": "Master Agent", "slot": "conductor", "category": "system", "order": 0, "depends": [],
     "permissions": ["read_input", "write_output"],
     "done": "Mọi agent được gọi đều báo xong; file kết quả cho tool hợp lệ; tiến độ ghi vào output/_status/<workflow>.json."},
    {"id": "analysis", "name": "Analysis Agent", "slot": "analyst", "category": "analysis", "order": 1, "depends": [],
     "permissions": ["read_input", "read_media", "run_ffmpeg", "run_python", "write_output"],
     "done": "Có bảng cảnh (thời điểm, chủ thể, hành động, camera); cảnh khó đã có kết luận xem kỹ."},
    {"id": "content", "name": "Content Agent", "slot": "", "category": "content", "order": 2, "depends": ["analysis"],
     "permissions": ["read_input", "write_output"],
     "done": "Có kịch bản / sườn theo hồi, đủ các hồi, tỉ lệ thời lượng đúng sườn."},
    {"id": "character", "name": "Character Agent", "slot": "", "category": "character", "order": 3, "depends": ["content"],
     "permissions": ["read_input", "read_media", "write_output"],
     "done": "Mỗi nhân vật có mã, mô tả cố định, ảnh tham chiếu (nếu workflow yêu cầu)."},
    {"id": "prompt", "name": "Prompt Agent", "slot": "writer", "category": "prompt", "order": 4, "depends": ["content", "character"],
     "permissions": ["read_input", "write_output"],
     "done": "Mỗi cảnh có prompt đúng số giây, qua kiểm tra prompt (qc_problems) không lỗi."},
    {"id": "rendering", "name": "Rendering Agent", "slot": "studio", "category": "rendering", "order": 5, "depends": ["prompt", "qc"],
     "permissions": ["read_input"],
     "done": "Prompt đã duyệt được XẾP vào hàng đợi Studio. Agent không tự gửi tác vụ tạo video; việc gửi do người dùng bấm "
             "và kết quả phải được xác minh trước mọi lần thử lại."},
    {"id": "narration", "name": "Narration Agent", "slot": "", "category": "narration", "order": 6, "depends": ["content"],
     "permissions": ["read_input", "write_output"],
     "done": "Có lời thoại / lời dẫn khớp mốc giây từng cảnh."},
    {"id": "editing", "name": "Editing Agent", "slot": "", "category": "editing", "order": 7, "depends": ["rendering"],
     "permissions": ["read_input", "read_media", "run_ffmpeg", "write_output"],
     "done": "Có timeline / gói dựng (CapCut draft hoặc bản FFmpeg xem thử)."},
    {"id": "qc", "name": "QC Agent", "slot": "", "category": "qc", "order": 8, "depends": ["prompt"],
     "permissions": ["read_input", "read_media", "write_output"],
     "done": "Danh sách lỗi theo cảnh + kết luận đạt / cần sửa; lỗi đã báo được gửi vào vòng học từ lỗi."},
)
BY_ID = {a["id"]: a for a in AGENTS}
SLOT_AGENT = {a["slot"]: a["id"] for a in AGENTS if a["slot"]}
ENGINE_CHOICES = ("auto", "claude", "codex", "gemini")


class AgentError(ValueError):
    pass


class Assignments:
    def __init__(self, home_getter, workflows):
        self.home_getter = home_getter
        self.workflows = workflows

    @property
    def path(self):
        return Path(self.home_getter()) / "skillcenter" / "agents.json"

    def _read(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def default(self, slug):
        """Phân công suy ra từ workflow.json (4 slot) + loại (category) trong skill.json của từng kỹ năng."""
        flow = self.workflows.load(slug)
        skills = [s["name"] for s in flow["skills"]]
        used = set()
        out = {}
        for agent in AGENTS:
            chosen = []
            if agent["slot"]:
                name = flow["agents"][agent["slot"]]["skill"]
                if name:
                    chosen.append(name)
                    used.add(name)
            out[agent["id"]] = {"skills": chosen, "engine": "auto", "order": agent["order"], "depends": list(agent["depends"]),
                                "enabled": bool(chosen) or agent["slot"] in ("conductor", "studio")}
        root = self.workflows.root / slug / "skills"
        for name in skills:
            if name in used:
                continue
            category = mf.read(root / name, slug)[0]["category"]
            target = next((a["id"] for a in AGENTS if a["category"] == category and a["id"] != "master"), "master")
            out[target]["skills"].append(name)
            out[target]["enabled"] = True
        return out

    def get(self, slug):
        flow = self.workflows.load(slug)
        names = {s["name"] for s in flow["skills"]}
        saved = self._read().get(slug) or {}
        base = self.default(slug)
        for agent_id, value in saved.items():
            if agent_id in base and isinstance(value, dict):
                base[agent_id].update(self._clean(value, names))
        # slot cũ luôn khớp workflow.json (Không gian 3D / người dùng có thể đã đổi ở đó)
        for slot, agent_id in SLOT_AGENT.items():
            name = flow["agents"][slot]["skill"]
            if name and (not base[agent_id]["skills"] or base[agent_id]["skills"][0] != name):
                base[agent_id]["skills"] = [name] + [s for s in base[agent_id]["skills"] if s != name]
        return {"workflow": slug, "agents": [dict(BY_ID[k], **v, id=k) for k, v in
                                             sorted(base.items(), key=lambda kv: (kv[1]["order"], kv[0]))],
                "skills": sorted(names), "plan": self.plan(base)}

    @staticmethod
    def _clean(value, names):
        skills = [s for s in dict.fromkeys(value.get("skills") or []) if s in names][:12]
        depends = [d for d in dict.fromkeys(value.get("depends") or []) if d in BY_ID][:8]
        engine = value.get("engine") if value.get("engine") in ENGINE_CHOICES else "auto"
        try:
            order = max(0, min(99, int(value.get("order", 0))))
        except (TypeError, ValueError):
            order = 0
        return {"skills": skills, "depends": depends, "engine": engine, "order": order, "enabled": bool(value.get("enabled", True))}

    @staticmethod
    def plan(assignment):
        """Thứ tự chạy theo phụ thuộc (topological). Vòng phụ thuộc → lỗi."""
        enabled = {k: v for k, v in assignment.items() if v.get("enabled")}
        order, seen, visiting = [], set(), set()

        def visit(node):
            if node in seen or node not in enabled:
                return
            if node in visiting:
                raise AgentError(f"Phụ thuộc vòng tròn ở agent «{BY_ID[node]['name']}».")
            visiting.add(node)
            for dep in sorted(enabled[node]["depends"], key=lambda d: enabled.get(d, {}).get("order", 99)):
                visit(dep)
            visiting.discard(node)
            seen.add(node)
            order.append(node)

        for node in sorted(enabled, key=lambda k: (enabled[k]["order"], k)):
            visit(node)
        return order

    def save(self, slug, agents):
        """agents: {agent_id: {skills, engine, order, depends, enabled}}. Ghi agents.json + 4 slot vào workflow.json."""
        if not isinstance(agents, dict):
            raise AgentError("Dữ liệu phân công không hợp lệ.")
        flow = self.workflows.load(slug)
        names = {s["name"] for s in flow["skills"]}
        clean = {k: self._clean(v, names) for k, v in agents.items() if k in BY_ID and isinstance(v, dict)}
        merged = {k: dict(v) for k, v in self.default(slug).items()}
        for key, value in clean.items():
            merged[key].update(value)
        self.plan(merged)  # báo lỗi vòng phụ thuộc trước khi lưu
        data = self._read()
        data[slug] = merged
        data["_updated"] = time.time()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        slots = {}
        for slot, agent_id in SLOT_AGENT.items():
            current = flow["agents"][slot]
            skill = merged[agent_id]["skills"][0] if merged[agent_id]["skills"] and merged[agent_id]["enabled"] else ""
            slots[slot] = {"name": current["name"], "role": current["role"], "skill": skill}
        self.workflows.save({"slug": slug, "name": flow["name"], "command": flow["command"],
                             "description": flow["description"], "agents": slots})
        return self.get(slug)
