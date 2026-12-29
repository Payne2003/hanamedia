"""Lưu trữ hàng đợi & trạng thái Tạo ảnh hàng loạt (Batch Image Studio — Muse Network).

Bảng `batch_image_jobs` lưu riêng biệt khỏi bảng `jobs` (tạo video) để hàng đợi ảnh độc lập hoàn toàn với
tiến trình tạo video.

Nguyên tắc an toàn cốt lõi:
- Ghi `send_state='uncertain'` (`mark_sending`) NGAY TRƯỚC khi nhấn Enter gửi tin cho Muse Network:
  nếu crash/timeout/mất mạng lúc gửi, KHÔNG BAO GIỜ tự gửi lại prompt (chuyển `needs_review`).
- Chỉ đánh dấu `done` (`mark_done`) khi có đường dẫn file ảnh thật đã tải và xác minh mở được.
- Lỗi tải ảnh chuyển `download_failed` và giữ nguyên `source_url` + `send_state='sent'` để bấm Tải lại
  hoặc tự động tải tiếp khi khởi động lại app — KHÔNG BAO GIỜ gửi lại prompt tốn lượt Muse.
"""
from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
import re
import threading
import time
import uuid

VALID_STATUSES = (
    "waiting",
    "sending",
    "running",
    "downloading",
    "done",
    "download_failed",
    "needs_review",
    "error",
)
VALID_SEND_STATES = ("unsent", "sending", "sent", "uncertain")
VALID_ASPECTS = ("16:9", "9:16", "1:1", "4:3", "3:4")

DEFAULT_AGENT_COUNT = 5
MIN_AGENT_COUNT = 1
MAX_AGENT_COUNT = 50
DEFAULT_ASPECT = "16:9"
SETTINGS_KEY = "batch_image_settings"

_HEX32_RE = re.compile(r"^[a-f0-9]{32}$")
_SQL_CHUNK_SIZE = 400

SCHEMA = """
CREATE TABLE IF NOT EXISTS batch_image_jobs (
    id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL DEFAULT '',
    ordinal INTEGER NOT NULL DEFAULT 1,
    prompt TEXT NOT NULL,
    aspect TEXT NOT NULL DEFAULT '16:9',
    account_id TEXT NOT NULL DEFAULT '',
    ref_images TEXT NOT NULL DEFAULT '[]',
    save_dir TEXT NOT NULL DEFAULT '',
    agent_count INTEGER NOT NULL DEFAULT 5,
    status TEXT NOT NULL DEFAULT 'waiting',
    phase TEXT NOT NULL DEFAULT '',
    worker_name TEXT NOT NULL DEFAULT '',
    send_state TEXT NOT NULL DEFAULT 'unsent',
    chat_url TEXT NOT NULL DEFAULT '',
    source_url TEXT NOT NULL DEFAULT '',
    file_path TEXT NOT NULL DEFAULT '',
    file_sha256 TEXT NOT NULL DEFAULT '',
    download_attempts INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT '',
    created REAL NOT NULL,
    updated REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_batch_image_status
    ON batch_image_jobs(status, ordinal, created);
"""


def _clamp_agent_count(value, default: int = DEFAULT_AGENT_COUNT) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    return max(MIN_AGENT_COUNT, min(MAX_AGENT_COUNT, parsed))


def _clean_account_id(value, *, strict: bool = False) -> str:
    acc = str(value or "").strip().lower()
    if not acc:
        return ""
    if not _HEX32_RE.fullmatch(acc):
        if strict:
            raise ValueError("Tài khoản Muse không hợp lệ.")
        return ""
    return acc


def _clean_aspect(value, *, default: str = DEFAULT_ASPECT, strict: bool = False) -> str:
    aspect = str(value or "").strip()
    if aspect in VALID_ASPECTS:
        return aspect
    if strict:
        raise ValueError(
            f"Tỉ lệ ảnh không hợp lệ (chọn: {', '.join(VALID_ASPECTS)})."
        )
    return default


def _clean_save_dir(value) -> str:
    path_str = str(value or "").strip()
    if "\x00" in path_str:
        raise ValueError("Đường dẫn thư mục lưu không hợp lệ.")
    return path_str


