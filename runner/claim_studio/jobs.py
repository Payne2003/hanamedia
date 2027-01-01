"""Trạng thái từng cảnh của một dự án Claim Studio, lưu SQLite trong thư mục dự án.

Máy trạng thái chống gửi trùng: cảnh chỉ chuyển sang `sending` ngay trước khi bấm Tạo. Nếu app thoát khi đang
`sending` hoặc `running` mà không rõ kết quả thì khi mở lại đánh dấu `uncertain`, KHÔNG tự gửi lại.
"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from copy import copy
from dataclasses import dataclass
from pathlib import Path

WAITING = "waiting"        # chưa gửi
SENDING = "sending"        # đang bấm Tạo (ghi trước khi bấm)
RUNNING = "running"        # Flow đã nhận, đang tạo
DOWNLOADED = "downloaded"  # đã tải về, chưa lưu vào dự án
DONE = "done"              # đã lưu vào Ảnh/ hoặc Video/
ERROR = "error"            # lỗi rõ ràng, có thể thử lại
UNCERTAIN = "uncertain"    # đã bấm Tạo nhưng không rõ kết quả: cần kiểm tra; chỉ gửi lại khi người dùng bấm Chạy
REVIEW = "review"          # cần người kiểm tra (không xác định được cảnh)

STATES = (WAITING, SENDING, RUNNING, DOWNLOADED, DONE, ERROR, UNCERTAIN, REVIEW)
KINDS = ("image", "video")


@dataclass
class SceneJob:
    kind: str
    scene: int
    state: str = WAITING
    detail: str = ""
    handle: str = ""  # mã ô kết quả trên Flow, để đổi tên và tải đúng ô
    account: int = 0


class JobStore:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.save_lock = threading.Lock()
        self.account = 0
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS scene_jobs (
                kind TEXT NOT NULL, scene INTEGER NOT NULL, state TEXT NOT NULL,
                detail TEXT NOT NULL DEFAULT '', handle TEXT NOT NULL DEFAULT '',
                PRIMARY KEY (kind, scene))""")
            if "account" not in {r["name"] for r in db.execute("PRAGMA table_info(scene_jobs)")}:
                db.execute("ALTER TABLE scene_jobs ADD COLUMN account INTEGER NOT NULL DEFAULT 0")
            # Mở lại app: việc đang gửi/chạy mà không rõ kết quả thì đánh dấu cần kiểm tra, không gửi lại.
            db.execute("UPDATE scene_jobs SET state=?, detail=? WHERE state IN (?, ?)",
                       (UNCERTAIN, "Thoát app khi đang gửi. Kiểm tra Flow trước khi tạo lại.", SENDING, RUNNING))

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        finally:
            db.close()

    def ensure(self, kind: str, scenes) -> None:
        """Tạo dòng `waiting` cho các cảnh chưa có; cảnh đã có thì giữ nguyên."""
        with self._lock, self._connect() as db:
            db.executemany("INSERT OR IGNORE INTO scene_jobs (kind, scene, state) VALUES (?, ?, ?)",
                           [(kind, int(n), WAITING) for n in scenes])

    def requeue_uncertain(self, kind: str) -> int:
        """Đưa các cảnh chưa có ảnh (lỗi, hoặc không rõ kết quả) về hàng chờ. Người dùng bấm Chạy mới làm việc này."""
        with self._lock, self._connect() as db:
            cur = db.execute("UPDATE scene_jobs SET state=?, detail=?, handle='' WHERE kind=? AND state IN (?, ?, ?)",
                             (WAITING, "Gửi lại theo yêu cầu người dùng.", kind, UNCERTAIN, ERROR, REVIEW))
            return cur.rowcount

    def get(self, kind: str, scene: int) -> SceneJob | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM scene_jobs WHERE kind=? AND scene=?", (kind, scene)).fetchone()
        return SceneJob(**dict(row)) if row else None

    def list(self, kind: str) -> list[SceneJob]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM scene_jobs WHERE kind=? ORDER BY scene", (kind,)).fetchall()
        return [SceneJob(**dict(r)) for r in rows]

    def set_state(self, kind: str, scene: int, state: str, detail: str = "", handle: str | None = None) -> None:
        if state not in STATES:
            raise ValueError(f"Trạng thái không hợp lệ: {state}")
        with self._lock, self._connect() as db:
            if handle is None:
                db.execute("UPDATE scene_jobs SET state=?, detail=? WHERE kind=? AND scene=?",
                           (state, detail, kind, scene))
            else:
                db.execute("UPDATE scene_jobs SET state=?, detail=?, handle=? WHERE kind=? AND scene=?",
                           (state, detail, handle, kind, scene))

    def distribute(self, scenes, accounts):
        """Assign pending scenes once. Copies share locks and never run crash recovery again."""
        self.ensure("image", scenes)
        groups = {account: [] for account in accounts}
        pending = [job.scene for job in self.list("image") if job.scene in scenes and job.state == WAITING]
        with self._lock, self._connect() as db:
            db.execute("UPDATE scene_jobs SET account=0 WHERE kind='image' AND state=?", (WAITING,))
            for index, scene in enumerate(pending):
                account = accounts[index % len(accounts)]
                groups[account].append(scene)
                db.execute("UPDATE scene_jobs SET account=? WHERE kind='image' AND scene=?", (account, scene))
        return groups

    def for_account(self, account):
        view = copy(self)
        view.account = account
        return view

    def transfer_waiting(self, targets):
        """Only move unsent work. A scene being submitted or downloaded stays with its owner."""
        with self._lock, self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("SELECT scene FROM scene_jobs WHERE kind='image' AND account=? AND state=? ORDER BY scene",
                              (self.account, WAITING)).fetchall()
            for index, row in enumerate(rows):
                target = targets[index % len(targets)]
                db.execute("""UPDATE scene_jobs SET account=?, detail=?, handle=''
                              WHERE kind='image' AND scene=? AND account=? AND state=?""",
                           (target, f"Chuyển từ Flow {self.account} sang Flow {target}.",
                            row["scene"], self.account, WAITING))
        return targets[:len(rows)]

    def claim_waiting(self, kind: str, limit: int) -> list[SceneJob]:
        """Lấy tối đa `limit` cảnh chờ theo số cảnh, chuyển sang `sending` trong cùng một giao dịch."""
        with self._lock, self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("SELECT * FROM scene_jobs WHERE kind=? AND state=? AND (?=0 OR account=?) ORDER BY scene LIMIT ?",
                              (kind, WAITING, self.account, self.account, int(limit))).fetchall()
            for r in rows:
                db.execute("UPDATE scene_jobs SET state=?, detail='' WHERE kind=? AND scene=?",
                           (SENDING, kind, r["scene"]))
        return [SceneJob(**{**dict(r), "state": SENDING, "detail": ""}) for r in rows]

    def counts(self, kind: str) -> dict[str, int]:
        out = {s: 0 for s in STATES}
        with self._connect() as db:
            for r in db.execute("SELECT state, COUNT(*) AS n FROM scene_jobs WHERE kind=? AND (?=0 OR account=?) GROUP BY state",
                                (kind, self.account, self.account)):
                out[r["state"]] = r["n"]
        return out
