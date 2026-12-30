"""Trạng thái dùng chung của một dự án trong không gian Viết kịch bản (5 bước).

Chỉ lưu LỰA CHỌN và TRẠNG THÁI hiển thị (bước hiện tại, sườn đã chọn, Skill từng mô-đun, cảnh bị khóa, phạm vi xuất).
Nội dung kịch bản / prompt vẫn nằm trong dự án JSON + _review/ do backend quản lý (có phiên bản, có khôi phục) — không sao chép
sang đây, và KHÔNG lưu bí mật (token, cookie, API key) nào vào trạng thái này.

- Nhiều dự án: mỗi dự án một mục theo đường dẫn file; `current` là dự án đang mở.
- Tự lưu có debounce: gọi touch() nhiều lần chỉ ghi một lần sau `delay` giây (QTimer do giao diện cấp qua `scheduler`).
- Di trú an toàn: migrate() chạy lại nhiều lần không đổi kết quả; trước khi đổi phiên bản có chụp bản sao lưu.
- Kết quả AI trả về muộn không ghi đè chỗ người dùng đã sửa: dùng `claim()` / `still_current()` (số thế hệ).
"""
from __future__ import annotations

import copy
import time

VERSION = 2
STEPS = ("outline", "script", "prompts", "review", "export")
STEP_NAMES = {"outline": "Sườn kịch bản", "script": "Viết kịch bản", "prompts": "Viết Prompt", "review": "Kiểm duyệt", "export": "Xuất kết quả"}
MODULES = ("outline", "script", "prompt", "review", "image", "video", "narration", "voice")
SCOPES = ("project", "chapter", "selected", "approved")
STORE_NAME = "hana-script-projects"
BACKUP_NAME = "hana-script-projects-backup"
FORBIDDEN = ("token", "cookie", "password", "secret", "api_key", "apikey", "authorization")


def default_project(file="", name=""):
    return {"file": file, "name": name, "outline": "", "step": "outline", "skills": {}, "locked": [], "scope": "project",
            "chapter": "", "selected": [], "errors": {}, "updated": 0, "created": time.time()}


def migrate(data):
    """Đưa dữ liệu cũ về VERSION hiện tại. Chạy lại nhiều lần không đổi kết quả (idempotent)."""
    data = copy.deepcopy(data) if isinstance(data, dict) else {}
    data.setdefault("projects", {})
    data.setdefault("current", "")
    if not isinstance(data["projects"], dict):
        data["projects"] = {}
    for file, p in list(data["projects"].items()):
        if not isinstance(p, dict):
            data["projects"].pop(file)
            continue
        base = default_project(file, p.get("name") or "")
        for k, v in base.items():
            p.setdefault(k, v)
        if p["step"] not in STEPS:
            p["step"] = "outline"
        if p["scope"] not in SCOPES:
            p["scope"] = "project"
        if not isinstance(p["skills"], dict):
            p["skills"] = {}
        p["skills"] = {m: s for m, s in p["skills"].items() if m in MODULES and isinstance(s, str)}
        p["locked"] = sorted({int(x) for x in p["locked"] if str(x).lstrip("-").isdigit() and int(x) > 0})
        for bad in [k for k in p if any(w in k.lower() for w in FORBIDDEN)]:  # không bao giờ giữ khóa giống bí mật
            p.pop(bad)
    data["version"] = VERSION
    return data


class MemoryStore:
    def __init__(self):
        self.data = {}

    def load(self, name):
        return copy.deepcopy(self.data.get(name))

    def save(self, name, value):
        self.data[name] = copy.deepcopy(value)


class PrefsStore:
    def __init__(self):
        from ..settings_store import prefs
        self.prefs = prefs

    def load(self, name):
        return self.prefs.get_json(name, None)

    def save(self, name, value):
        self.prefs.set_json(name, value)


