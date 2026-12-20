"""Duyệt kịch bản trước khi vào Studio.

Kết quả workflow  output/<tên>/hanamedia_<tên>.json  được mở thành bản duyệt trong  output/<tên>/_review/ :
  v0.json            bản gốc Agent viết (không bao giờ sửa)
  v<n>.json          mỗi lần lưu một phiên bản (cùng định dạng hanamedia_*.json, chỉ thay scenes)
  approved.json      bản đã duyệt — tool đọc bản này khi đưa vào Studio
  state.json         {"state": "Reviewing" | "Approved", "versions": [...], "approved": n}
Khi một kết quả đã có _review/ mà chưa duyệt, tool KHÔNG đưa nó vào Studio. Kết quả không có _review/ chạy như cũ (trừ khi
bật cài đặt "bắt buộc duyệt mọi kịch bản").
"""
import copy
import json
import re
import time
from pathlib import Path

from .. import simple_prompt
from .security import redact

EDITABLE = ("scene", "prompt", "images", "act", "title", "duration", "description", "dialogue", "camera", "characters", "note", "route")
MAX_SCENES = 300
MAX_FIELD = 6000


class ReviewError(ValueError):
    pass


def _number(value):
    try:
        number = float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return None
    return number if number == number and 0 < number <= 600 else None


def scene_problems(scene):
    """Lỗi của một cảnh: chỉ thiếu prompt mới chặn duyệt (không bắt buộc số giây hay các trường phụ khác)."""
    blocking, warnings = [], []
    prompt = " ".join(str(scene.get("prompt") or "").split())
    if not prompt:
        blocking.append("Thiếu prompt.")
    duration = _number(scene.get("duration"))
    if duration is not None and duration > 10:
        warnings.append("Dài hơn 10 giây (một clip thường tối đa 8–10 giây).")
    return {"blocking": blocking, "warnings": warnings}


