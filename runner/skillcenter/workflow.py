"""Workflow Builder: máy trạng thái công việc theo dự án và Scene ID.

Trạng thái:  Pending → Ready → Running → Reviewing → Approved → Completed,  cùng Failed / Blocked / Cancelled.
Quy tắc thử lại:
  - Việc KHÔNG tốn phí (phân tích, viết prompt, QC…): thử lại tự động tối đa max_attempts lần.
  - Việc TỐN PHÍ (tạo video trên nền tảng): không bao giờ tự thử lại. Đã đánh dấu "đã gửi" thì chỉ thử lại khi kết quả đã
    được XÁC MINH là hỏng / không có, và người dùng xác nhận rõ (confirm). Chưa xác minh → từ chối.
    (Cùng tinh thần chặn sẵn có ở production.transition và hana_short/flow.py: SUBMITTING → BLOCKED, không gửi lại.)
Bảng sản xuất cũ (production_tasks: waiting / working / done / error) KHÔNG bị thay: production_view() chỉ hiển thị nó
theo trạng thái mới.
"""
import json
import sqlite3
from contextlib import contextmanager
import threading
import time
from pathlib import Path

from .security import redact

STATES = ("Pending", "Ready", "Running", "Reviewing", "Approved", "Completed", "Failed", "Blocked", "Cancelled")
TERMINAL = ("Completed", "Cancelled")
TRANSITIONS = {
    "Pending": ("Ready", "Blocked", "Cancelled"),
    "Ready": ("Running", "Pending", "Blocked", "Cancelled"),
    "Running": ("Reviewing", "Completed", "Failed", "Blocked", "Cancelled"),
    "Reviewing": ("Approved", "Failed", "Ready"),
    "Approved": ("Completed", "Reviewing"),
    "Failed": ("Ready", "Cancelled"),
    "Blocked": ("Ready", "Failed", "Reviewing", "Cancelled"),
    "Completed": ("Reviewing",),
    "Cancelled": (),
}
PRODUCTION_MAP = {"waiting": "Pending", "working": "Running", "done": "Completed", "error": "Failed"}
COSTLY_STEPS = ("rendering",)
PER_SCENE = ("prompt", "rendering", "qc")


class FlowError(ValueError):
    pass