def _clean_ref_images(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        raw_items = [value]
    elif isinstance(value, (list, tuple)):
        raw_items = list(value)
    else:
        raise ValueError("Danh sách ảnh tham chiếu không hợp lệ.")
    result: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        text = str(item or "").strip()
        if not text:
            continue
        if "\x00" in text:
            raise ValueError("Đường dẫn ảnh tham chiếu không hợp lệ.")
        if text not in seen:
            seen.add(text)
            result.append(text)
    return result


def _decode_ref_images(raw) -> list[str]:
    if isinstance(raw, list):
        return [str(x) for x in raw if str(x or "").strip()]
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(parsed, list):
        return []
    return [str(x) for x in parsed if str(x or "").strip()]


def _verify_image_on_disk(file_path: str) -> bool:
    if not file_path:
        return False
    try:
        from . import muse_network

        ok, _ = muse_network.verify_media_file(file_path, "image")
        return bool(ok)
    except ImportError:
        path = Path(file_path)
        try:
            if not path.is_file() or path.stat().st_size <= 0:
                return False
        except OSError:
            return False
        try:
            from PIL import Image

            with Image.open(path) as img:
                img.verify()
            return True
        except Exception:
            return False


PROVIDERS = ("flow", "muse")  # flow: Veo 3 (Google Flow trong Chrome, miễn phí) · muse: Muse Network (cũ)
DEFAULT_PROVIDER = "flow"


def _clean_provider(value) -> str:
    text = str(value or "").strip().lower()
    return text if text in PROVIDERS else DEFAULT_PROVIDER


MAX_TABS = 2  # số tab Đoạn chat song song tối đa (thử nghiệm)


def _clamp_tabs(value) -> int:
    """Số tab song song: 1..MAX_TABS, giá trị lạ → 1 (hành vi cũ)."""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return 1
    return max(1, min(MAX_TABS, n))


class BatchImageStore:
    """Kho dữ liệu SQLite cho hàng đợi Tạo ảnh hàng loạt (Batch Image Studio)."""

    def __init__(self, store):
        self.store = store
        self._lock = getattr(store, "lock", None) or threading.RLock()
        self._schema_ready = False

    def ensure_schema(self, db) -> None:
        """Tạo bảng `batch_image_jobs` và chỉ mục nếu chưa tồn tại."""
        db.executescript(SCHEMA)
        self._schema_ready = True

    @contextmanager
    def _connect(self):
        connect_fn = getattr(self.store, "connect", None) or getattr(
            self.store, "_connect", None
        )
        if connect_fn is None:
            raise RuntimeError("Store không có phương thức connect().")
        with self._lock:
            with connect_fn() as db:
                if not self._schema_ready:
                    self.ensure_schema(db)
                yield db

    @staticmethod
    def _row_to_dict(row) -> dict:
        item = dict(row)
        item["ordinal"] = int(item.get("ordinal") or 1)
        item["agent_count"] = int(item.get("agent_count") or DEFAULT_AGENT_COUNT)
        item["download_attempts"] = int(item.get("download_attempts") or 0)
        item["ref_images"] = _decode_ref_images(item.get("ref_images"))
        return item

    # ── Thiết lập Batch Image Studio ──────────────────────────────────────────

    def settings(self) -> dict:
        """Đọc thiết lập Tạo ảnh hàng loạt (tự điền mặc định an toàn nếu thiếu)."""
        saved = self.store.setting(SETTINGS_KEY, {})
        if not isinstance(saved, dict):
            saved = {}
        account_id = _clean_account_id(saved.get("account_id"), strict=False)
        agent_count = _clamp_agent_count(
            saved.get("agent_count"), DEFAULT_AGENT_COUNT
        )
        aspect = _clean_aspect(
            saved.get("aspect"), default=DEFAULT_ASPECT, strict=False
        )
        save_dir = str(saved.get("save_dir") or "").strip()
        if not save_dir:
            save_dir = str(self.store.setting("output_folder", "") or "").strip()
        return {
            "account_id": account_id,
            "agent_count": agent_count,
            "aspect": aspect,
            "save_dir": save_dir,
            "queue_per_worker": bool(saved.get("queue_per_worker", False)),
            "tabs": _clamp_tabs(saved.get("tabs", 1)),
            "provider": _clean_provider(saved.get("provider")),
        }

    def save_settings(self, data: dict) -> dict:
        """Lưu thiết lập Tạo ảnh hàng loạt vào bảng `settings` của Store."""
        if data is None:
            data = {}
        if not isinstance(data, dict):
            raise ValueError("Thiết lập tạo ảnh hàng loạt không hợp lệ.")
        existing = self.store.setting(SETTINGS_KEY, {})
        if not isinstance(existing, dict):
            existing = {}

        if "account_id" in data:
            account_id = _clean_account_id(data.get("account_id"), strict=True)
        else:
            account_id = _clean_account_id(existing.get("account_id"), strict=False)

        if "agent_count" in data:
            agent_count = _clamp_agent_count(
                data.get("agent_count"), DEFAULT_AGENT_COUNT
            )
        else:
            agent_count = _clamp_agent_count(
                existing.get("agent_count"), DEFAULT_AGENT_COUNT
            )

        if "aspect" in data:
            aspect = _clean_aspect(data.get("aspect"), strict=True)
        else:
            aspect = _clean_aspect(
                existing.get("aspect"), default=DEFAULT_ASPECT, strict=False
            )

        if "save_dir" in data:
            save_dir = _clean_save_dir(data.get("save_dir"))
        else:
            save_dir = str(existing.get("save_dir") or "").strip()

        tabs = _clamp_tabs(data["tabs"]) if "tabs" in data else _clamp_tabs(existing.get("tabs", 1))
        provider = _clean_provider(data["provider"] if "provider" in data else existing.get("provider"))
        if "queue_per_worker" in data:
            queue_per_worker = bool(data.get("queue_per_worker"))
        else:
            queue_per_worker = bool(existing.get("queue_per_worker", False))

        payload = {
            "account_id": account_id,
            "agent_count": agent_count,
            "aspect": aspect,
            "save_dir": save_dir,
            "queue_per_worker": queue_per_worker,
            "tabs": tabs,
            "provider": provider,
        }
        self.store.save_setting(SETTINGS_KEY, payload)
        return self.settings()

    # ── Hàng đợi & truy vấn ───────────────────────────────────────────────────

    def enqueue(
        self,
        prompts: list[str],
        account_id: str = "",
        agent_count: int | None = None,
        aspect: str | None = None,
        save_dir: str | None = None,
        ref_images=None,
    ) -> list[dict]:
        """Thêm danh sách prompt tạo ảnh vào hàng đợi với số thứ tự nối tiếp 1-based."""
        if isinstance(prompts, str):
            raw_prompts = prompts.splitlines()
        elif isinstance(prompts, (list, tuple)):
            raw_prompts = list(prompts)
        else:
            raise ValueError("Danh sách prompt không hợp lệ.")

        cleaned_prompts = [
            text for raw in raw_prompts if (text := str(raw or "").strip())
        ]
        if not cleaned_prompts:
            raise ValueError("Nhập ít nhất một prompt tạo ảnh.")

        cfg = self.settings()
        if account_id is None:
            clean_account = cfg["account_id"]
        else:
            clean_account = _clean_account_id(account_id, strict=True)

        clean_agents = _clamp_agent_count(
            cfg["agent_count"] if agent_count is None else agent_count,
            DEFAULT_AGENT_COUNT,
        )
        clean_aspect = _clean_aspect(
            cfg["aspect"] if aspect is None else aspect,
            strict=True,
        )
        clean_save_dir = (
            cfg["save_dir"] if save_dir is None else _clean_save_dir(save_dir)
        )
        clean_refs = _clean_ref_images(ref_images)
        refs_json = json.dumps(clean_refs, ensure_ascii=False)

        batch_id = uuid.uuid4().hex
        now = time.time()
        inserted: list[dict] = []

        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT COALESCE(MAX(ordinal), 0) AS max_ord FROM batch_image_jobs"
            ).fetchone()
            start_ordinal = int(row["max_ord"] or 0) + 1

            records = []
            for offset, prompt_text in enumerate(cleaned_prompts):
                job_id = uuid.uuid4().hex
                ordinal = start_ordinal + offset
                created_ts = now + offset * 1e-6
                records.append(
                    (
                        job_id,
                        batch_id,
                        ordinal,
                        prompt_text,
                        clean_aspect,
                        clean_account,
                        refs_json,
                        clean_save_dir,
                        clean_agents,
                        "waiting",
                        "Chờ tạo ảnh",
                        "",
                        "unsent",
                        "",
                        "",
                        "",
                        "",
                        0,
                        "",
                        created_ts,
                        now,
                    )
                )
                inserted.append(
                    {
                        "id": job_id,
                        "batch_id": batch_id,
                        "ordinal": ordinal,
                        "prompt": prompt_text,
                        "aspect": clean_aspect,
                        "account_id": clean_account,
                        "ref_images": list(clean_refs),
                        "save_dir": clean_save_dir,
                        "agent_count": clean_agents,
                        "status": "waiting",
                        "phase": "Chờ tạo ảnh",
                        "worker_name": "",
                        "send_state": "unsent",
                        "chat_url": "",
                        "source_url": "",
                        "file_path": "",
                        "file_sha256": "",
                        "download_attempts": 0,
                        "error": "",
                        "created": created_ts,
                        "updated": now,
                    }
                )

            db.executemany(
                """
                INSERT INTO batch_image_jobs (
                    id, batch_id, ordinal, prompt, aspect, account_id, ref_images,
                    save_dir, agent_count, status, phase, worker_name, send_state,
                    chat_url, source_url, file_path, file_sha256, download_attempts,
                    error, created, updated
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                records,
            )

        return inserted

    def list_jobs(self, status: str = "", search: str = "") -> list[dict]:
        """Liệt kê tác vụ ảnh theo thứ tự `ordinal ASC, created ASC`."""
        clauses: list[str] = []
        params: list[object] = []

        status_filter = str(status or "").strip().lower()
        if status_filter:
            if status_filter == "active":
                clauses.append("status IN ('sending', 'running', 'downloading')")
            else:
                clauses.append("status = ?")
                params.append(status_filter)

        search_text = str(search or "").strip()
        if search_text:
            escaped = (
                search_text.replace("\\", "\\\\")
                .replace("%", "\\%")
                .replace("_", "\\_")
            )
            pattern = f"%{escaped}%"
            clauses.append(
                "(prompt LIKE ? ESCAPE '\\' OR error LIKE ? ESCAPE '\\' "
                "OR phase LIKE ? ESCAPE '\\' OR worker_name LIKE ? ESCAPE '\\' "
                "OR file_path LIKE ? ESCAPE '\\' OR CAST(ordinal AS TEXT) LIKE ? ESCAPE '\\')"
            )
            params.extend([pattern] * 6)

        where_sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = (
            "SELECT * FROM batch_image_jobs"
            + where_sql
            + " ORDER BY ordinal ASC, created ASC"
        )
        with self._connect() as db:
            rows = db.execute(sql, params).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def get_job(self, job_id: str) -> dict | None:
        """Lấy một tác vụ ảnh theo `id`."""
        jid = str(job_id or "").strip()
        if not jid:
            return None
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM batch_image_jobs WHERE id = ?", (jid,)
            ).fetchone()
        return self._row_to_dict(row) if row is not None else None

    def stats(self) -> dict:
        """Thống kê số lượng tác vụ theo trạng thái."""
        counts: dict[str, int] = {}
        with self._connect() as db:
            for row in db.execute(
                "SELECT status, COUNT(*) AS cnt FROM batch_image_jobs GROUP BY status"
            ).fetchall():
                counts[str(row["status"])] = int(row["cnt"] or 0)
        total = sum(counts.values())
        running = (
            counts.get("sending", 0)
            + counts.get("running", 0)
            + counts.get("downloading", 0)
        )
        return {
            "total": total,
            "waiting": counts.get("waiting", 0),
            "running": running,
            "done": counts.get("done", 0),
            "download_failed": counts.get("download_failed", 0),
            "needs_review": counts.get("needs_review", 0),
            "error": counts.get("error", 0),
        }

    # ── Chuyển trạng thái đợt gửi (wave) ──────────────────────────────────────

    def claim_wave(self, agent_count: int, account_id: str = "") -> list[dict]:
        """Nhận tối đa `agent_count` tác vụ `waiting` + `unsent` cũ nhất cùng `aspect` & `ref_images` để chạy 1 đợt."""
        limit = _clamp_agent_count(agent_count, DEFAULT_AGENT_COUNT)
        acc = str(account_id or "").strip().lower()
        now = time.time()
        phase = "Chuẩn bị gửi Muse Network..."

        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if acc:
                first = db.execute(
                    """
                    SELECT * FROM batch_image_jobs
                    WHERE status = 'waiting'
                      AND send_state = 'unsent'
                      AND account_id IN ('', ?)
                    ORDER BY ordinal ASC, created ASC
                    LIMIT 1
                    """,
                    (acc,),
                ).fetchone()
            else:
                first = db.execute(
                    """
                    SELECT * FROM batch_image_jobs
                    WHERE status = 'waiting'
                      AND send_state = 'unsent'
                    ORDER BY ordinal ASC, created ASC
                    LIMIT 1
                    """,
                ).fetchone()

            if first is None:
                return []

            first_aspect = first["aspect"]
            first_refs = first["ref_images"]
            first_acc = str(first["account_id"] or "").strip().lower()
            effective_acc = acc or first_acc

            if effective_acc:
                rows = db.execute(
                    """
                    SELECT * FROM batch_image_jobs
                    WHERE status = 'waiting'
                      AND send_state = 'unsent'
                      AND account_id IN ('', ?)
                      AND aspect = ?
                      AND ref_images = ?
                    ORDER BY ordinal ASC, created ASC
                    LIMIT ?
                    """,
                    (effective_acc, first_aspect, first_refs, limit),
                ).fetchall()
            else:
                rows = db.execute(
                    """
                    SELECT * FROM batch_image_jobs
                    WHERE status = 'waiting'
                      AND send_state = 'unsent'
                      AND aspect = ?
                      AND ref_images = ?
                    ORDER BY ordinal ASC, created ASC
                    LIMIT ?
                    """,
                    (first_aspect, first_refs, limit),
                ).fetchall()

            if not rows:
                return []

            ids = [str(r["id"]) for r in rows]
            placeholders = ",".join("?" for _ in ids)
            db.execute(
                f"UPDATE batch_image_jobs "
                f"SET status = 'running', phase = ?, error = '', updated = ? "
                f"WHERE id IN ({placeholders})",
                [phase, now, *ids],
            )

        claimed: list[dict] = []
        for row in rows:
            item = self._row_to_dict(row)
            item["status"] = "running"
            item["phase"] = phase
            item["error"] = ""
            item["updated"] = now
            claimed.append(item)
        return claimed

    def claim_follow(self, like_job_id: str, account_id: str = "") -> dict | None:
        """Nhận đúng 1 tác vụ `waiting` cùng `aspect` & `ref_images` với tác vụ `like_job_id` của đợt đang chạy (xếp hàng theo đệ)."""
        acc = str(account_id or "").strip().lower()
        now = time.time()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            ref = db.execute(
                "SELECT aspect, ref_images FROM batch_image_jobs WHERE id = ?", (str(like_job_id),)
            ).fetchone()
            if ref is None:
                return None
            aspect, ref_images = ref["aspect"], ref["ref_images"]
            row = db.execute(
                """
                SELECT * FROM batch_image_jobs
                WHERE status = 'waiting'
                  AND send_state = 'unsent'
                  AND account_id IN ('', ?)
                  AND aspect = ?
                  AND ref_images = ?
                ORDER BY ordinal ASC, created ASC
                LIMIT 1
                """,
                (acc, aspect, ref_images),
            ).fetchone()
            if row is None:
                return None
            db.execute(
                "UPDATE batch_image_jobs SET status = 'running', phase = ?, error = '', updated = ? WHERE id = ?",
                ("Xếp hàng: giao cho đệ vừa rảnh...", now, row["id"]),
            )
        item = self._row_to_dict(row)
        item["status"] = "running"
        item["updated"] = now
        return item

    def mark_sending(self, job_ids: list[str]) -> int:
        """Đánh dấu `sending` + `send_state='uncertain'` ngay trước khi bấm Enter."""
        ids = [str(j).strip() for j in (job_ids or []) if str(j or "").strip()]
        if not ids:
            return 0
        now = time.time()
        updated = 0
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for idx in range(0, len(ids), _SQL_CHUNK_SIZE):
                chunk = ids[idx : idx + _SQL_CHUNK_SIZE]
                placeholders = ",".join("?" for _ in chunk)
                cur = db.execute(
                    f"UPDATE batch_image_jobs "
                    f"SET status = 'sending', send_state = 'uncertain', "
                    f"    phase = 'Đang gửi tin cho Muse Network...', updated = ? "
                    f"WHERE id IN ({placeholders})",
                    [now, *chunk],
                )
                updated += cur.rowcount
        return updated

    def mark_sent(self, job_ids: list[str], chat_url: str = "") -> int:
        """Đánh dấu đã gửi thành công tới Muse Network (`send_state='sent'`)."""
        ids = [str(j).strip() for j in (job_ids or []) if str(j or "").strip()]
        if not ids:
            return 0
        now = time.time()
        url = str(chat_url or "").strip()[:500]
        updated = 0
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for idx in range(0, len(ids), _SQL_CHUNK_SIZE):
                chunk = ids[idx : idx + _SQL_CHUNK_SIZE]
                placeholders = ",".join("?" for _ in chunk)
                cur = db.execute(
                    f"UPDATE batch_image_jobs "
                    f"SET status = CASE WHEN status IN ('done', 'downloading', 'download_failed') "
                    f"                  THEN status ELSE 'running' END, "
                    f"    phase = CASE WHEN status IN ('done', 'downloading', 'download_failed') "
                    f"                 THEN phase ELSE 'Đệ đang tạo ảnh...' END, "
                    f"    send_state = 'sent', "
                    f"    chat_url = CASE WHEN ? != '' THEN ? ELSE chat_url END, "
                    f"    updated = ? "
                    f"WHERE id IN ({placeholders})",
                    [url, url, now, *chunk],
                )
                updated += cur.rowcount
        return updated

    def set_chat_url(self, job_ids: list[str], chat_url: str) -> int:
        """Ghi nhận `chat_url` ngay khi Muse chuyển hướng sang `/thread/...` mà không đổi `status`/`send_state`."""
        ids = [str(j).strip() for j in (job_ids or []) if str(j or "").strip()]
        url = str(chat_url or "").strip()[:500]
        if not ids or not url:
            return 0
        now = time.time()
        updated = 0
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for idx in range(0, len(ids), _SQL_CHUNK_SIZE):
                chunk = ids[idx : idx + _SQL_CHUNK_SIZE]
                placeholders = ",".join("?" for _ in chunk)
                cur = db.execute(
                    f"UPDATE batch_image_jobs "
                    f"SET chat_url = ?, updated = ? "
                    f"WHERE id IN ({placeholders})",
                    [url, now, *chunk],
                )
                updated += cur.rowcount
        return updated

    def mark_uncertain(self, job_ids: list[str], reason: str = "") -> int:
        """Chuyển `needs_review` + `send_state='uncertain'` khi không chắc đã gửi."""
        ids = [str(j).strip() for j in (job_ids or []) if str(j or "").strip()]
        if not ids:
            return 0
        now = time.time()
        err = str(reason or "").strip()[:500]
        updated = 0
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for idx in range(0, len(ids), _SQL_CHUNK_SIZE):
                chunk = ids[idx : idx + _SQL_CHUNK_SIZE]
                placeholders = ",".join("?" for _ in chunk)
                cur = db.execute(
                    f"UPDATE batch_image_jobs "
                    f"SET status = 'needs_review', send_state = 'uncertain', "
                    f"    phase = 'Chưa rõ đã gửi — không tự gửi lại', "
                    f"    error = ?, updated = ? "
                    f"WHERE id IN ({placeholders})",
                    [err, now, *chunk],
                )
                updated += cur.rowcount
        return updated

    def mark_unsent_requeue(self, job_ids: list[str], reason: str = "") -> int:
        """Đưa về `waiting` (`send_state='unsent'`). CHỈ gọi khi chắc chắn chưa gửi!"""
        ids = [str(j).strip() for j in (job_ids or []) if str(j or "").strip()]
        if not ids:
            return 0
        now = time.time()
        phase = str(reason or "Chờ thử lại").strip()[:300]
        updated = 0
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for idx in range(0, len(ids), _SQL_CHUNK_SIZE):
                chunk = ids[idx : idx + _SQL_CHUNK_SIZE]
                placeholders = ",".join("?" for _ in chunk)
                cur = db.execute(
                    f"UPDATE batch_image_jobs "
                    f"SET status = 'waiting', send_state = 'unsent', "
                    f"    phase = ?, error = '', updated = ? "
                    f"WHERE id IN ({placeholders})",
                    [phase, now, *chunk],
                )
                updated += cur.rowcount
        return updated

    def mark_downloading(
        self,
        job_id: str,
        source_url: str,
        worker_name: str = "",
        chat_url: str = "",
    ) -> int:
        """Đánh dấu tác vụ đang tải ảnh từ `source_url`."""
        jid = str(job_id or "").strip()
        if not jid:
            return 0
        now = time.time()
        src = str(source_url or "").strip()
        worker = str(worker_name or "").strip()[:120]
        url = str(chat_url or "").strip()[:500]
        with self._connect() as db:
            cur = db.execute(
                """
                UPDATE batch_image_jobs
                SET status = 'downloading',
                    source_url = CASE WHEN ? != '' THEN ? ELSE source_url END,
                    worker_name = CASE WHEN ? != '' THEN ? ELSE worker_name END,
                    chat_url = CASE WHEN ? != '' THEN ? ELSE chat_url END,
                    phase = 'Đang tải ảnh...',
                    error = '',
                    updated = ?
                WHERE id = ?
                """,
                (src, src, worker, worker, url, url, now, jid),
            )
            return cur.rowcount

    def mark_done(
        self,
        job_id: str,
        file_path: str,
        file_sha256: str = "",
        worker_name: str = "",
        source_url: str = "",
        attempts: int = 1,
    ) -> int:
        """CHỈ đánh dấu `done` khi `file_path` khác rỗng (đã có file ảnh thật)."""
        clean_path = str(file_path or "").strip()
        if not clean_path:
            raise ValueError("Không thể đánh dấu Xong khi chưa có file ảnh.")
        jid = str(job_id or "").strip()
        if not jid:
            return 0
        now = time.time()
        sha = str(file_sha256 or "").strip()[:128]
        worker = str(worker_name or "").strip()[:120]
        src = str(source_url or "").strip()
        dl_attempts = max(1, int(attempts or 1))
        with self._connect() as db:
            cur = db.execute(
                """
                UPDATE batch_image_jobs
                SET status = 'done',
                    phase = 'Xong',
                    send_state = 'sent',
                    file_path = ?,
                    file_sha256 = ?,
                    worker_name = CASE WHEN ? != '' THEN ? ELSE worker_name END,
                    source_url = CASE WHEN ? != '' THEN ? ELSE source_url END,
                    download_attempts = ?,
                    error = '',
                    updated = ?
                WHERE id = ?
                """,
                (clean_path, sha, worker, worker, src, src, dl_attempts, now, jid),
            )
            return cur.rowcount

    def mark_download_failed(
        self,
        job_id: str,
        error: str,
        attempts: int = 3,
        source_url: str = "",
        worker_name: str = "",
        chat_url: str = "",
    ) -> int:
        """Đánh dấu lỗi tải ảnh nhưng giữ `source_url` & `send_state='sent'` (không gửi lại prompt)."""
        jid = str(job_id or "").strip()
        if not jid:
            return 0
        now = time.time()
        err = str(error or "Lỗi tải ảnh.").strip()[:500]
        dl_attempts = max(0, int(attempts or 0))
        src = str(source_url or "").strip()
        worker = str(worker_name or "").strip()[:120]
        url = str(chat_url or "").strip()[:500]
        with self._connect() as db:
            cur = db.execute(
                """
                UPDATE batch_image_jobs
                SET status = 'download_failed',
                    phase = 'Lỗi tải ảnh — bấm Tải lại',
                    send_state = 'sent',
                    error = ?,
                    download_attempts = ?,
                    source_url = CASE WHEN ? != '' THEN ? ELSE source_url END,
                    worker_name = CASE WHEN ? != '' THEN ? ELSE worker_name END,
                    chat_url = CASE WHEN ? != '' THEN ? ELSE chat_url END,
                    updated = ?
                WHERE id = ?
                """,
                (
                    err,
                    dl_attempts,
                    src,
                    src,
                    worker,
                    worker,
                    url,
                    url,
                    now,
                    jid,
                ),
            )
            return cur.rowcount

    def mark_needs_review(
        self,
        job_id: str,
        note: str,
        worker_name: str = "",
        chat_url: str = "",
        source_url: str = "",
    ) -> int:
        """Đánh dấu cần người dùng kiểm tra thủ công."""
        jid = str(job_id or "").strip()
        if not jid:
            return 0
        now = time.time()
        err = str(note or "Cần kiểm tra").strip()[:500]
        worker = str(worker_name or "").strip()[:120]
        url = str(chat_url or "").strip()[:500]
        src = str(source_url or "").strip()
        with self._connect() as db:
            cur = db.execute(
                """
                UPDATE batch_image_jobs
                SET status = 'needs_review',
                    phase = 'Cần kiểm tra',
                    error = ?,
                    worker_name = CASE WHEN ? != '' THEN ? ELSE worker_name END,
                    chat_url = CASE WHEN ? != '' THEN ? ELSE chat_url END,
                    source_url = CASE WHEN ? != '' THEN ? ELSE source_url END,
                    updated = ?
                WHERE id = ?
                """,
                (err, worker, worker, url, url, src, src, now, jid),
            )
            return cur.rowcount

    def mark_error(
        self,
        job_id: str,
        error: str,
        send_state: str | None = None,
    ) -> int:
        """Đánh dấu tác vụ gặp lỗi."""
        jid = str(job_id or "").strip()
        if not jid:
            return 0
        now = time.time()
        err = str(error or "Lỗi.").strip()[:500]
        if send_state is not None:
            clean_state = str(send_state).strip().lower()
            if clean_state not in VALID_SEND_STATES:
                raise ValueError(f"send_state không hợp lệ: {send_state}")
            with self._connect() as db:
                cur = db.execute(
                    """
                    UPDATE batch_image_jobs
                    SET status = 'error', phase = 'Lỗi', error = ?,
                        send_state = ?, updated = ?
                    WHERE id = ?
                    """,
                    (err, clean_state, now, jid),
                )
                return cur.rowcount
        with self._connect() as db:
            cur = db.execute(
                """
                UPDATE batch_image_jobs
                SET status = 'error', phase = 'Lỗi', error = ?, updated = ?
                WHERE id = ?
                """,
                (err, now, jid),
            )
            return cur.rowcount

    # ── Thử lại / tải lại / tạo lại / khôi phục ──────────────────────────────

    def retry_failed(self) -> dict:
        """Phân loại tác vụ lỗi:
        - `error` + `unsent` -> đưa lại `waiting`
        - `download_failed` + có `source_url` -> gom vào `redownload_ids` (KHÔNG gửi lại prompt!)
        - `send_state='uncertain'` -> bỏ qua (đếm vào `skipped_uncertain`)
        """
        now = time.time()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            cur = db.execute(
                """
                UPDATE batch_image_jobs
                SET status = 'waiting', phase = 'Chờ thử lại', error = '', updated = ?
                WHERE status = 'error' AND send_state = 'unsent'
                """,
                (now,),
            )
            requeued_prompts = int(cur.rowcount or 0)

            redownload_rows = db.execute(
                """
                SELECT id FROM batch_image_jobs
                WHERE status = 'download_failed' AND (source_url != '' OR chat_url != '')
                ORDER BY ordinal ASC, created ASC
                """
            ).fetchall()
            redownload_ids = [str(r["id"]) for r in redownload_rows]

            skipped_row = db.execute(
                """
                SELECT COUNT(*) AS cnt FROM batch_image_jobs
                WHERE send_state = 'uncertain'
                  AND status NOT IN ('done', 'sending', 'running', 'downloading')
                """
            ).fetchone()
            skipped_uncertain = int(skipped_row["cnt"] or 0)

        return {
            "requeued_prompts": requeued_prompts,
            "redownload_ids": redownload_ids,
            "skipped_uncertain": skipped_uncertain,
        }

    def redownload_prepare(self, job_id: str) -> dict:
        """Chuẩn bị tải lại ảnh từ `source_url`/`chat_url` mà KHÔNG đụng `send_state` hay `prompt`."""
        jid = str(job_id or "").strip()
        now = time.time()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM batch_image_jobs WHERE id = ?", (jid,)
            ).fetchone()
            if row is None:
                raise ValueError("Không tìm thấy tác vụ ảnh.")
            source_url = str(row["source_url"] or "").strip()
            chat_url = str(row["chat_url"] or "").strip()
            if not source_url and not chat_url:
                raise ValueError(
                    "Tác vụ này chưa có link ảnh hoặc cuộc trò chuyện Muse để tải lại."
                )
            db.execute(
                """
                UPDATE batch_image_jobs
                SET status = 'downloading',
                    phase = 'Đang tải lại ảnh...',
                    error = '',
                    updated = ?
                WHERE id = ?
                """,
                (now, jid),
            )
            updated_row = db.execute(
                "SELECT * FROM batch_image_jobs WHERE id = ?", (jid,)
            ).fetchone()
        return self._row_to_dict(updated_row)

    def regenerate_job(self, job_id: str, confirmed: bool = False) -> dict:
        """Đặt lại tác vụ để tạo ảnh mới; yêu cầu xác nhận nếu `send_state == 'uncertain'`."""
        jid = str(job_id or "").strip()
        now = time.time()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM batch_image_jobs WHERE id = ?", (jid,)
            ).fetchone()
            if row is None:
                raise ValueError("Không tìm thấy tác vụ ảnh.")
            if str(row["send_state"] or "") == "uncertain" and not confirmed:
                raise ValueError(
                    "Ảnh này chưa rõ đã gửi tới Muse chưa. Cần xác nhận trước khi tạo lại."
                )
            db.execute(
                """
                UPDATE batch_image_jobs
                SET status = 'waiting',
                    send_state = 'unsent',
                    phase = 'Chờ tạo lại',
                    error = '',
                    source_url = '',
                    chat_url = '',
                    file_path = '',
                    file_sha256 = '',
                    download_attempts = 0,
                    worker_name = '',
                    updated = ?
                WHERE id = ?
                """,
                (now, jid),
            )
            updated_row = db.execute(
                "SELECT * FROM batch_image_jobs WHERE id = ?", (jid,)
            ).fetchone()
        return self._row_to_dict(updated_row)

    def missing_download_jobs(self) -> list[dict]:
        """Tìm tác vụ có `source_url`/`chat_url` nhưng chưa tải xong hoặc file ảnh trên đĩa bị mất/hỏng."""
        with self._connect() as db:
            rows = db.execute(
                """
                SELECT * FROM batch_image_jobs
                WHERE (source_url != '' OR chat_url != '')
                  AND status IN ('downloading', 'download_failed', 'done')
                ORDER BY ordinal ASC, created ASC
                """
            ).fetchall()

        missing: list[dict] = []
        for row in rows:
            job = self._row_to_dict(row)
            status = job["status"]
            if status in ("downloading", "download_failed"):
                missing.append(job)
            elif status == "done":
                file_path = str(job.get("file_path") or "").strip()
                if not file_path or not _verify_image_on_disk(file_path):
                    missing.append(job)
        return missing

    def recover_interrupted(self) -> dict:
        """Khôi phục an toàn các tác vụ dở dang khi khởi động lại ứng dụng."""
        now = time.time()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            cur_sending = db.execute(
                """
                UPDATE batch_image_jobs
                SET status = 'needs_review',
                    send_state = 'uncertain',
                    phase = 'Cần kiểm tra (gián đoạn khi gửi)',
                    error = CASE WHEN error != '' THEN error
                                 ELSE 'Ứng dụng bị tắt trong lúc gửi tới Muse Network — không tự gửi lại.' END,
                    updated = ?
                WHERE status = 'sending'
                """,
                (now,),
            )
            cur_running_sent = db.execute(
                """
                UPDATE batch_image_jobs
                SET status = 'needs_review',
                    phase = 'Cần kiểm tra (app đóng khi đang tạo)',
                    error = CASE WHEN error != '' THEN error
                                 ELSE 'Ứng dụng bị tắt khi Muse đang tạo ảnh — mở cuộc trò chuyện để kiểm tra.' END,
                    updated = ?
                WHERE status = 'running' AND send_state = 'sent'
                """,
                (now,),
            )
            cur_running_uncertain = db.execute(
                """
                UPDATE batch_image_jobs
                SET status = 'needs_review',
                    send_state = 'uncertain',
                    phase = 'Cần kiểm tra (gián đoạn khi gửi)',
                    error = CASE WHEN error != '' THEN error
                                 ELSE 'Chưa rõ trạng thái gửi khi ứng dụng tắt — không tự gửi lại.' END,
                    updated = ?
                WHERE status = 'running' AND send_state NOT IN ('unsent', 'sent')
                """,
                (now,),
            )
            cur_running_unsent = db.execute(
                """
                UPDATE batch_image_jobs
                SET status = 'waiting',
                    phase = 'Chờ tạo ảnh',
                    error = '',
                    updated = ?
                WHERE status = 'running' AND send_state = 'unsent'
                """,
                (now,),
            )
        return {
            "sending_uncertain": int(cur_sending.rowcount or 0)
            + int(cur_running_uncertain.rowcount or 0),
            "running_sent": int(cur_running_sent.rowcount or 0),
            "requeued_unsent": int(cur_running_unsent.rowcount or 0),
        }

    # ── Xóa & tổng hợp snapshot ───────────────────────────────────────────────

    def delete_jobs(self, ids: list[str]) -> int:
        """Xóa các tác vụ theo danh sách `ids`, trả về số dòng đã xóa."""
        if not isinstance(ids, (list, tuple, set)):
            raise ValueError("Danh sách ID cần xóa không hợp lệ.")
        clean_ids = list(
            dict.fromkeys(str(i).strip() for i in ids if str(i or "").strip())
        )
        if not clean_ids:
            return 0
        deleted = 0
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for idx in range(0, len(clean_ids), _SQL_CHUNK_SIZE):
                chunk = clean_ids[idx : idx + _SQL_CHUNK_SIZE]
                placeholders = ",".join("?" for _ in chunk)
                cur = db.execute(
                    f"DELETE FROM batch_image_jobs WHERE id IN ({placeholders})",
                    chunk,
                )
                deleted += int(cur.rowcount or 0)
        return deleted

    def clear_finished(self) -> int:
        """Xóa các tác vụ đã hoàn tất (`status = 'done'`)."""
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            cur = db.execute("DELETE FROM batch_image_jobs WHERE status = 'done'")
            return int(cur.rowcount or 0)

    def snapshot(self) -> dict:
        """Trả ảnh chụp trạng thái hiện tại cho UI/API."""
        return {
            "settings": self.settings(),
            "stats": self.stats(),
            "jobs": self.list_jobs(),
        }