class ScriptReview:
    def __init__(self, folder_getter):
        self.folder_getter = folder_getter

    @property
    def folder(self):
        return Path(self.folder_getter()).expanduser()

    def _file(self, file):
        from .. import claude_bridge as bridge
        if not bridge.inside(self.folder, file):
            raise ReviewError("File kết quả không nằm trong thư mục output của HanaMedia.")
        path = Path(file)
        if path.suffix.lower() != ".json":
            raise ReviewError("Chỉ duyệt được kết quả dạng hanamedia_<tên>.json.")
        return path

    @staticmethod
    def review_dir(path):
        return Path(path).parent / "_review"

    def _state(self, path):
        try:
            return json.loads((self.review_dir(path) / "state.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def _write_state(self, path, state):
        folder = self.review_dir(path)
        folder.mkdir(parents=True, exist_ok=True)
        temp = folder / "state.tmp"
        temp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        temp.replace(folder / "state.json")

    @staticmethod
    def _load(path):
        try:
            raw = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            raise ReviewError(f"{Path(path).name} không đọc được (có thể Agent đang ghi dở).") from None
        from ..claude_bridge import normalize_scene, scene_list_from_json
        raw_scenes, info = scene_list_from_json(raw)
        if raw_scenes is None:
            raise ReviewError(f"{Path(path).name} thiếu danh sách scenes/prompts.")
        data = dict(info) if isinstance(info, dict) else {}
        data["scenes"] = [normalize_scene(scene) for scene in raw_scenes if isinstance(scene, (dict, str))]
        return data

    def status(self, file):
        path = Path(file)
        state = self._state(path)
        return state["state"] if state else ""

    def approved_file(self, file):
        """Đường dẫn bản đã duyệt (_review/approved.json) nếu kết quả đã duyệt và file tồn tại, ngược lại None."""
        path = Path(file)
        state = self._state(path) if path.suffix.lower() == ".json" else None
        approved = self.review_dir(path) / "approved.json"
        if state and state.get("state") == "Approved" and approved.is_file():
            return approved
        return None

    def require(self, path, state, actor="system"):
        """Bắt buộc duyệt kết quả này (vd kịch bản viết theo sườn): tạo bản duyệt ở trạng thái Reviewing nếu chưa có."""
        if not self._state(path):
            self.open(path, actor)
        return self.status(path)

    def open(self, file, actor="system"):
        path = self._file(file)
        state = self._state(path)
        folder = self.review_dir(path)
        if not state:
            data = self._load(path)
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "v0.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            state = {"state": "Reviewing", "versions": [{"v": 0, "at": time.time(), "by": "Agent", "note": "Bản Agent viết"}],
                     "approved": None, "opened_by": actor}
            self._write_state(path, state)
        return self.view(path)

    def latest(self, path):
        state = self._state(path) or {}
        versions = state.get("versions") or [{"v": 0}]
        return versions[-1]["v"]

    def version_data(self, path, version):
        target = self.review_dir(path) / f"v{int(version)}.json"
        if not target.is_file():
            raise ReviewError("Không có phiên bản này.")
        return self._load(target)

    def summary(self, file):
        """Tóm tắt kịch bản CHỈ ĐỌC cho trang Agent: phiên bản mới nhất nếu đã mở duyệt, không thì file gốc (không tạo _review/)."""
        path = self._file(file)
        state = self._state(path)
        data = self.version_data(path, self.latest(path)) if state else self._load(path)
        scenes = []
        for index, scene in enumerate(data["scenes"][:MAX_SCENES]):
            if isinstance(scene, dict):
                scenes.append({"scene": scene.get("scene", index + 1), "act": scene.get("act"),
                               "duration": _number(scene.get("duration")), "title": redact(str(scene.get("title") or ""))[:120],
                               "text": redact(str(scene.get("description") or scene.get("prompt") or ""))[:240]})
        versions = (state or {}).get("versions") or []
        return {"file": str(path), "name": path.parent.name, "state": (state or {}).get("state", ""),
                "version": self.latest(path) if state else 0, "reply": (versions[-1].get("summary") if versions else "") or "",
                "scenes": scenes, "acts": self.act_summary(path, data), "updated": path.stat().st_mtime}

    def view(self, file):
        path = self._file(file)
        state = self._state(path)
        if not state:
            raise ReviewError("Kết quả này chưa mở bản duyệt.")
        data = self.version_data(path, self.latest(path))
        scenes = []
        for index, scene in enumerate(data["scenes"][:MAX_SCENES]):
            if isinstance(scene, dict):
                item = {k: scene.get(k) for k in EDITABLE if k in scene}
                item.setdefault("scene", index + 1)
                item.setdefault("images", [])
                item["problems"] = scene_problems(scene)
                scenes.append(item)
        return {"file": str(path), "name": path.parent.name, "state": state["state"], "versions": state["versions"],
                "approved": state.get("approved"), "version": self.latest(path), "scenes": scenes,
                "acts": self.act_summary(path, data),
                "characters": data.get("characters") if isinstance(data.get("characters"), list) else [],
                "blocking": sum(len(s["problems"]["blocking"]) for s in scenes),
                "warnings": sum(len(s["problems"]["warnings"]) for s in scenes)}

    def act_summary(self, path, data):
        """Bảng tóm tắt các hồi của phiên bản đang xem, do TOOL tính từ các cảnh (không dựa vào lời Agent tự khai).
        Kịch bản viết theo sườn: so với sườn đã dùng (tỉ lệ mục tiêu, hồi thiếu). Không có sườn: gom theo trường act."""
        scenes = [s for s in data.get("scenes") or [] if isinstance(s, dict)]
        try:
            outline = json.loads((self.review_dir(path) / "outline.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            outline = None
        if isinstance(outline, dict) and outline.get("acts"):
            from .outlines import check_script
            report = check_script(outline, {"scenes": scenes})
            counts = {}
            for scene in scenes:
                counts[str(scene.get("act"))] = counts.get(str(scene.get("act")), 0) + 1
            for row in report["acts"]:
                row["scenes"] = counts.get(str(row["act"]), 0)
            return {"outline": outline.get("name", ""), "rows": report["acts"], "seconds": report["seconds"],
                    "target": outline.get("duration"), "errors": report["errors"], "warnings": report["warnings"]}
        groups, order = {}, []
        for scene in scenes:
            key = str(scene.get("act") or "—")
            if key not in groups:
                groups[key] = {"act": key, "title": "", "scenes": 0, "seconds": 0.0}
                order.append(key)
            groups[key]["scenes"] += 1
            groups[key]["seconds"] += _number(scene.get("duration")) or 0
        total = sum(g["seconds"] for g in groups.values())
        rows = []
        for key in order:
            row = groups[key]
            row.update(seconds=round(row["seconds"], 1), share=round(100 * row["seconds"] / total, 1) if total else 0)
            rows.append(row)
        return {"outline": "", "rows": rows, "seconds": round(total, 1), "target": data.get("duration"), "errors": [], "warnings": []}

    @staticmethod
    def _clean_scene(raw, index):
        if isinstance(raw, str):
            raw = {"prompt": raw}
        if not isinstance(raw, dict):
            raise ReviewError(f"Cảnh {index + 1} không hợp lệ.")
        out = {}
        for key in EDITABLE:
            if key not in raw or raw[key] is None:
                continue
            value = raw[key]
            if key == "characters":
                out[key] = [str(c).strip()[:80] for c in (value if isinstance(value, list) else []) if str(c).strip()][:20]
            elif key == "images":
                items = value if isinstance(value, list) else ([value] if isinstance(value, str) else [])
                cleaned = []
                for entry in items:
                    text = re.sub(r"[\x00-\x1f]", "", str(entry or "")).strip()[:400]
                    if text and text not in cleaned:
                        cleaned.append(text)
                    if len(cleaned) >= 10:
                        break
                out[key] = cleaned
            elif key == "duration":
                number = _number(value)
                if number is not None:
                    out[key] = round(number, 1)
            elif key == "scene":
                out[key] = index + 1
            elif key == "act" and re.fullmatch(r"\s*\d{1,2}\s*", str(value)):
                out[key] = int(value)  # giữ hồi dạng số như Agent viết (so với sườn)
            else:
                out[key] = re.sub(r"[\x00-\x08\x0b-\x1f]", "", str(value)).strip()[:MAX_FIELD]
        out["scene"] = index + 1
        return out

    def save(self, file, scenes, actor, note=""):
        """Lưu một phiên bản mới (thêm / xóa / sửa / đổi thứ tự cảnh). Về Reviewing: phải duyệt lại."""
        path = self._file(file)
        state = self._state(path)
        if not state:
            raise ReviewError("Mở bản duyệt trước.")
        if not isinstance(scenes, list) or not scenes:
            raise ReviewError("Kịch bản phải có ít nhất một cảnh.")
        if len(scenes) > MAX_SCENES:
            raise ReviewError(f"Tối đa {MAX_SCENES} cảnh.")
        base = self.version_data(path, self.latest(path))
        previous = {i: s for i, s in enumerate(base["scenes"]) if isinstance(s, dict)}
        new_scenes = []
        for index, raw in enumerate(scenes):
            clean = self._clean_scene(raw, index)
            origin = raw.get("_from") if isinstance(raw, dict) else None
            merged = copy.deepcopy(previous.get(origin, {})) if isinstance(origin, int) else {}
            for key in EDITABLE:
                merged.pop(key, None)
            merged.update(clean)
            new_scenes.append(merged)
        data = dict(base, scenes=new_scenes)
        version = self.latest(path) + 1
        (self.review_dir(path) / f"v{version}.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        state["versions"].append({"v": version, "at": time.time(), "by": str(actor)[:40], "note": redact(note)[:300]})
        state.update(state="Reviewing", approved=None)
        self._write_state(path, state)
        (self.review_dir(path) / "approved.json").unlink(missing_ok=True)
        return self.view(path)

    def duplicate(self, file, name, actor="system"):
        """Nhân đôi dự án: sao bản mới nhất sang output/<tên mới>/hanamedia_<tên mới>.json (bản duyệt mới, chưa duyệt)."""
        path = self._file(file)
        state = self._state(path)
        if not state:
            raise ReviewError("Mở bản duyệt trước.")
        clean = re.sub(r"[^\w\- ]+", "", str(name or ""), flags=re.UNICODE).strip().replace(" ", "_")[:60]
        if not clean:
            raise ReviewError("Tên dự án mới không hợp lệ.")
        target_dir = path.parent.parent / clean
        target = target_dir / f"hanamedia_{clean}.json"
        if target.exists():
            raise ReviewError("Đã có dự án trùng tên, hãy chọn tên khác.")
        data = self.version_data(path, self.latest(path))
        target_dir.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        return self.open(str(target), actor)

    def revert(self, file, version, actor):
        """Quay lại một phiên bản cũ: chép nguyên phiên bản đó thành phiên bản mới (lịch sử không bị xóa)."""
        path = self._file(file)
        data = self.version_data(path, version)
        state = self._state(path)
        new = self.latest(path) + 1
        (self.review_dir(path) / f"v{new}.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        state["versions"].append({"v": new, "at": time.time(), "by": str(actor)[:40], "note": f"Quay lại bản v{int(version)}"})
        state.update(state="Reviewing", approved=None)
        self._write_state(path, state)
        (self.review_dir(path) / "approved.json").unlink(missing_ok=True)
        return self.view(path)

    def diff(self, file, a, b):
        """Khác biệt từng cảnh giữa hai phiên bản: cảnh thêm / bớt / trường đổi."""
        path = self._file(file)
        old, new = self.version_data(path, a)["scenes"], self.version_data(path, b)["scenes"]
        changes = []
        for index in range(max(len(old), len(new))):
            before = old[index] if index < len(old) and isinstance(old[index], dict) else None
            after = new[index] if index < len(new) and isinstance(new[index], dict) else None
            if before is None:
                changes.append({"scene": index + 1, "kind": "added", "after": {k: after.get(k) for k in EDITABLE if k in after}})
            elif after is None:
                changes.append({"scene": index + 1, "kind": "removed", "before": {k: before.get(k) for k in EDITABLE if k in before}})
            else:
                fields = [k for k in EDITABLE if k != "scene" and before.get(k) != after.get(k)]
                if fields:
                    changes.append({"scene": index + 1, "kind": "changed",
                                    "fields": {k: {"before": before.get(k), "after": after.get(k)} for k in fields}})
        return {"from": int(a), "to": int(b), "changes": changes}

    def approve(self, file, actor):
        path = self._file(file)
        view = self.view(path)
        if view["blocking"]:
            bad = [str(s["scene"]) for s in view["scenes"] if s["problems"]["blocking"]]
            raise ReviewError("Còn cảnh thiếu prompt: " + ", ".join(bad[:20]) + ". Sửa rồi duyệt lại.")
        data = self.version_data(path, view["version"])
        (self.review_dir(path) / "approved.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        state = self._state(path)
        state.update(state="Approved", approved=view["version"], approved_by=str(actor)[:40], approved_at=time.time())
        self._write_state(path, state)
        return self.view(path)

    def import_data(self, file, require_all=False):
        """Dữ liệu đưa vào Studio: bản đã duyệt nếu có bản duyệt. Chưa duyệt → lỗi (không đưa vào Studio)."""
        from .. import claude_bridge as bridge
        path = Path(file)
        state = self._state(path) if path.suffix.lower() == ".json" else None
        if not state:
            if require_all and path.suffix.lower() == ".json":
                raise ReviewError("Cài đặt bắt buộc duyệt kịch bản đang bật: mở «Duyệt kịch bản» và bấm Duyệt trước.")
            return bridge.parse(path)
        if state["state"] != "Approved" or not (self.review_dir(path) / "approved.json").is_file():
            raise ReviewError(f"Kịch bản «{path.parent.name}» đang chờ duyệt: mở «Duyệt kịch bản», sửa nếu cần rồi bấm Duyệt.")
        data = bridge.parse(self.review_dir(path) / "approved.json")
        data.update(name=path.parent.name, file=str(path))
        return data

    def rewrite_prompt(self, file, scene_number, note):
        path = self._file(file)
        view = self.view(path)
        scene = next((s for s in view["scenes"] if s["scene"] == int(scene_number)), None)
        if not scene:
            raise ReviewError("Không có cảnh này.")
        out = (self.review_dir(path) / f"rewrite_{int(scene_number)}.json").relative_to(self.folder).as_posix()
        current = (self.review_dir(path) / f"v{view['version']}.json").relative_to(self.folder).as_posix()
        return out, "\n".join([
            "Bạn là biên kịch của HanaMedia. Viết lại MỘT cảnh trong kịch bản theo ghi chú của người dùng.",
            f"- Kịch bản hiện tại (chỉ đọc): {current}. Cảnh cần viết lại: số {int(scene_number)}.",
            f"- Ghi chú của người dùng: {redact(note)[:1500] or '(không có — viết prompt rõ ràng, tự nhiên hơn)'}",
            "- Giữ đúng mạch các cảnh trước / sau và giữ danh sách ảnh tham chiếu (images) nếu có.",
            "- " + simple_prompt.SHORT_RULE,
            f"- Ghi kết quả vào {out} dạng JSON một object chỉ gồm prompt và ảnh tham chiếu (tùy chọn): "
            '{"scene": <số>, "prompt": "...", "images": [...]}.',
            "- KHÔNG sửa file nào khác. KHÔNG chạy workflow, KHÔNG tạo video.",
        ])

    def revise_prompt(self, file, note):
        """Lệnh cho Claude Code / Codex: sửa CẢ kịch bản theo yêu cầu của người dùng. Agent chỉ ghi revise.json trong
        _review/; tool kiểm tra rồi lưu thành phiên bản mới (Reviewing) — không đụng bản gốc, không vào Studio."""
        path = self._file(file)
        note = redact(str(note or "")).strip()[:3000]
        if not note:
            raise ReviewError("Ghi yêu cầu sửa kịch bản trước (vd: «hồi 2 ngắn lại, thêm cảnh đối đầu ở hồi 3»).")
        view = self.view(path)
        rel = lambda p: p.relative_to(self.folder).as_posix()
        current = rel(self.review_dir(path) / f"v{view['version']}.json")
        out = rel(self.review_dir(path) / "revise.json")
        outline = self.review_dir(path) / "outline.json"
        lines = [
            "Bạn là biên kịch của HanaMedia. Sửa kịch bản video theo YÊU CẦU của người dùng bên dưới.",
            f"- Kịch bản hiện tại (chỉ đọc): {current} (định dạng hanamedia, danh sách scenes).",
        ]
        if outline.is_file():
            lines.append(f"- Sườn kịch bản phải theo (chỉ đọc): {rel(outline)} — giữ đủ các hồi, tỉ lệ thời lượng gần với sườn.")
        lines += [
            f"- YÊU CẦU CỦA NGƯỜI DÙNG: {note}",
            "- Giữ nguyên những cảnh không liên quan tới yêu cầu. Mỗi cảnh chỉ cần có trường prompt (và images nếu có ảnh tham chiếu).",
            "- " + simple_prompt.SHORT_RULE,
            f"- Ghi bản sửa vào {out} dạng JSON một object:",
            '  {"summary": "<trả lời ngắn cho người dùng: đã sửa gì>",',
            '   "scenes": [{"scene": 1, "prompt": "<câu bối cảnh>. 1. ... 2. ... 3. ... 4. ...", "images": []}, ...]}',
            "- KHÔNG sửa file nào khác. KHÔNG đưa vào Studio, KHÔNG gửi tác vụ tạo video.",
        ]
        return out, "\n".join(lines)

    def apply_revise(self, file, actor="Agent", note=""):
        """Đọc revise.json Agent ghi → kiểm tra → phiên bản mới (phải duyệt lại). Lời trả lời (summary) lưu kèm phiên bản."""
        path = self._file(file)
        target = self.review_dir(path) / "revise.json"
        try:
            change = json.loads(target.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            raise ReviewError("Agent chưa ghi bản sửa (hoặc ghi sai JSON).") from None
        from ..claude_bridge import normalize_scene, scene_list_from_json
        raw_scenes, info = scene_list_from_json(change)
        if not isinstance(raw_scenes, list) or not raw_scenes:
            raise ReviewError("Bản sửa của Agent không có danh sách cảnh.")
        scenes = [normalize_scene(s) for s in raw_scenes if isinstance(s, (dict, str))]
        if not scenes or not all(isinstance(s, dict) and str(s.get("prompt") or "").strip() for s in scenes):
            raise ReviewError("Bản sửa của Agent có cảnh thiếu prompt — không áp dụng.")
        summary = redact(str(info.get("summary") or "")).strip()[:4000] if isinstance(info, dict) else ""
        self.save(path, [{k: v for k, v in s.items() if k != "_from"} for s in scenes], actor,
                         ("Agent sửa theo yêu cầu: " + redact(str(note or ""))[:200]).strip())
        state = self._state(path)
        state["versions"][-1]["summary"] = summary
        self._write_state(path, state)
        target.unlink(missing_ok=True)
        return self.view(path)

    def apply_rewrite(self, file, scene_number, actor="AI"):
        path = self._file(file)
        target = self.review_dir(path) / f"rewrite_{int(scene_number)}.json"
        try:
            change = json.loads(target.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            raise ReviewError("Agent chưa ghi kết quả viết lại (hoặc ghi sai JSON).") from None
        if not isinstance(change, dict) or not str(change.get("prompt") or "").strip():
            raise ReviewError("Kết quả viết lại thiếu prompt.")
        view = self.view(path)
        scenes = []
        for index, scene in enumerate(view["scenes"]):
            item = {k: v for k, v in scene.items() if k != "problems"}
            item["_from"] = index
            if scene["scene"] == int(scene_number):
                item.update({k: change[k] for k in EDITABLE if k in change and k != "scene"})
            scenes.append(item)
        target.unlink(missing_ok=True)
        return self.save(path, scenes, actor, f"Agent viết lại cảnh {int(scene_number)}")