class WorkflowBoard:
    def __init__(self, home_getter):
        self.home_getter = home_getter
        self.lock = threading.RLock()

    def _open(self):
        base = Path(self.home_getter()) / "skillcenter"
        base.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(base / "workflow.sqlite3", timeout=10)
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE IF NOT EXISTS items (id INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT, workflow TEXT, scene_id TEXT,
                step TEXT, title TEXT, skill TEXT, engine TEXT, state TEXT, attempts INTEGER DEFAULT 0,
                max_attempts INTEGER DEFAULT 2, costly INTEGER DEFAULT 0, submitted INTEGER DEFAULT 0, verified TEXT DEFAULT '',
                review INTEGER DEFAULT 1, depends TEXT DEFAULT '[]', error TEXT DEFAULT '', note TEXT DEFAULT '',
                created REAL, updated REAL);
            CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, item_id INTEGER, at REAL, actor TEXT,
                source TEXT, target TEXT, note TEXT);
            CREATE INDEX IF NOT EXISTS items_project ON items(project);
        """)
        from ..db_schema import ensure_version
        ensure_version(db, "skill_workflow", 1, "Skill Center workflow board schema")
        return db

    @contextmanager
    def connect(self):
        """Kết nối có giao dịch, luôn đóng sau khi dùng (with self.connect() as db)."""
        db = self._open()
        try:
            with db:
                yield db
        finally:
            db.close()

    # ---- tạo ----
    def create_plan(self, project, workflow, order, assignment, scene_ids=(), actor="system"):
        """Tạo việc cho một dự án theo thứ tự agent (Assignments.plan) — việc cho từng Scene ID ở các bước theo cảnh."""
        project = str(project or "").strip()[:80]
        if not project:
            raise FlowError("Đặt tên dự án.")
        scenes = [str(s).strip()[:40] for s in scene_ids if str(s).strip()][:200]
        with self.lock, self.connect() as db:
            if db.execute("SELECT 1 FROM items WHERE project=? AND state NOT IN ('Completed','Cancelled') LIMIT 1",
                          (project,)).fetchone():
                raise FlowError("Dự án này đang có việc chưa xong. Hủy hoặc hoàn thành trước khi tạo kế hoạch mới.")
            ids = {}  # (step, scene) -> id
            now = time.time()
            for step in order:
                value = assignment.get(step) or {}
                targets = scenes if (step in PER_SCENE and scenes) else [""]
                for scene in targets:
                    depends = []
                    for dep in value.get("depends") or []:
                        if (dep, scene) in ids:
                            depends.append(ids[(dep, scene)])
                        else:
                            depends += [v for (s, _), v in ids.items() if s == dep]
                    skill = ",".join(value.get("skills") or [])
                    cursor = db.execute(
                        "INSERT INTO items(project,workflow,scene_id,step,title,skill,engine,state,max_attempts,costly,review,"
                        "depends,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (project, workflow, scene, step, step + (f" · {scene}" if scene else ""), skill,
                         value.get("engine", "auto"), "Pending", 0 if step in COSTLY_STEPS else 2,
                         int(step in COSTLY_STEPS), int(step not in ("master",)), json.dumps(sorted(set(depends))), now, now))
                    ids[(step, scene)] = cursor.lastrowid
                    db.execute("INSERT INTO events(item_id,at,actor,source,target,note) VALUES(?,?,?,?,?,?)",
                               (cursor.lastrowid, now, actor, "", "Pending", "Tạo kế hoạch"))
        self.refresh(project)
        return self.items(project)

    def add_item(self, project, step, title, scene_id="", costly=False, depends=(), workflow="", actor="system"):
        now = time.time()
        with self.lock, self.connect() as db:
            cursor = db.execute(
                "INSERT INTO items(project,workflow,scene_id,step,title,skill,engine,state,max_attempts,costly,depends,created,updated)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (str(project)[:80], workflow, str(scene_id)[:40], str(step)[:40], str(title)[:200], "", "auto", "Pending",
                 0 if costly else 2, int(bool(costly)), json.dumps([int(d) for d in depends]), now, now))
            db.execute("INSERT INTO events(item_id,at,actor,source,target,note) VALUES(?,?,?,?,?,?)",
                       (cursor.lastrowid, now, actor, "", "Pending", "Thêm việc"))
            item_id = cursor.lastrowid
        self.refresh(project)
        return self.item(item_id)

    # ---- đọc ----
    def item(self, item_id):
        with self.connect() as db:
            row = db.execute("SELECT * FROM items WHERE id=?", (int(item_id),)).fetchone()
        if not row:
            raise FlowError("Không tìm thấy việc.")
        return self._row(row)

    @staticmethod
    def _row(row):
        data = dict(row)
        data["depends"] = json.loads(data["depends"] or "[]")
        data["costly"] = bool(data["costly"])
        data["submitted"] = bool(data["submitted"])
        data["actions"] = list(TRANSITIONS.get(data["state"], ()))
        return data

    def items(self, project=None):
        with self.connect() as db:
            rows = db.execute("SELECT * FROM items" + (" WHERE project=?" if project else "") + " ORDER BY project, id",
                              (project,) if project else ()).fetchall()
        return [self._row(r) for r in rows]

    def projects(self):
        with self.connect() as db:
            rows = db.execute("SELECT project, workflow, state, count(*) n FROM items GROUP BY project, state").fetchall()
        out = {}
        for row in rows:
            entry = out.setdefault(row["project"], {"project": row["project"], "workflow": row["workflow"], "counts": {}})
            entry["counts"][row["state"]] = row["n"]
        return list(out.values())

    def events(self, item_id=None, limit=200):
        with self.connect() as db:
            rows = db.execute("SELECT * FROM events" + (" WHERE item_id=?" if item_id else "") + " ORDER BY id DESC LIMIT ?",
                              ((int(item_id), int(limit)) if item_id else (int(limit),))).fetchall()
        return [dict(r) for r in rows]

    # ---- chuyển trạng thái ----
    def _move(self, db, item, target, actor, note="", **fields):
        if target not in TRANSITIONS.get(item["state"], ()):
            raise FlowError(f"Không chuyển được từ {item['state']} sang {target}.")
        sets, args = ["state=?", "updated=?"], [target, time.time()]
        for key, value in fields.items():
            sets.append(f"{key}=?")
            args.append(value)
        db.execute(f"UPDATE items SET {', '.join(sets)} WHERE id=?", args + [item["id"]])
        db.execute("INSERT INTO events(item_id,at,actor,source,target,note) VALUES(?,?,?,?,?,?)",
                   (item["id"], time.time(), str(actor)[:40], item["state"], target, redact(note)[:600]))

    def refresh(self, project):
        """Pending → Ready khi mọi việc phụ thuộc đã Completed; → Blocked khi một việc phụ thuộc Failed / Cancelled."""
        with self.lock, self.connect() as db:
            rows = {r["id"]: self._row(r) for r in db.execute("SELECT * FROM items WHERE project=?", (project,))}
            changed = True
            while changed:
                changed = False
                for item in rows.values():
                    if item["state"] != "Pending":
                        continue
                    deps = [rows[d] for d in item["depends"] if d in rows]
                    if any(d["state"] in ("Failed", "Cancelled", "Blocked") for d in deps):
                        reason = ("Việc phụ thuộc đã bị hủy" if any(d["state"] == "Cancelled" for d in deps)
                                  else "Việc phụ thuộc bị lỗi" if any(d["state"] == "Failed" for d in deps)
                                  else "Việc phụ thuộc đang bị chặn")
                        self._move(db, item, "Blocked", "system", reason)
                        item["state"] = "Blocked"
                        changed = True
                    elif all(d["state"] == "Completed" for d in deps):
                        self._move(db, item, "Ready", "system", "Đủ điều kiện chạy")
                        item["state"] = "Ready"
                        changed = True

    def transition(self, item_id, target, actor, note=""):
        item = self.item(item_id)
        if target not in STATES:
            raise FlowError("Trạng thái không hợp lệ.")
        if target == "Ready" and item["state"] in ("Failed", "Blocked"):
            return self.retry(item_id, actor, note=note)
        if target == "Running" and item["costly"]:
            raise FlowError("Việc tạo video tốn phí không chạy từ Workflow Builder: xếp prompt vào Studio rồi người dùng "
                            "tự bấm gửi. Bấm «Đã gửi» để ghi nhận.")
        if target == "Completed" and item["review"] and item["state"] == "Running":
            raise FlowError("Việc này cần duyệt: chuyển sang Reviewing trước.")
        if target in ("Reviewing", "Approved", "Completed") and item["costly"] and item["verified"] != "ok":
            raise FlowError("Chưa xác minh kết quả video: bấm «Xác minh: có kết quả» trước khi hoàn thành.")
        with self.lock, self.connect() as db:
            fields = {}
            if target == "Running":
                fields["attempts"] = item["attempts"] + 1
            if target == "Failed":
                fields["error"] = redact(note)[:600]
            self._move(db, item, target, actor, note, **fields)
        self.refresh(item["project"])
        return self.item(item_id)

    def mark_submitted(self, item_id, actor, note=""):
        """Ghi nhận tác vụ tốn phí đã được gửi lên nền tảng (người dùng bấm gửi). Từ đây không có thử lại tự động."""
        item = self.item(item_id)
        if not item["costly"]:
            raise FlowError("Chỉ dùng cho việc tạo video tốn phí.")
        if not (item["state"] == "Ready" or (item["state"] == "Running" and not item["submitted"])):
            raise FlowError(f"Không ghi nhận gửi được ở trạng thái {item['state']} (việc lỗi phải qua «Thử lại» có xác minh "
                            "và xác nhận trước).")
        with self.lock, self.connect() as db:
            if item["state"] == "Running":
                db.execute("UPDATE items SET submitted=1, verified='', updated=? WHERE id=?", (time.time(), item["id"]))
            else:
                self._move(db, item, "Running", actor, note or "Người dùng đã gửi tác vụ", submitted=1, verified="",
                           attempts=item["attempts"] + 1)
        return self.item(item_id)

    def verify(self, item_id, result, actor, note=""):
        """Xác minh kết quả tác vụ tốn phí đã gửi: ok (có video) → Reviewing; failed (không có / hỏng) → Failed."""
        item = self.item(item_id)
        if not item["costly"] or not item["submitted"]:
            raise FlowError("Chỉ xác minh việc tạo video đã gửi.")
        if result not in ("ok", "failed"):
            raise FlowError("Kết quả xác minh phải là ok hoặc failed.")
        with self.lock, self.connect() as db:
            db.execute("UPDATE items SET verified=?, updated=? WHERE id=?", (result, time.time(), item["id"]))
            item["verified"] = result
            if item["state"] in ("Running", "Blocked"):
                self._move(db, item, "Reviewing" if result == "ok" else "Failed", actor, note or f"Xác minh: {result}",
                           **({"error": redact(note)[:600] or "Xác minh: không có kết quả"} if result == "failed" else {}))
        self.refresh(item["project"])
        return self.item(item_id)

    def retry(self, item_id, actor, confirm=False, note=""):
        item = self.item(item_id)
        if item["state"] not in ("Failed", "Blocked"):
            raise FlowError("Chỉ thử lại việc đang Failed / Blocked.")
        if item["costly"]:
            if item["submitted"] and item["verified"] != "failed":
                raise FlowError("Tác vụ tạo video đã gửi nhưng CHƯA xác minh kết quả. Không gửi lại: kiểm tra trên nền tảng / "
                                "thư mục tải về, rồi bấm «Xác minh» trước.")
            if not confirm:
                raise FlowError("Thử lại tác vụ tạo video sẽ phát sinh chi phí: cần xác nhận rõ.")
        elif item["attempts"] >= item["max_attempts"] and not confirm:
            raise FlowError(f"Đã thử {item['attempts']} lần (giới hạn {item['max_attempts']}): cần xác nhận để thử thêm.")
        with self.lock, self.connect() as db:
            self._move(db, item, "Ready", actor, note or ("Thử lại (đã xác nhận)" if confirm else "Thử lại"),
                       submitted=0 if item["costly"] else item["submitted"], verified="")
        return self.item(item_id)

    def auto_retry(self, project, actor="system"):
        """Thử lại tự động các việc KHÔNG tốn phí còn lượt. Việc tốn phí luôn bỏ qua."""
        retried = []
        for item in self.items(project):
            if item["state"] == "Failed" and not item["costly"] and item["attempts"] < item["max_attempts"]:
                retried.append(self.retry(item["id"], actor, note="Tự thử lại (việc không tốn phí)")["id"])
        return retried

    def cancel_project(self, project, actor):
        with self.lock, self.connect() as db:
            rows = [self._row(r) for r in db.execute("SELECT * FROM items WHERE project=?", (project,))]
            for item in rows:
                if "Cancelled" in TRANSITIONS.get(item["state"], ()):
                    self._move(db, item, "Cancelled", actor, "Hủy dự án")
        return self.items(project)


def production_view(snapshot):
    """Bảng sản xuất cũ → trạng thái mới (chỉ để hiển thị, không ghi). Bước 'video' là việc tốn phí."""
    out = []
    for task in (snapshot or {}).get("tasks") or []:
        state = PRODUCTION_MAP.get(task.get("status"), "Pending")
        if state == "Pending" and task.get("ready"):
            state = "Ready"
        out.append({"id": task.get("id"), "stage": task.get("stage"), "scene": task.get("scene_no") or task.get("scene"),
                    "state": state, "costly": task.get("stage") == "video", "attempts": task.get("attempts", 0),
                    "legacy_status": task.get("status")})
    return out