class ProjectState:
    def __init__(self, store=None, scheduler=None, delay=0.6, clock=time.time):
        """scheduler(delay, fn): hẹn gọi fn sau delay giây (giao diện truyền QTimer.singleShot); None = ghi ngay."""
        self.store = store or MemoryStore()
        self.scheduler = scheduler
        self.delay = delay
        self.clock = clock
        raw = self.store.load(STORE_NAME)
        if isinstance(raw, dict) and raw.get("version") != VERSION and raw.get("projects"):
            self.store.save(BACKUP_NAME, raw)    # chụp bản sao lưu trước khi di trú
        self.data = migrate(raw)
        self._pending = False
        self.saved_at = 0.0
        self.generation = {}                     # file -> số thế hệ chỉnh sửa của người dùng
        if isinstance(raw, dict) and raw.get("version") != VERSION:
            self.flush(force=True)               # ghi bản đã di trú

    @property
    def pending(self):
        """Có thay đổi đang chờ ghi (debounce) hay không — giao diện dùng để hiện «Đang lưu…»."""
        return self._pending

    # ---- dự án ----
    @property
    def current(self):
        return self.data["current"]

    def project(self, file=None):
        file = file if file is not None else self.current
        return self.data["projects"].get(file)

    def open(self, file, name=""):
        """Mở (hoặc tạo mục cho) một dự án và đặt làm dự án hiện tại."""
        if not file:
            raise ValueError("Thiếu đường dẫn dự án.")
        p = self.data["projects"].setdefault(file, default_project(file, name))
        if name and not p.get("name"):
            p["name"] = name
        self.data["current"] = file
        self.touch()
        return p

    def close(self):
        self.data["current"] = ""
        self.touch()

    def forget(self, file):
        self.data["projects"].pop(file, None)
        if self.data["current"] == file:
            self.data["current"] = ""
        self.touch()

    def duplicate(self, src, dst, name=""):
        """Chép lựa chọn (không chép nội dung) từ dự án src sang dự án dst vừa được backend nhân bản."""
        base = copy.deepcopy(self.data["projects"].get(src) or default_project(src))
        base.update(file=dst, name=name or base.get("name", ""), created=self.clock(), errors={})
        self.data["projects"][dst] = base
        self.data["current"] = dst
        self.touch()
        return base

    # ---- thuộc tính ----
    def set(self, key, value, file=None):
        p = self.project(file)
        if p is None:
            raise ValueError("Chưa mở dự án.")
        p[key] = value
        self.edited(p["file"])
        self.touch()

    def set_step(self, step):
        if step not in STEPS:
            raise ValueError("Bước không hợp lệ.")
        p = self.project()
        if p is not None:   # chuyển bước không phải là sửa nội dung: không tăng thế hệ (nếu không kết quả Agent bị coi là cũ)
            p["step"] = step
            self.touch()

    def set_skill(self, module, skill_id, file=None):
        if module not in MODULES:
            raise ValueError("Mô-đun không dùng Skill.")
        p = self.project(file)
        if p is None:
            raise ValueError("Chưa mở dự án.")
        if skill_id:
            p["skills"][module] = str(skill_id)
        else:
            p["skills"].pop(module, None)
        self.touch()

    def skill(self, module, file=None):
        p = self.project(file)
        return (p or {}).get("skills", {}).get(module, "")

    def lock(self, scene, on=True, file=None):
        p = self.project(file)
        if p is None:
            raise ValueError("Chưa mở dự án.")
        s = set(p["locked"])
        (s.add if on else s.discard)(int(scene))
        p["locked"] = sorted(s)
        self.touch()

    def locked(self, file=None):
        return set((self.project(file) or {}).get("locked", []))

    def set_error(self, step, message, file=None):
        p = self.project(file)
        if p is not None:
            if message:
                p["errors"][step] = str(message)[:300]
            else:
                p["errors"].pop(step, None)
            self.touch()

    # ---- chống ghi đè ----
    def edited(self, file):
        self.generation[file] = self.generation.get(file, 0) + 1

    def claim(self, file=None):
        """Ghi lại 'thế hệ' trước khi giao việc cho AI; AI xong thì hỏi still_current(token)."""
        file = file or self.current
        return (file, self.generation.get(file, 0))

    def still_current(self, token):
        file, gen = token
        return self.generation.get(file, 0) == gen

    # ---- lưu có debounce ----
    def touch(self):
        p = self.project()
        if p is not None:
            p["updated"] = self.clock()
        if self.scheduler is None:
            return self.flush(force=True)
        if not self._pending:
            self._pending = True
            self.scheduler(self.delay, self.flush)

    def flush(self, force=False):
        if not (self._pending or force):
            return False
        self._pending = False
        self.store.save(STORE_NAME, self.data)
        self.saved_at = self.clock()
        return True
