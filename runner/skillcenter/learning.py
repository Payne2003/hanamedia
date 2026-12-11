"""Học từ video lỗi (Skill Learning).

Luồng:  báo lỗi (video / Scene ID / mô tả) → chọn nguyên nhân + kỹ năng gây lỗi → bản ứng viên (Draft) của kỹ năng đó
        → sửa: thêm luật thủ công, hoặc nhờ Claude Code / Codex sửa ĐÚNG bản ứng viên → diff → kiểm thử hồi quy
        (luật mới thành test bắt buộc giữ ở mọi phiên bản sau) → Super Admin duyệt → phát hành → đồng bộ → rollback khi cần.
Không bao giờ tự phát hành: phát hành chỉ qua Registry.publish (cần Approved + kiểm thử đạt trên đúng nội dung đó).
"""
import json
import time
from pathlib import Path

from . import manifest as mf
from .security import redact

SECTION = "## Luật rút ra từ lỗi video"
CAUSES = ("analysis", "script", "character", "prompt", "camera", "motion", "duration", "continuity", "audio", "edit", "other")


class LearningError(ValueError):
    pass


def add_rule(folder, rule, test_name):
    """Thêm một dòng luật vào cuối SKILL.md (mục «Luật rút ra từ lỗi video») + test hồi quy must_contain trong skill.json."""
    folder = Path(folder)
    rule = " ".join(str(rule or "").split())[:400]
    if len(rule) < 8:
        raise LearningError("Luật cần rõ ràng (ít nhất vài từ).")
    skill = folder / "SKILL.md"
    text = skill.read_text(encoding="utf-8")
    line = f"- {rule}"
    if line not in text:
        if SECTION not in text:
            text = text.rstrip("\n") + f"\n\n{SECTION}\n"
        text = text.rstrip("\n") + f"\n{line}\n"
        skill.write_text(text, encoding="utf-8", newline="\n")
    data, _ = mf.read(folder)
    tests = [t for t in data.get("tests") or [] if t["name"] != test_name]
    tests.append({"name": test_name, "must_contain": [rule], "must_not_contain": [], "sections": []})
    data["tests"] = tests
    mf.write(folder, data)


class Learning:
    def __init__(self, registry, runner):
        self.registry = registry
        self.runner = runner

    @property
    def path(self):
        return self.registry.base / "learning.json"

    def _read(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except (OSError, ValueError):
            return []

    def _write(self, items):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(items[-500:], ensure_ascii=False, indent=1), encoding="utf-8")

    def reports(self):
        return list(reversed(self._read()))

    def report(self, skill_id, cause, description, actor, video="", scene_id="", rule=""):
        """Ghi một lỗi + tạo bản ứng viên của kỹ năng gây lỗi. Có 'rule' thì thêm luật + test hồi quy ngay."""
        description = redact(" ".join(str(description or "").split()))[:2000]
        if len(description) < 5:
            raise LearningError("Mô tả lỗi bạn thấy trong video.")
        if cause not in CAUSES:
            raise LearningError("Chọn nguyên nhân gốc.")
        live = self.registry.live_folder(skill_id)
        if not (live / "SKILL.md").is_file():
            raise LearningError("Không tìm thấy kỹ năng gây lỗi.")
        report_id = f"L{int(time.time() * 1000)}"
        info = {"report": report_id, "cause": cause, "video": str(video)[:200], "scene_id": str(scene_id)[:40],
                "description": description}
        candidate = self.registry.create_candidate(skill_id, live, "learning",
                                                   f"Lỗi video ({cause}): {description[:300]}", actor, info)
        if rule:
            self.registry_rule(candidate["id"], rule, report_id, actor)
        items = self._read()
        items.append(dict(info, id=report_id, skill_id=skill_id, candidate=candidate["id"], at=time.time(), by=actor,
                          rule=redact(rule)[:400]))
        self._write(items)
        return self.registry.candidate(candidate["id"])

    def registry_rule(self, candidate_id, rule, report_id, actor):
        row = self.registry.candidate(candidate_id)
        if row["state"] not in ("Draft", "Testing"):
            raise LearningError("Chỉ thêm luật vào bản Draft / Testing.")
        add_rule(self.registry.candidate_folder(candidate_id), redact(rule), f"Lỗi {report_id}")
        from .registry import tree_hash
        self.registry._state(candidate_id, "Draft", actor, {"sha": tree_hash(self.registry.candidate_folder(candidate_id)),
                                                             "approved_sha": ""})
        return self.registry.candidate(candidate_id)

    def prompt(self, candidate_id):
        row = self.registry.candidate(candidate_id)
        folder = self.registry.candidate_folder(candidate_id)
        rel = folder.relative_to(self.registry.home).as_posix()
        info = row["info"]
        return "\n".join([
            "Bạn là kỹ sư kỹ năng (skill) của HanaMedia. Nhiệm vụ: sửa MỘT bản ứng viên kỹ năng để lỗi video dưới đây không lặp lại.",
            f"- Bản ứng viên: {rel}/SKILL.md (và file trong cùng thư mục). CHỈ sửa trong thư mục này.",
            "- KHÔNG sửa thư mục workflows/, .claude/, .agents/, .gemini/ hay bất cứ file nào khác. KHÔNG chạy workflow, KHÔNG tạo video.",
            f"- Lỗi người dùng báo: {info.get('description', '')}",
            f"- Nguyên nhân gốc đã chọn: {info.get('cause', '')}" + (f" · Scene ID: {info['scene_id']}" if info.get("scene_id") else ""),
            "- Sửa ĐÚNG phần gây lỗi, giữ nguyên định dạng và khối frontmatter name/description, không viết lại phần khác.",
            f"- Thêm một dòng luật ngắn vào mục «{SECTION[3:]}» ở cuối SKILL.md (tạo mục nếu chưa có).",
            f"- Trong {rel}/skill.json: thêm vào mảng \"tests\" một mục {{\"name\": \"Lỗi {info.get('report', '')}\", "
            "\"must_contain\": [\"<đúng dòng luật vừa thêm>\"], \"must_not_contain\": [], \"sections\": []}. Giữ nguyên các trường khác.",
            "- Không ghi API key, mật khẩu, mã OTP hay thông tin đăng nhập vào file.",
            "- Xong thì trả lời ngắn: đã sửa gì, vì sao.",
        ])

    def generate(self, candidate_id, engine, actor, chat=False):
        """Nhờ Claude Code / Codex sửa bản ứng viên. Kết quả vẫn là Draft: phải kiểm thử + duyệt."""
        row = self.registry.candidate(candidate_id)
        if row["state"] not in ("Draft", "Testing"):
            raise LearningError("Chỉ sửa được bản Draft / Testing.")
        registry = self.registry

        def finish(info):
            from .registry import tree_hash
            folder = registry.candidate_folder(candidate_id)
            registry._state(candidate_id, "Draft", actor, {"sha": tree_hash(folder), "approved_sha": ""})
            return {"candidate": candidate_id}

        task = self.runner.start("learning", engine, self.prompt(candidate_id), f"Sửa kỹ năng {row['skill_id']}",
                                 on_finish=finish, chat=chat)
        registry.audit(actor, "learning-ai", candidate_id, f"{engine} · task {task['id']}")
        return task
