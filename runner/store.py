import json
import hashlib
import math
import re
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

from .content import apply_fields, parse_structured
from .media import SOURCES as MEDIA_SOURCES, MediaLibrary
from .references import (JOB_REF_COLUMNS, REF_PHASE, SCHEMA as REFERENCE_SCHEMA, ReferenceStudio,
                         migrate as migrate_references)
from .characters import (JOB_COLUMNS, MAX_REFERENCE_IMAGES as MAX_IMAGES, SCHEMA as CHARACTER_SCHEMA, CharacterRegistry,
                         migrate as migrate_characters)


def folder_name(value):
    """Tên thư mục dự án người dùng đặt: bỏ ký tự Windows không cho phép, tối đa 80 ký tự. Trống = lưu thẳng."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", str(value or ""))
    name = re.sub(r"\s+", " ", name).strip().rstrip(". ")[:80].rstrip(". ")
    if name.upper().split(".")[0] in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}:
        name = "_" + name
    return name


ASPECT_RE = re.compile(r"(?<![\d:])(16:9|9:16|1:1|4:3|3:4)(?![\d:])")


def prompt_aspect(prompt):
    """Tỉ lệ khung hình ghi trong prompt ('16:9', '9:16', '1:1', '4:3', '3:4'); không có thì ''."""
    match = ASPECT_RE.search(str(prompt or ""))
    return match.group(1) if match else ""


def prompt_seconds(prompt, muse_network=False):
    """Số giây ghi trong prompt: 'Aspect ratio 16:9, duration 8 seconds.', 'Generate a 2-second …', '8 seconds',
    '(duration 2.8 seconds)', 'thời lượng 8 giây'. Từ 1 đến 10 giây (Muse thường tối đa 10; Muse Network cho phép thêm 30);
    không có / ngoài khoảng thì 0."""
    text = str(prompt or "")
    match = (re.search(r"\b(?:duration|thời\s+lượng)\s*[:=]?\s*(\d{1,2}(?:[.,]\d+)?)\s*(?:seconds?|secs?|giây|s\b)", text, re.IGNORECASE)
             or re.search(r"(?<![\d.,:])(\d{1,2}(?:[.,]\d+)?)[\s-]*(?:seconds?|secs?|giây)\b", text, re.IGNORECASE))
    if not match:
        return 0
    value = round(float(match.group(1).replace(",", ".")), 1)
    if muse_network and value == 30.0:
        return 30
    if not 1 <= value <= 10:
        return 0
    return int(value) if value.is_integer() else value


def ensure_prompt_video_spec(prompt, aspect="", duration=0, muse_network=False):
    """Đảm bảo prompt có ghi kèm thông số video (tỷ lệ khung hình, thời lượng) ở cuối câu bằng tiếng Anh tự nhiên.
    Chỉ bổ sung thông số còn thiếu, không nhân đôi khi prompt đã có sẵn."""
    from .video_tools import ASPECTS, MUSE_NETWORK_MAX_DURATION, NORMAL_MAX_DURATION
    text = str(prompt or "").strip()
    if not text:
        return text
    clean_aspect = str(aspect or "").strip()
    valid_aspect = clean_aspect if clean_aspect in ASPECTS else ""
    try:
        dur_val = round(float(duration or 0), 1)
    except (TypeError, ValueError):
        dur_val = 0.0
    if muse_network:
        valid_dur = dur_val if (1 <= dur_val <= NORMAL_MAX_DURATION or dur_val == float(MUSE_NETWORK_MAX_DURATION)) else 0.0
    else:
        valid_dur = dur_val if 1 <= dur_val <= NORMAL_MAX_DURATION else 0.0

    need_aspect = bool(valid_aspect and not prompt_aspect(text))
    need_dur = bool(valid_dur and not prompt_seconds(text, muse_network=muse_network))
    if not need_aspect and not need_dur:
        return text

    dur_str = f"{int(valid_dur) if valid_dur.is_integer() else valid_dur:g}"
    if need_aspect and need_dur:
        suffix = f"Aspect ratio {valid_aspect}, duration {dur_str} seconds."
    elif need_aspect:
        suffix = f"Aspect ratio {valid_aspect}."
    else:
        suffix = f"Duration {dur_str} seconds."
    sep = " " if text.endswith((".", "!", "?")) else ". "
    return text + sep + suffix


def video_options(options, muse_network=False):
    """Kiểm tra thiết lập video: tỉ lệ khung, thời lượng (chế độ thường tối đa 10 giây; Muse Network cho phép thêm 30 giây),
    độ phân giải, tự ghép, ảnh nhân vật cố định, nick xử lý. Thiếu trường nào thì để trống (Muse tự quyết)."""
    from .video_tools import ASPECTS, RESOLUTIONS, valid_duration
    options = options if isinstance(options, dict) else {}
    aspect = options.get("aspect") or ""
    duration = options.get("duration") or 0
    resolution = options.get("resolution") or ""
    if aspect and aspect not in ASPECTS:
        raise ValueError("Tỉ lệ khung không hợp lệ.")
    if duration:
        if isinstance(duration, bool) or not isinstance(duration, (int, float)):
            raise ValueError(
                "Thời lượng Muse Network chỉ hỗ trợ 2–10 giây hoặc 30 giây."
                if muse_network else
                "Thời lượng mỗi cảnh phải là 2, 3, 4, 5, 6, 8 hoặc 10 giây (Muse tối đa 10 giây)."
            )
        duration = valid_duration(duration, muse_network=bool(muse_network))
    if resolution and resolution not in RESOLUTIONS:
        raise ValueError("Độ phân giải không hợp lệ.")
    characters = options.get("characters") or []
    if (not isinstance(characters, list) or len(characters) > 10 or
            any(not isinstance(t, str) or not re.fullmatch(r"[a-f0-9]{32}", t) for t in characters)):
        raise ValueError("Ảnh nhân vật cố định không hợp lệ (tối đa 10 ảnh).")
    account = options.get("account_id") or None
    if account is not None and not re.fullmatch(r"[a-f0-9]{32}", str(account)):
        raise ValueError("Nick Muse không hợp lệ.")
    return {"aspect": aspect, "duration": duration, "resolution": resolution, "stitch": bool(options.get("stitch")),
            "characters": list(dict.fromkeys(characters)), "account_id": account, "folder": folder_name(options.get("folder"))}


def number(value, minimum=0):
    value = float(value)
    if not math.isfinite(value) or value < minimum or value > 1_000_000:
        raise ValueError("Số credit không hợp lệ.")
    return value


def mailbox_for(email, value):
    email = email.strip().lower()
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email) or len(email) > 254:
        raise ValueError("Email không hợp lệ.")
    if not value and email.endswith("@tuan89.site"):
        value = "https://tuan89.site/?" + urlencode({"email": email})
    if value:
        url = urlparse(value)
        if (url.scheme != "https" or url.hostname != "tuan89.site" or
                url.username or url.password or url.port or url.path not in ("", "/") or
                parse_qs(url.query).get("email") != [email]):
            raise ValueError("Link hộp thư phải là https://tuan89.site/?email= đúng email này.")
        value = "https://tuan89.site/?" + urlencode({"email": email})
    return email, value


# Trạng thái tài khoản đang giữ Chrome của nó: không cấu hình, xóa, đăng nhập hay kiểm tra chồng lên.
LOCKED_STATES = ("busy", "authenticating", "reviewing", "checking")
ACCOUNT_COLUMNS = {
    "health": "TEXT NOT NULL DEFAULT 'UNKNOWN'",
    "last_checked": "REAL NOT NULL DEFAULT 0",
    "last_error": "TEXT NOT NULL DEFAULT ''",
    "check_failures": "INTEGER NOT NULL DEFAULT 0",
    "next_check": "REAL NOT NULL DEFAULT 0",
    "health_before": "TEXT NOT NULL DEFAULT ''",
    # 1 = Muse báo tài khoản không dùng được tính năng tạo video ở khu vực của nó: không giao prompt nữa (kể cả sau
    # khi đăng nhập lại) cho tới khi người dùng tự bỏ đánh dấu.
    "video_blocked": "INTEGER NOT NULL DEFAULT 0",
    # Số luồng (tab) chạy cùng lúc trên một tài khoản. Mặc định 1: Muse chỉ nhận một yêu cầu mỗi lúc trên một tài khoản
    # (mọi prompt chung một cuộc trò chuyện) — luồng 2 chỉ gửi ngay khi luồng 1 vừa xong.
    "threads": "INTEGER NOT NULL DEFAULT 1",
    # Chạy ở đoạn chat nào của Muse: auto = tab 1 ở Đoạn chat chính, tab 2 trở đi ở Đoạn chat phụ; main = luôn Đoạn chat chính;
    # side = luôn một Đoạn chat phụ mới cho mỗi prompt (để Đoạn chat chính rảnh cho bạn trò chuyện với Muse).
    "chat_mode": "TEXT NOT NULL DEFAULT 'auto'",
    # Hết hạn mức Muse (state 'limited') tới thời điểm này; quá hạn thì tool tự cho tài khoản chạy lại.
    "limited_until": "REAL NOT NULL DEFAULT 0",
    # Proxy riêng cho từng tài khoản Muse: default (dùng proxy chung) | direct (không proxy) |
    # profile (chọn từ Proxy của tôi) | custom (proxy nhập riêng; mật khẩu lưu mã hóa trong KeyVault).
    "proxy_mode": "TEXT NOT NULL DEFAULT 'default'",
    "proxy_profile_id": "TEXT NOT NULL DEFAULT ''",
    "proxy_endpoint": "TEXT NOT NULL DEFAULT ''",
    # Hạn mức do Muse tự báo khi hỏi trong chat (runner/muse_quota.py): JSON đã đọc, câu trả lời gốc, giờ hỏi.
    "quota_info": "TEXT NOT NULL DEFAULT '{}'",
    "quota_reply": "TEXT NOT NULL DEFAULT ''",
    "quota_at": "REAL NOT NULL DEFAULT 0",
}
THREAD_CHOICES = (1, 2, 3, 4, 5)
CHAT_MODES = ("auto", "main", "side")
PROXY_MODES = ("default", "direct", "profile", "custom", "pool", "standby", "briefing")
DEFAULT_BUDGET = 10000  # credit dự kiến mặc định của tài khoản mới


def account_after(db, account_id, wanted, job_id):
    """Trạng thái tài khoản sau khi một tác vụ của nó kết thúc. Còn tab khác của tài khoản đang chạy thì vẫn 'busy';
    nếu tác vụ khác đã đánh dấu tài khoản có vấn đề (cần đăng nhập, hết hạn mức…) thì giữ nguyên dấu đó."""
    others = db.execute("SELECT count(*) FROM jobs WHERE status='running' AND account_id=? AND id!=?",
                        (account_id, job_id)).fetchone()[0]
    current = db.execute("SELECT state FROM accounts WHERE id=?", (account_id,)).fetchone()
    current = current["state"] if current else ""
    if wanted in ("ready", "new"):
        if others:
            return "busy"
        if current not in ("busy", "new", "ready"):
            return current  # tab khác vừa báo lỗi tài khoản: không xóa dấu đó
    return wanted


class Store:
    def __init__(self, path):
        self.path = str(path)
        self.image_dir = Path(self.path).parent / "input-images"
        # Ảnh của Thư viện Video & Ảnh: data/media/<uploaded|generated|imported>/images/<token>.<đuôi>
        self.media_dirs = [Path(self.path).parent / "media" / source / "images" for source in MEDIA_SOURCES]
        if Path(self.path).is_file():
            from .db_schema import check_not_newer
            ro = sqlite3.connect(f"file:{Path(self.path).resolve()}?mode=ro", uri=True, timeout=15)
            try:
                check_not_newer(ro, "studio", 6)
            finally:
                ro.close()
        with self.connect() as db:
            db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS accounts (
                id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, mailbox TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1, budget REAL NOT NULL,
                state TEXT NOT NULL DEFAULT 'new', detail TEXT NOT NULL DEFAULT '',
                last_used REAL NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, prompt TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'waiting',
                phase TEXT NOT NULL DEFAULT 'Đợi tài khoản', account_id TEXT,
                cost REAL NOT NULL, submitted INTEGER NOT NULL DEFAULT 0,
                error TEXT NOT NULL DEFAULT '', output TEXT, created REAL NOT NULL,
                updated REAL NOT NULL, source_url TEXT NOT NULL DEFAULT '',
                batch TEXT NOT NULL, ordinal INTEGER NOT NULL,
                assigned_account_id TEXT,
                UNIQUE(batch, ordinal));
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS image_library (
                token TEXT PRIMARY KEY, name TEXT NOT NULL, created REAL NOT NULL);
            """)
            db.executescript(CHARACTER_SCHEMA)  # dự án, cảnh, nhân vật, ảnh Master, hàng đợi ảnh nhân vật
            migrate_characters(db)
            db.executescript(REFERENCE_SCHEMA)  # ảnh cảnh, tác vụ tạo ảnh tham chiếu, lượt chạy Reference Studio
            migrate_references(db)
            from .muse_training import SCHEMA as TRAINING_SCHEMA
            db.executescript(TRAINING_SCHEMA)  # Huấn luyện Muse: một tin nhắn gửi lần lượt cho từng tài khoản
            columns = {row["name"] for row in db.execute("PRAGMA table_info(jobs)")}
            migrations = {
                "images": "TEXT NOT NULL DEFAULT '[]'",
                "generation_mode": "TEXT NOT NULL DEFAULT 'text'",
                "assigned_account_id": "TEXT",
                "progress": "INTEGER NOT NULL DEFAULT 0",
                # 1 = người dùng tự chọn tài khoản trong Prompt Studio: không chuyển sang tài khoản khác.
                "assigned_manual": "INTEGER NOT NULL DEFAULT 0",
                # Ảnh nhân vật cố định (khung bên phải) đã gắn vào prompt: đổi khung thì thay đúng các ảnh này.
                "fixed_images": "TEXT NOT NULL DEFAULT '[]'",
                # Ghi chú cảnh cho Prompt Studio: bối cảnh, góc quay, hành vi nhân vật, nội dung hành động (JSON).
                "details": "TEXT NOT NULL DEFAULT '{}'",
                # Thiết lập video của từng prompt (gửi kèm yêu cầu cho Muse) và hậu kỳ trên máy (nâng độ phân giải).
                "aspect": "TEXT NOT NULL DEFAULT ''",
                "duration": "INTEGER NOT NULL DEFAULT 0",
                "resolution": "TEXT NOT NULL DEFAULT ''",
                "post_status": "TEXT NOT NULL DEFAULT ''",
                "upscaled_output": "TEXT",
                # Số lần bộ chạy tự đưa lại hàng đợi vì lỗi Chrome TRƯỚC khi gửi (prompt chưa tới Muse).
                "auto_retries": "INTEGER NOT NULL DEFAULT 0",
                # Thư mục dự án (tên người dùng đặt) bên trong thư mục lưu; trống = lưu thẳng vào thư mục lưu.
                "folder": "TEXT NOT NULL DEFAULT ''",
                # Danh sách account_id đã thử tạo video cho prompt này nhưng thất bại (tránh chuyển vòng lại đúng nick lỗi).
                "failed_accounts": "TEXT NOT NULL DEFAULT '[]'",
                # Chế độ Muse Network (gửi hàng loạt đa tác tử qua mạng): trạng thái gửi, tải về và ghi chú kiểm tra.
                "network_mode": "INTEGER NOT NULL DEFAULT 0",
                "network_worker": "TEXT NOT NULL DEFAULT ''",
                "send_state": "TEXT NOT NULL DEFAULT 'unsent'",
                "download_url": "TEXT NOT NULL DEFAULT ''",
                "download_attempts": "INTEGER NOT NULL DEFAULT 0",
                "download_error": "TEXT NOT NULL DEFAULT ''",
                "review_note": "TEXT NOT NULL DEFAULT ''",
                "api_source": "TEXT NOT NULL DEFAULT ''",  # nguồn API đã nhận việc này (muse_api.CHOICES)
                **JOB_COLUMNS,  # scene_id, images_origin (Character Master)
                **JOB_REF_COLUMNS,  # ref_images, ref_state, ref_note (Reference Studio)
            }
            for name, declaration in migrations.items():
                if name not in columns:
                    db.execute(f"ALTER TABLE jobs ADD COLUMN {name} {declaration}")
            # Account Health Monitor: tình trạng phiên Muse đo được, tách khỏi state (state vẫn điều phối tác vụ).
            account_columns = {row["name"] for row in db.execute("PRAGMA table_info(accounts)")}
            for name, declaration in ACCOUNT_COLUMNS.items():
                if name not in account_columns:
                    db.execute(f"ALTER TABLE accounts ADD COLUMN {name} {declaration}")
            db.execute("UPDATE accounts SET health='LIVE' WHERE health='READY'")  # tên cũ của bản thử đầu
            # Bản 1.1.89 đặt mặc định 2 luồng: Muse không nhận prompt thứ hai khi đang tạo video → đưa về 1 (một lần).
            if not db.execute("SELECT 1 FROM settings WHERE key='threads_reset_v1'").fetchone():
                db.execute("UPDATE accounts SET threads=1")
                # Prompt bị báo lỗi vì lý do đó (CHƯA gửi lên Muse): đưa lại hàng đợi để chạy tiếp, không cần bấm Chạy lại.
                db.execute("""UPDATE jobs SET status='waiting',phase='Đợi tài khoản',progress=0,error='',account_id=NULL,
                              updated=? WHERE status='error' AND submitted=0
                              AND error LIKE 'Muse đang xử lý yêu cầu trước đó%'""", (time.time(),))
                db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('threads_reset_v1','true')")
            # Bản 1.1.485–1.1.489 tự ghi đè threads=3 khi bấm Chạy: đưa về 1 tab mặc định (một lần; khách vẫn chỉnh riêng ở trang Tài khoản).
            if not db.execute("SELECT 1 FROM settings WHERE key='repair_forced_tabs_v1'").fetchone():
                db.execute("UPDATE accounts SET threads=1 WHERE threads=3")
                db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('repair_forced_tabs_v1','true')")
        with self.connect() as db:
            # Tùy chọn của mỗi lượt thêm prompt: ghép tất cả cảnh thành một video khi xong.
            db.execute("""CREATE TABLE IF NOT EXISTS batch_options (
                batch TEXT PRIMARY KEY, stitch INTEGER NOT NULL DEFAULT 0, stitch_status TEXT NOT NULL DEFAULT '',
                stitch_output TEXT, stitch_error TEXT NOT NULL DEFAULT '', created REAL NOT NULL)""")
        self.characters = CharacterRegistry(self)
        self.references = ReferenceStudio(self)
        from .video_review import VideoReview
        self.video_review = VideoReview(self)  # Agent kiểm duyệt video Muse vừa tải về
        with self.connect() as db:
            self.video_review.migrate(db)
        from .muse_training import MuseTraining
        self.training = MuseTraining(self)
        self.media = MediaLibrary(self)
        with self.connect() as db:
            from .automation.schema import ensure_automation_v2_tables
            from .db_schema import ensure_version
            ensure_automation_v2_tables(db)
            ensure_version(db, "studio", 6, "HanaMedia Hybrid Automation Engine V2.0 schema")
        self.cleanup_images()
        self.media.purge_hidden()

    def integrity(self, full=False):
        from .db_schema import integrity_check
        with self.connect() as db:
            return integrity_check(db, full=full)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def recover(self):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            # Đóng app giữa lúc Muse Network giữ chỗ: trả cảnh chưa gửi về hàng đợi thường.
            db.execute("UPDATE jobs SET network_mode=0 WHERE status='waiting' AND network_mode=1")
            for job in db.execute("SELECT * FROM jobs WHERE status='running'").fetchall():
                if job["network_mode"]:
                    send_state = str(job["send_state"] or "unsent")
                    if send_state == "uncertain":
                        db.execute(
                            """UPDATE jobs SET status='needs_review',phase='Cần kiểm tra (chưa rõ đã gửi)',
                               error='Ứng dụng bị đóng khi chưa rõ tin đã gửi — không tự gửi lại.',updated=? WHERE id=?""",
                            (time.time(), job["id"]),
                        )
                        continue
                    if send_state == "sent":
                        db.execute(
                            """UPDATE jobs SET status='needs_review',phase='Cần kiểm tra (gián đoạn khi đang tạo)',
                               updated=? WHERE id=?""",
                            (time.time(), job["id"]),
                        )
                        continue
                url = str(job["source_url"] or "")
                if job["submitted"] and url.startswith(self.API_SOURCE) and len(url) > len(self.API_SOURCE):
                    db.execute("UPDATE jobs SET phase='Muse API: mở lại app, tiếp tục chờ video (không gửi lại)' WHERE id=?",
                               (job["id"],))
                    continue  # việc đã nằm bên Meta: engine hỏi tiếp và tải video (api_resumable)
                if not job["submitted"]:
                    db.execute("UPDATE accounts SET budget=budget+? WHERE id=?", (job["cost"], job["account_id"]))
                detail = ("Bộ chạy bị tắt sau khi bắt đầu gửi. Kiểm tra Muse; không tự gửi lại."
                          if job["submitted"] else "Bộ chạy bị tắt trước khi gửi. Có thể thử lại.")
                db.execute("UPDATE jobs SET status='error',phase='Bị gián đoạn',error=?,updated=? WHERE id=?",
                           (detail, time.time(), job["id"]))
            db.execute("UPDATE accounts SET state='new',detail='Cần kiểm tra lại phiên' WHERE state IN ('busy','authenticating','reviewing','checking')")
            db.execute("UPDATE accounts SET health=CASE WHEN health_before!='' THEN health_before ELSE 'UNKNOWN' END,"
                       "health_before='' WHERE health='CHECKING'")
        self.repair_unsent_marker()
        self.characters.recover_image_tasks()
        self.references.recover()
        self.training.recover()
        self.recover_lost_videos()
        self.release_limits()

    def recover_lost_videos(self):
        """Bản 1.1.84–1.1.89: thư mục lưu ở ổ khác (D:) thì video không chuyển được và bị xóa cùng thư mục tạm. Tác vụ
        'Xong' mà video (nằm trong thư mục tạm của app) không còn: chuyển sang lỗi để bấm ⇩ Lấy video tải lại từ Muse
        (không gửi lại prompt)."""
        temp = str((Path(self.path).parent / "downloads").resolve())
        with self.connect() as db:
            for job in db.execute("SELECT id,output,source_url FROM jobs WHERE status='done' AND output IS NOT NULL").fetchall():
                output = str(job["output"] or "")
                try:
                    inside = str(Path(output).resolve()).startswith(temp)
                except (OSError, ValueError):
                    continue
                if inside and not Path(output).is_file():
                    lost = str(job["source_url"] or "").startswith("https://")
                    db.execute("""UPDATE jobs SET status='error',phase='Video bị mất khi chuyển sang thư mục lưu',output=NULL,
                                  error=?,updated=? WHERE id=?""",
                               ("Video đã tạo nhưng bị mất khi chuyển sang thư mục lưu ở ổ đĩa khác (lỗi bản cũ). "
                                + ("Bấm ⇩ Lấy video để tải lại từ Muse (không gửi lại prompt)." if lost
                                   else "Không còn liên kết cuộc trò chuyện Muse để tải lại."), time.time(), job["id"]))

    def add_account(self, email, mailbox, budget):
        email, mailbox = mailbox_for(email, mailbox)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            account_id = uuid.uuid4().hex
            try:
                db.execute("INSERT INTO accounts(id,email,mailbox,budget) VALUES(?,?,?,?)",
                           (account_id, email, mailbox, number(budget)))
            except sqlite3.IntegrityError:
                raise ValueError("Email này đã có trong danh sách.") from None
        self.plan_waiting([account_id])  # thêm tài khoản khi đang chạy: nhận ngay phần prompt đang chờ

    def add_accounts(self, text, budget):
        """Thêm hàng loạt: mỗi dòng (hoặc cách nhau bởi dấu phẩy/khoảng trắng) một email. Email @tuan89.site tự có link
        hộp thư OTP. Bỏ qua email trùng; báo email sai định dạng."""
        emails = [e for e in re.split(r"[\s,;]+", str(text or "")) if e]
        if not emails:
            raise ValueError("Nhập ít nhất một email.")
        if len(emails) > 2000:
            raise ValueError("Mỗi lần thêm tối đa 2.000 email.")
        number(budget)
        added, duplicate, invalid, seen, fresh = 0, 0, [], set(), []
        for raw in emails:
            try:
                email, mailbox = mailbox_for(raw, "")
            except ValueError:
                invalid.append(raw[:80])
                continue
            if email in seen:
                duplicate += 1
                continue
            seen.add(email)
            with self.connect() as db:
                try:
                    account_id = uuid.uuid4().hex
                    db.execute("INSERT INTO accounts(id,email,mailbox,budget) VALUES(?,?,?,?)",
                               (account_id, email, mailbox, number(budget)))
                    added += 1
                    fresh.append(account_id)
                except sqlite3.IntegrityError:
                    duplicate += 1
        self.plan_waiting(fresh)
        return {"added": added, "duplicate": duplicate, "invalid": invalid[:20], "invalid_count": len(invalid)}

    def account(self, account_id):
        with self.connect() as db:
            row = db.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
            if not row:
                raise ValueError("Không tìm thấy tài khoản.")
            return dict(row)

    def set_account(self, account_id, state, detail=""):
        with self.connect() as db:
            before = db.execute("SELECT state FROM accounts WHERE id=?", (account_id,)).fetchone()
            db.execute("UPDATE accounts SET state=?,detail=? WHERE id=?", (state, detail, account_id))
            if state == "ready":  # chỉ gọi 'ready' sau khi đã thấy ô soạn tin Muse: đó là bằng chứng phiên còn sống
                db.execute("UPDATE accounts SET health='LIVE',last_checked=?,last_error='',check_failures=0 WHERE id=?",
                           (time.time(), account_id))
        if state == "ready" and before and before["state"] not in ("ready", "busy"):
            self.replan([account_id])  # vừa đăng nhập / đóng phiên kiểm tra: nhận phần prompt ngay

    def begin_check(self, account_id):
        """Giữ chỗ tài khoản để kiểm tra phiên. Trả về {state, health} trước đó, hoặc None nếu tài khoản đang chạy/đăng nhập/
        đang mở phiên/đang được kiểm tra (không bao giờ chen vào tác vụ đang chạy)."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT state,health FROM accounts WHERE id=?", (account_id,)).fetchone()
            if not row or row["state"] in LOCKED_STATES:
                return None
            db.execute("UPDATE accounts SET state='checking',health_before=health,health='CHECKING' WHERE id=?", (account_id,))
            return dict(row)

    def end_check(self, account_id, previous, health, error="", limited_until=0.0):
        """Ghi kết quả kiểm tra. Chỉ LIVE / QUOTA_LIMITED / LOGIN_REQUIRED / EXPIRED đổi state điều phối; lỗi mạng, 429
        và lỗi chưa rõ giữ nguyên state cũ (không đánh dấu tài khoản hỏng) và tăng bộ đếm lỗi để lịch kiểm tra giãn ra."""
        now = time.time()
        replan_ids = None
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM accounts WHERE id=? AND state='checking'", (account_id,)).fetchone()
            if not row:
                return
            existing_until = float(row["limited_until"] or 0.0)
            next_until = existing_until
            if health == "QUOTA_LIMITED":
                next_until = float(limited_until) if limited_until and float(limited_until) > now else now + 24 * 3600
                state = "limited"
                detail = (error or "Tài khoản Muse hết hạn mức tạo video hôm nay.")[:300]
                failures = 0
                db.execute("UPDATE jobs SET assigned_account_id=NULL,assigned_manual=0 WHERE status='waiting' AND assigned_account_id=?",
                           (account_id,))
                replan_ids = []
            elif health == "LIVE":
                if previous == "limited" and existing_until > now:
                    state, detail, failures = "limited", row["detail"], 0
                else:
                    state, detail, failures, next_until = "ready", "Đã kiểm tra: phiên Muse còn đăng nhập", 0, 0.0
                    if previous not in ("ready", "busy"):
                        replan_ids = [account_id]
            elif health in ("LOGIN_REQUIRED", "EXPIRED"):
                state, detail, failures = "attention", error, 0
            else:
                state, detail, failures = previous, row["detail"], row["check_failures"] + 1
            db.execute("""UPDATE accounts SET state=?,detail=?,health=?,last_checked=?,last_error=?,check_failures=?,
                          limited_until=?,health_before='' WHERE id=?""",
                       (state, detail, health, now, "" if health == "LIVE" else error, failures, next_until, account_id))
        if replan_ids is not None:
            self.replan(replan_ids)

    def replan(self, fresh):
        """Chia lại prompt đang chờ khi có tài khoản vừa sẵn sàng (CSDL bận thì lần nhận việc sau sẽ chia)."""
        try:
            self.plan_waiting(fresh)
        except sqlite3.OperationalError:
            pass

    def accounts_using_proxy_profile(self, profile_id):
        """Danh sách email tài khoản Muse đang gắn một proxy profile cụ thể."""
        pid = str(profile_id or "").strip()
        if not pid:
            return []
        with self.connect() as db:
            rows = db.execute("SELECT email FROM accounts WHERE proxy_mode IN ('profile','briefing') AND proxy_profile_id=? ORDER BY email",
                              (pid,)).fetchall()
            return [r["email"] for r in rows]

    def configure_account(self, account_id, enabled, budget, threads=None, chat_mode=None,
                          proxy_mode=None, proxy_profile_id=None, proxy_endpoint=None):
        if threads is not None and threads not in THREAD_CHOICES:
            raise ValueError("Số tab mỗi tài khoản từ 1 đến 5.")
        if chat_mode is not None and chat_mode not in CHAT_MODES:
            raise ValueError("Chọn Đoạn chat chính, Đoạn chat phụ hoặc Tự động.")
        if proxy_mode is not None and proxy_mode not in PROXY_MODES:
            raise ValueError("Chế độ proxy của tài khoản không hợp lệ.")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
            if not row or row["state"] in LOCKED_STATES:
                raise ValueError("Tài khoản đang bận hoặc không tồn tại.")
            next_mode = row["proxy_mode"] if proxy_mode is None else proxy_mode
            next_pid = row["proxy_profile_id"] if proxy_profile_id is None else str(proxy_profile_id or "")
            next_ep = row["proxy_endpoint"] if proxy_endpoint is None else str(proxy_endpoint or "")
            proxy_changed = (next_mode != row["proxy_mode"] or next_pid != row["proxy_profile_id"]
                             or next_ep != row["proxy_endpoint"])
            db.execute("""UPDATE accounts SET enabled=?,budget=?,threads=?,chat_mode=?,
                          proxy_mode=?,proxy_profile_id=?,proxy_endpoint=? WHERE id=?""",
                       (int(bool(enabled)), number(budget), row["threads"] if threads is None else threads,
                        row["chat_mode"] if chat_mode is None else chat_mode,
                        next_mode, next_pid, next_ep, account_id))
        self.plan_waiting()
        return proxy_changed

    def assign_proxies_bulk(self, mode, profile_ids=(), account_ids=None, only_default=False):
        """Gán proxy hàng loạt cho các tài khoản Muse đang rảnh:
        - mode='profile': chia đều 1-1 (round-robin) danh sách `profile_ids` cho các tài khoản.
        - mode='pool': chuyển các tài khoản sang chế độ Tự xoay Pool.
        - mode='default' | 'direct': gỡ proxy riêng, chuyển về Mặc định hoặc Trực tiếp.
        Trả về {"updated_ids": [...], "updated": N, "skipped_busy": [...], "skipped_existing": M}."""
        if mode not in ("profile", "pool", "default", "direct"):
            raise ValueError("Chế độ gán proxy hàng loạt không hợp lệ.")
        pids = [str(p).strip() for p in (profile_ids or ()) if str(p).strip()]
        if mode == "profile" and not pids:
            raise ValueError("Chưa có proxy hợp lệ nào trong danh sách để chia cho tài khoản.")
        filter_ids = {str(a).strip() for a in account_ids if str(a).strip()} if account_ids else None
        updated_ids = []
        skipped_busy = []
        skipped_existing = 0
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("SELECT id,email,state,proxy_mode,proxy_profile_id,proxy_endpoint FROM accounts ORDER BY rowid").fetchall()
            idx = 0
            for row in rows:
                if filter_ids is not None and row["id"] not in filter_ids:
                    continue
                if row["state"] in LOCKED_STATES:
                    skipped_busy.append(row["email"])
                    continue
                if only_default and (row["proxy_mode"] or "default") != "default":
                    skipped_existing += 1
                    continue
                if mode == "profile":
                    pid = pids[idx % len(pids)]
                    idx += 1
                    db.execute("UPDATE accounts SET proxy_mode='profile',proxy_profile_id=?,proxy_endpoint='' WHERE id=?",
                               (pid, row["id"]))
                else:
                    db.execute("UPDATE accounts SET proxy_mode=?,proxy_profile_id='',proxy_endpoint='' WHERE id=?",
                               (mode, row["id"]))
                updated_ids.append(row["id"])
        return {
            "updated_ids": updated_ids,
            "updated": len(updated_ids),
            "skipped_busy": skipped_busy,
            "skipped_existing": skipped_existing,
        }

    def set_all_account_threads(self, threads):
        """Đặt đồng bộ số tab song song (1..5) cho các tài khoản Muse đang bật (áp dụng ngay từ khung Tạo video)."""
        if type(threads) is not int or threads not in THREAD_CHOICES:
            raise ValueError("Số tab mỗi tài khoản từ 1 đến 5.")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            cur = db.execute("UPDATE accounts SET threads=? WHERE enabled=1", (threads,))
            return cur.rowcount

    def delete_account(self, account_id):
        """Xóa tài khoản khỏi danh sách. Prompt đang chờ được chia lại cho tài khoản khác; video đã tải giữ nguyên."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
            if not row:
                raise ValueError("Không tìm thấy tài khoản.")
            if row["state"] in LOCKED_STATES or db.execute(
                    "SELECT 1 FROM jobs WHERE status='running' AND account_id=?", (account_id,)).fetchone():
                raise ValueError("Tài khoản đang chạy, đăng nhập hoặc đang mở phiên. Đợi xong hoặc đóng phiên rồi xóa.")
            db.execute("UPDATE jobs SET assigned_account_id=NULL WHERE status='waiting' AND assigned_account_id=?",
                       (account_id,))
            db.execute("DELETE FROM accounts WHERE id=?", (account_id,))
            email = row["email"]
        self.plan_waiting()
        return email

    def reserve_login(self, account_id, state="authenticating", detail="Mở Chrome"):
        """Giữ chỗ tài khoản cho đăng nhập/mở phiên. Từ chối nếu tài khoản đang chạy tác vụ hoặc đang đăng nhập."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            cursor = db.execute("UPDATE accounts SET state=?,detail=? WHERE id=? AND state NOT IN ('busy','authenticating','reviewing','checking')",
                                (state, detail, account_id))
            if cursor.rowcount != 1:
                raise ValueError("Tài khoản đang bận hoặc không tồn tại.")

    def scene_details(self, source):
        """Tách "Bối cảnh N: ..., góc quay: ..., hành vi nhân vật: ..., Nội dung hành động nhân vật: ...;" thành các trường."""
        source = re.sub(r"\s+", " ", str(source or "")).strip()[:5000]
        if not source:
            return {}
        match = self.SCENE_PROMPT.match(source)
        if match:
            return {field: match.group(field).strip() for field in self.CORE_FIELDS}
        return {"setting": source}

    def prompt_details(self, prompt):
        """Trường lấy thẳng từ prompt: khung chuẩn tiếng Anh (Setting/Camera/Character behavior/Action) hoặc
        dạng "Bối cảnh N: ..., góc quay: ..., ..." tiếng Việt. {} nếu prompt không có trường nào."""
        fields = parse_structured(prompt)
        if sum(bool(fields.get(field)) for field in self.DETAIL_FIELDS) >= 2:
            return {field: fields.get(field, "") for field in self.DETAIL_FIELDS}
        match = self.SCENE_PROMPT.match(str(prompt or ""))
        if match:
            return {field: match.group(field).strip() for field in self.CORE_FIELDS}
        return {}

    def enqueue(self, prompts, cost, batch, images=None, mode="text", sources=None, scene_ids=None, options=None,
                append=None, more=False, network=False):
        """network: giữ chỗ cho Muse Network ngay khi thêm, bộ chạy thường không nhận các prompt này.
        sources: (không bắt buộc) dòng cảnh tiếng Việt gốc của từng prompt, để Prompt Studio hiện đủ các trường.
        scene_ids: (không bắt buộc) Scene ID của từng prompt (cảnh trong dự án Content Studio).
        append: số thứ tự (ordinal) của prompt đầu tiên khi đưa tiếp từng nhóm vào CÙNG một lượt (viết prompt xong nhóm
        nào đưa vào Studio nhóm đó). Gửi lại đúng nhóm đã có thì bỏ qua. more=True: còn nhóm sau, chưa tự ghép video."""
        if not isinstance(prompts, list) or not 1 <= len(prompts) <= 200:
            raise ValueError("Mỗi lần thêm từ 1 đến 200 prompt.")
        if not isinstance(batch, str) or not re.fullmatch(r"[a-zA-Z0-9-]{16,80}", batch):
            raise ValueError("Mã yêu cầu không hợp lệ.")
        if any(not isinstance(p, str) or not p.strip() or len(p) > 20000 for p in prompts):
            raise ValueError("Prompt trống hoặc dài quá 20.000 ký tự.")
        if mode not in ("text", "image"):
            raise ValueError("Chế độ tạo video không hợp lệ.")
        from .simple_prompt import clean
        prompts = [clean(p) or p for p in prompts]  # không nhận trường có nhãn (ENVIRONMENT / CAMERA / RENDERING RULES…)
        if images is None:
            images = [[] for _ in prompts]
        if (not isinstance(images, list) or len(images) != len(prompts) or
                any(not isinstance(group, list) or len(group) > 10 for group in images)):
            raise ValueError("Danh sách ảnh không khớp prompt hoặc vượt quá 10 ảnh mỗi prompt.")
        for group in images:
            if any(not isinstance(token, str) or not re.fullmatch(r"[a-f0-9]{32}", token)
                   or not self.image_file(token) for token in group):
                raise ValueError("Ảnh đầu vào không còn tồn tại hoặc không hợp lệ.")
        options = video_options(options)
        for token in options["characters"]:
            if not self.image_file(token):
                raise ValueError("Ảnh nhân vật cố định không còn trong thư viện.")
        if mode == "image" and not options["characters"] and any(not group for group in images):
            raise ValueError("Chế độ ảnh → video yêu cầu ít nhất một ảnh cho mỗi prompt.")
        sources = sources if isinstance(sources, list) else []
        if len(sources) > len(prompts) or any(not isinstance(item, (str, type(None))) for item in sources):
            raise ValueError("Danh sách cảnh gốc không khớp prompt.")
        scene_ids = scene_ids if isinstance(scene_ids, list) else []
        if len(scene_ids) > len(prompts) or any(
                item is not None and (not isinstance(item, str) or not re.fullmatch(r"[a-f0-9]{32}", item)) for item in scene_ids):
            raise ValueError("Danh sách cảnh không khớp prompt.")
        scene_ids = scene_ids + [None] * (len(prompts) - len(scene_ids))
        cost = number(cost, 0.01)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            wanted = list({item for item in scene_ids if item})
            existing = {row["id"] for row in db.execute(
                f"SELECT id FROM scenes WHERE id IN ({','.join('?' * len(wanted))})", wanted)} if wanted else set()
            scene_ids = [item if item in existing else None for item in scene_ids]  # cảnh đã xóa: bỏ liên kết, vẫn thêm prompt
            # Ảnh nhân vật cố định: gắn trước ảnh riêng của từng prompt, không lặp ảnh. Ảnh Master của một nhân vật chỉ vào
            # prompt có nhân vật đó (theo liên kết nhân vật–cảnh). Lưu riêng phần ảnh cố định đã thêm để đổi / bỏ về sau.
            targets = self.fixed_targets(db, options["characters"], [(n, scene_ids[n], "[]") for n in range(len(prompts))])
            added = [[t for t in targets[n] if t not in images[n]] for n in range(len(prompts))]
            images = [list(dict.fromkeys(targets[n] + images[n])) for n in range(len(prompts))]
            over = [n + 1 for n, group in enumerate(images) if len(group) > MAX_IMAGES]
            if over:
                raise ValueError(f"Prompt {', '.join(map(str, over[:20]))}{'…' if len(over) > 20 else ''}: ảnh nhân vật cố định "
                                 f"cộng ảnh riêng vượt quá {MAX_IMAGES} ảnh. Bỏ bớt ảnh riêng của các prompt này hoặc bớt ảnh cố định.")
            modes = ["image" if group else mode for group in images]
            if any(m == "image" and not group for m, group in zip(modes, images)):
                raise ValueError("Chế độ ảnh → video yêu cầu ít nhất một ảnh cho mỗi prompt.")
            account = options["account_id"]
            if account and not db.execute("SELECT 1 FROM accounts WHERE id=?", (account,)).fetchone():
                raise ValueError("Nick Muse đã chọn không còn trong danh sách.")
            start = 0
            if append is not None:
                if not isinstance(append, int) or isinstance(append, bool) or not 0 <= append <= 10000:
                    raise ValueError("Vị trí nhóm prompt không hợp lệ.")
                start = append
                previous = db.execute("SELECT prompt,cost,images,generation_mode,ref_images FROM jobs WHERE batch=? AND ordinal>=? "
                                      "AND ordinal<? ORDER BY ordinal", (batch, start, start + len(prompts))).fetchall()
                if previous and len(previous) != len(prompts):
                    raise ValueError("Nhóm prompt này đã được đưa vào một phần.")
            else:
                previous = db.execute("SELECT prompt,cost,images,generation_mode,ref_images FROM jobs WHERE batch=? ORDER BY ordinal",
                                      (batch,)).fetchall()
            if previous:
                if len(previous) != len(prompts):
                    raise ValueError("Mã yêu cầu đã được dùng cho nội dung khác.")
                # Ảnh Auto Mapper (Reference Studio) gắn sau khi nhập không làm lệch so sánh khi gửi lại cùng nhóm.
                mapped = [set(json.loads(row["ref_images"] or "[]")) for row in previous]
                previous_images = [
                    [self._image_digest(token) for token in json.loads(row["images"] or "[]") if token not in mapped[n]]
                    for n, row in enumerate(previous)
                ]
                current_images = [[self._image_digest(token) for token in group if token not in mapped[n]]
                                  for n, group in enumerate(images)]
                if ([(r["prompt"], r["cost"], "image" if mapped[n] else r["generation_mode"]) for n, r in enumerate(previous)] !=
                        [(p.strip(), cost, "image" if mapped[n] else modes[n]) for n, p in enumerate(prompts)]
                        or previous_images != current_images):
                    raise ValueError("Mã yêu cầu đã được dùng cho nội dung khác.")
                if append is not None:  # gửi lại nhóm đã có (vd nhóm cuối không còn prompt mới): chỉ cập nhật cờ ghép
                    db.execute("UPDATE batch_options SET stitch_status=? WHERE batch=? AND stitch_status IN ('','hold')",
                               ("hold" if more else "", batch))
                return 0
            # Thư mục dự án: video lưu thành <thư mục lưu>/<Tên dự án>/Cảnh 01.mp4. Nhóm sau của CÙNG lượt dùng lại tên đã
            # đặt; không nhập tên thì tự đặt theo ngày giờ để các lượt không trộn vào nhau.
            if not options["folder"]:
                row = db.execute("SELECT folder FROM jobs WHERE batch=? AND folder!='' LIMIT 1", (batch,)).fetchone()
                options["folder"] = row["folder"] if row else folder_name(time.strftime("Dự án %Y-%m-%d %Hh%M"))
            if db.execute("SELECT count(*) FROM jobs").fetchone()[0] + len(prompts) > 10000:
                raise ValueError("Đã đạt giới hạn 10.000 tác vụ trong dữ liệu này.")
            now = time.time()
            # Thời lượng chung để trống: lấy số giây ghi trong chính prompt ("Generate a 2-second …") nếu Muse hỗ trợ,
            # để mỗi cảnh theo góc quay giữ đúng số giây và Studio hiện đúng thời lượng.
            # Prompt ghi số giây ("Generate a 3-second…", "(duration 2.8 seconds)") thì lấy đúng số đó (kể cả khi dán thẳng
            # vào Studio); prompt không ghi thì dùng thời lượng chọn ở Studio.
            aspects = [prompt_aspect(p) or options["aspect"] for p in prompts]
            durations = [prompt_seconds(p) or options["duration"] for p in prompts]
            # Ưu tiên trường có sẵn trong chính prompt (khung chuẩn); không có thì lấy từ dòng cảnh gốc.
            details = [self.prompt_details(p) or self.scene_details(sources[n] if n < len(sources) else "")
                       for n, p in enumerate(prompts)]
            db.executemany("""INSERT INTO jobs(id,prompt,cost,created,updated,batch,ordinal,images,generation_mode,details,
                              scene_id,aspect,duration,resolution,assigned_account_id,assigned_manual,folder,fixed_images,
                              network_mode) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                           [(uuid.uuid4().hex, p.strip(), cost, now, now, batch, start + n, json.dumps(images[n]), modes[n],
                             json.dumps(details[n], ensure_ascii=False), scene_ids[n], aspects[n],
                             durations[n], options["resolution"], account, int(bool(account)), options["folder"],
                             json.dumps(added[n]), int(bool(network)))
                            for n, p in enumerate(prompts)])
            mapped = any(scene_ids) and db.execute(
                f"""SELECT 1 FROM scenes s JOIN projects p ON p.id=s.project_id WHERE p.refs_enabled=1
                    AND s.id IN ({','.join('?' * len(set(filter(None, scene_ids))))})""", list(set(filter(None, scene_ids)))).fetchone()
            db.execute("INSERT OR IGNORE INTO batch_options(batch,stitch,created) VALUES(?,?,?)",
                       (batch, int(options["stitch"]), now))
            if append is not None:  # còn nhóm sau: giữ, chưa tự ghép; nhóm cuối: cho ghép như thường
                db.execute("UPDATE batch_options SET stitch_status=? WHERE batch=? AND stitch_status IN ('','hold')",
                           ("hold" if more else "", batch))
        if mapped:  # prompt thuộc dự án bật Reference Studio: gắn ngay ảnh cảnh + Master đã duyệt
            self.references.map_apply()
        self.plan_waiting()
        return len(prompts)

    def reprompt(self, batch, ordinal, prompt):
        """Kiểm duyệt sửa lại prompt sau khi đã đưa vào Studio: thay chữ của prompt còn Chờ (giữ ảnh, tài khoản, cài đặt).
        Trả về True nếu đã thay; prompt đã chạy/xong thì để nguyên."""
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 20000:
            raise ValueError("Prompt trống hoặc dài quá 20.000 ký tự.")
        if not isinstance(batch, str) or not re.fullmatch(r"[a-zA-Z0-9-]{16,80}", batch):
            raise ValueError("Mã yêu cầu không hợp lệ.")
        if not isinstance(ordinal, int) or isinstance(ordinal, bool) or not 0 <= ordinal <= 10000:
            raise ValueError("Vị trí prompt không hợp lệ.")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT id,details FROM jobs WHERE batch=? AND ordinal=? AND status='waiting'",
                             (batch, ordinal)).fetchone()
            if not row:
                return False
            details = self.prompt_details(prompt) or json.loads(row["details"] or "{}")
            db.execute("UPDATE jobs SET prompt=?,details=?,updated=? WHERE id=?",
                       (prompt.strip(), json.dumps(details, ensure_ascii=False), time.time(), row["id"]))
        return True

    @staticmethod
    def image_type(data):
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            return ".png", "image/png"
        if data.startswith(b"\xff\xd8\xff"):
            return ".jpg", "image/jpeg"
        if data.startswith((b"GIF87a", b"GIF89a")):
            return ".gif", "image/gif"
        if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            return ".webp", "image/webp"
        return None, None

    def add_image(self, data):
        if not isinstance(data, bytes) or not data or len(data) > 10_000_000:
            raise ValueError("Ảnh phải có dung lượng tối đa 10 MB.")
        extension, content_type = self.image_type(data)
        if not extension:
            raise ValueError("Chỉ nhận ảnh PNG, JPG, GIF hoặc WebP hợp lệ.")
        self.image_dir.mkdir(parents=True, exist_ok=True)
        token = uuid.uuid4().hex
        (self.image_dir / (token + extension)).write_bytes(data)
        return {"token": token, "type": content_type}

    def add_library_image(self, token, name):
        """Giữ cho mã cũ: đưa một ảnh đã có (token) vào Thư viện Video & Ảnh."""
        image = self.image_file(token)
        if not image:
            raise ValueError("Ảnh không còn tồn tại hoặc không hợp lệ.")
        name = Path(str(name)).name.strip()[:160] or "Ảnh tham chiếu"
        with self.connect() as db:
            db.execute("INSERT OR IGNORE INTO image_library(token,name,created) VALUES(?,?,?)",
                       (token, name, time.time()))
            self.media.insert_existing(db, token, image[0], "uploaded", name)
        return token

    def library_images(self):
        """Ảnh trong Thư viện Video & Ảnh theo dạng cũ {token, name, created, type} (hộp chọn ảnh cho prompt)."""
        return [{"token": item["id"], "name": item["display_name"], "created": item["created_at"], "type": item["mime_type"]}
                for item in self.media.list("image")["items"] if item["available"]]

    def delete_library_images(self, tokens):
        """Xóa khỏi thư viện; ảnh còn được prompt/nhân vật dùng chỉ bị ẩn và giữ file."""
        if (not isinstance(tokens, list) or not 1 <= len(tokens) <= 200 or
                any(not isinstance(token, str) or not re.fullmatch(r"[a-f0-9]{32}", token)
                    for token in tokens)):
            raise ValueError("Chọn từ 1 đến 200 ảnh hợp lệ để xóa.")
        tokens = list(dict.fromkeys(tokens))
        with self.connect() as db:
            present = [row[0] for row in db.execute(
                f"SELECT media_id FROM media WHERE hidden=0 AND media_id IN ({','.join('?' * len(tokens))})", tokens)]
        if not present:
            return 0
        result = self.media.delete(present, confirmed=True)
        return result["deleted"] + result["hidden"]

    def import_flow_downloads(self, folder):
        """Nhập ảnh Flow đã tải vào thư viện (nguồn: generated). Trùng nội dung (SHA-256) thì bỏ qua."""
        folder = Path(folder)
        if not folder.is_dir():
            return 0
        imported = 0
        for path in sorted(folder.iterdir(), key=lambda item: item.stat().st_mtime):
            if not path.is_file() or path.suffix.lower() not in (".png", ".jpg", ".jpeg", ".gif", ".webp"):
                continue
            try:
                _, duplicate = self.media.add_image(path.read_bytes(), path.name, source="generated", strict=False)
            except (ValueError, OSError):
                continue
            imported += not duplicate
        return imported

    def image_file(self, token):
        if not isinstance(token, str) or not re.fullmatch(r"[a-f0-9]{32}", token):
            return None
        for extension, content_type in ((".png", "image/png"), (".jpg", "image/jpeg"),
                                        (".gif", "image/gif"), (".webp", "image/webp")):
            for folder in (self.image_dir, *self.media_dirs):
                path = folder / (token + extension)
                if path.is_file():
                    return path, content_type
        return None

    def _image_digest(self, token):
        image = self.image_file(token)
        if not image:
            raise ValueError("Ảnh đầu vào không còn tồn tại hoặc không hợp lệ.")
        return hashlib.sha256(image[0].read_bytes()).hexdigest()

    def job_image(self, job_id, index):
        with self.connect() as db:
            row = db.execute("SELECT images FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            return None
        try:
            images = json.loads(row["images"])
        except (json.JSONDecodeError, TypeError):
            return None
        if not isinstance(images, list) or not 0 <= index < len(images):
            return None
        return self.image_file(images[index])

    def cleanup_images(self):
        if not self.image_dir.is_dir():
            return
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            referenced = self.media.referenced(db)
            referenced.update(row["token"] for row in db.execute("SELECT token FROM image_library"))
            referenced.update(row[0] for row in db.execute("SELECT media_id FROM media WHERE hidden=0"))
            to_delete = [path for path in self.image_dir.iterdir()
                         if path.is_file() and path.stem not in referenced and re.fullmatch(r"[a-f0-9]{32}", path.stem)]
        for path in to_delete:
            path.unlink(missing_ok=True)

    def delete_jobs(self, job_ids):
        if (not isinstance(job_ids, list) or not 1 <= len(job_ids) <= 2000 or
                any(not isinstance(job_id, str) or not re.fullmatch(r"[a-f0-9]{32}", job_id)
                    for job_id in job_ids)):
            raise ValueError("Chọn từ 1 đến 2.000 prompt hợp lệ để xóa.")
        job_ids = list(dict.fromkeys(job_ids))
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute(
                f"SELECT id,status,images FROM jobs WHERE id IN ({','.join('?' for _ in job_ids)})",
                job_ids).fetchall()
            if len(rows) != len(job_ids):
                raise ValueError("Một số prompt đã bị xóa hoặc không còn tồn tại. Làm mới hàng đợi.")
            if any(row["status"] in ("running", "downloading") for row in rows):
                raise ValueError("Không thể xóa prompt đang chạy hoặc đang tải video. Đợi tác vụ kết thúc rồi thử lại.")
            tokens = {token for row in rows for token in json.loads(row["images"] or "[]")}
            db.executemany("DELETE FROM jobs WHERE id=?", [(job_id,) for job_id in job_ids])
            remaining = self.media.referenced(db)
            remaining.update(row["token"] for row in db.execute("SELECT token FROM image_library"))
            remaining.update(row[0] for row in db.execute("SELECT media_id FROM media WHERE hidden=0"))
        for token in tokens - remaining:
            image = self.image_file(token)
            if image:
                image[0].unlink(missing_ok=True)
        return len(job_ids)

    GUARD_PHASE = "Thiếu ảnh nhân vật: "

    def character_needs(self):
        """Nhân vật các prompt đang chờ cần tham chiếu (theo nhân vật riêng của prompt, không có thì theo cảnh gốc).
        Trả về (needs, blocked): needs = danh sách nhân vật {id, code, name, master_token, scenes, project_id} (thiếu ảnh
        lên đầu); blocked = {job_id: [mã nhân vật chưa có ảnh Master đã duyệt]}."""
        with self.connect() as db:
            jobs = db.execute("""SELECT id,scene_id,character_ids FROM jobs WHERE status='waiting'
                                 AND (scene_id IS NOT NULL OR character_ids NOT IN ('','[]'))""").fetchall()
            if not jobs:
                return [], {}
            links = {}
            for row in db.execute("SELECT scene_id,character_id FROM scene_characters ORDER BY rowid"):
                links.setdefault(row["scene_id"], []).append(row["character_id"])
            chars = {row["id"]: dict(row) for row in db.execute(
                """SELECT c.id,c.code,c.name,c.project_id,c.image_prompt,a.image_token AS master_token FROM characters c
                   LEFT JOIN character_assets a ON a.id=c.approved_asset_id""")}
        needs, blocked = {}, {}
        for job in jobs:
            try:
                own = [c for c in json.loads(job["character_ids"] or "[]") if c in chars]
            except (TypeError, ValueError):
                own = []
            for char_id in own or [c for c in links.get(job["scene_id"], []) if c in chars]:
                info = chars[char_id]
                token = info["master_token"] if info["master_token"] and self.image_file(info["master_token"]) else None
                item = needs.setdefault(char_id, {"id": char_id, "code": info["code"], "name": info["name"],
                                                  "project_id": info["project_id"], "master_token": token, "scenes": 0,
                                                  "image_prompt": info["image_prompt"] or ""})
                item["scenes"] += 1
                if not token:
                    blocked.setdefault(job["id"], []).append(info["code"])
        ordered = sorted(needs.values(), key=lambda item: (item["master_token"] is not None, item["code"]))
        return ordered, blocked

    def guard_jobs(self):
        """Cảnh thiếu ảnh nhân vật thì KHÔNG giao cho Muse (tránh tốn credit tạo nhân vật sai). Ghi lý do vào trạng thái
        prompt; có ảnh rồi thì tự bỏ chặn. Tắt được bằng cài đặt character_guard."""
        if self.setting("character_guard", True) is False:
            blocked = {}
        else:
            blocked = self.character_needs()[1]
        wanted = {job_id: self.GUARD_PHASE + ", ".join(codes[:4]) + " — gắn ảnh ở Character Library"
                  for job_id, codes in blocked.items()}
        with self.connect() as db:  # đọc trước: không có gì đổi thì không mở giao dịch ghi (claim chạy mỗi giây)
            marked = {row["id"]: row["phase"] for row in db.execute(
                "SELECT id,phase FROM jobs WHERE status='waiting' AND phase LIKE ?", (self.GUARD_PHASE + "%",))}
            changes = [(phase, job_id) for job_id, phase in wanted.items() if marked.get(job_id) != phase]
            clears = [(job_id,) for job_id in marked if job_id not in wanted]
            if changes or clears:
                db.execute("BEGIN IMMEDIATE")
                db.executemany("UPDATE jobs SET phase=? WHERE id=? AND status='waiting'", changes)
                db.executemany("UPDATE jobs SET phase='Đợi tài khoản' WHERE id=?", clears)
        return blocked

    MANY_ACCOUNTS = 5  # người dùng chọn từ mức này: tài khoản rảnh không ngồi chờ dự án trước xong hẳn

    def sequential(self):
        """Chạy lần lượt từng dự án (mỗi lượt thêm vào hàng đợi = một dự án): xong dự án này mới chạy dự án sau."""
        return self.setting("project_sequential", True) is not False

    @staticmethod
    def current_project(db, blocked=()):
        """Dự án đang tới lượt: dự án cũ nhất còn prompt đang chạy hoặc chờ đã có tài khoản (chưa bị chặn thiếu ảnh nhân vật).
        Prompt chưa có tài khoản nào nhận được / bị chặn không giữ hàng đợi lại (tránh kẹt cả hàng)."""
        guard = ("AND j.id NOT IN (" + ",".join("?" * len(blocked)) + ")") if blocked else ""
        row = db.execute(f"""SELECT j.batch FROM jobs j WHERE (j.status='running' AND COALESCE(j.network_mode, 0) = 0) OR
            (j.status='waiting' AND j.assigned_account_id IS NOT NULL
             AND COALESCE(j.network_mode, 0) = 0 AND COALESCE(j.send_state, 'unsent') != 'uncertain'
             AND COALESCE(j.duration, 0) <= 10 {guard})
            GROUP BY j.batch ORDER BY (SELECT MIN(x.created) FROM jobs x WHERE x.batch=j.batch), MIN(j.rowid) LIMIT 1""",
                         tuple(blocked)).fetchone()
        return row["batch"] if row else None

    def project_queue(self, db, blocked=()):
        """Các dự án chưa xong theo thứ tự chạy; dự án đang tới lượt có current=True."""
        current = self.current_project(db, blocked) if self.sequential() else None
        rows = db.execute("""SELECT batch, MAX(folder) AS folder, MIN(created) AS created, COUNT(*) AS total,
            SUM(status='waiting') AS waiting, SUM(status='running') AS running, SUM(status='done') AS done,
            SUM(status='error') AS error FROM jobs GROUP BY batch HAVING waiting+running>0 ORDER BY created, MIN(rowid)""")
        return [dict(row, current=row["batch"] == current) for row in rows]

    @staticmethod
    def _failed_accounts(raw):
        try:
            items = json.loads(raw or "[]")
        except (TypeError, ValueError):
            return []
        return list(dict.fromkeys(str(item) for item in items if isinstance(item, str) and item))

    @classmethod
    def steal_for_idle(cls, db, room, blocked, batch):
        """Tài khoản sẵn sàng (đã đăng nhập, còn credit) mà không còn prompt nào của mình thì KHÔNG đứng chờ: nhận một prompt
        đang chờ của tài khoản đang bận (lấy từ cuối hàng của tài khoản ôm nhiều prompt nhất). Prompt người dùng tự chọn nick
        (assigned_manual), prompt từng lỗi trên chính tài khoản này (failed_accounts), và prompt bị chặn thiếu ảnh nhân vật
        không bị lấy. Trả True nếu đã chuyển được một prompt."""
        if not room:
            return False
        scope = " AND j.batch=?" if batch else ""
        guard = (" AND j.id NOT IN (" + ",".join("?" * len(blocked)) + ")") if blocked else ""
        extra = ([batch] if batch else [])
        idle = db.execute(f"""SELECT a.id, a.budget FROM accounts a WHERE a.enabled=1 AND a.video_blocked=0 AND a.proxy_mode NOT IN ('standby','briefing')
            AND a.state IN ('new','ready') AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.status='waiting'
            AND COALESCE(j.network_mode, 0) = 0 AND COALESCE(j.send_state, 'unsent') != 'uncertain'
            AND COALESCE(j.duration, 0) <= 10
            AND j.assigned_account_id=a.id{scope}) ORDER BY a.last_used, a.rowid""", extra).fetchall()
        for account in idle:
            candidates = db.execute(f"""SELECT j.id, j.failed_accounts FROM jobs j WHERE j.status='waiting' AND j.assigned_manual=0
                AND COALESCE(j.network_mode, 0) = 0 AND COALESCE(j.send_state, 'unsent') != 'uncertain'
                AND COALESCE(j.duration, 0) <= 10
                AND j.assigned_account_id IS NOT NULL AND j.assigned_account_id!=? AND j.cost<=?{scope}{guard}
                ORDER BY (SELECT count(*) FROM jobs w WHERE w.status='waiting'
                    AND COALESCE(w.network_mode, 0) = 0 AND COALESCE(w.send_state, 'unsent') != 'uncertain'
                    AND COALESCE(w.duration, 0) <= 10
                    AND w.assigned_account_id=j.assigned_account_id) DESC,
                j.created DESC, j.rowid DESC""", [account["id"], account["budget"] + 0.000001, *extra, *blocked]).fetchall()
            job = next((row for row in candidates if account["id"] not in cls._failed_accounts(row["failed_accounts"])), None)
            if job:
                db.execute("UPDATE jobs SET assigned_account_id=? WHERE id=?", (account["id"], job["id"]))
                return True
        return False

    def claim(self, limit):
        self.release_limits()
        self.plan_waiting()
        blocked = self.guard_jobs()
        sequential = self.sequential()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            # limit = số Chrome (tài khoản) chạy cùng lúc. Tài khoản đang chạy còn luồng trống thì mở thêm TAB (không thêm
            # Chrome): chỉ khi mọi tác vụ đang chạy của nó đã gửi prompt xong (gửi lần lượt, không chen nhau lúc đăng nhập).
            # Reference Studio: prompt của dự án bật ảnh tham chiếu chỉ chạy khi jobs.images đã có đủ ảnh cảnh + Master
            # (kiểm tra NGAY trong giao dịch nhận việc: Auto Mapper / người sửa ảnh không chen được vào giữa).
            references = self.references.blocked(db)
            if references:
                blocked = {**blocked, **references}
            stale = [(job_id,) for (job_id,) in db.execute(
                "SELECT id FROM jobs WHERE status='waiting' AND phase LIKE ?", (REF_PHASE + "%",)) if job_id not in references]
            db.executemany("UPDATE jobs SET phase='Đợi tài khoản' WHERE id=?", stale)
            db.executemany("UPDATE jobs SET phase=? WHERE id=? AND status='waiting' AND phase!=?",
                           [(REF_PHASE + reason, job_id, REF_PHASE + reason) for job_id, reason in references.items()])
            room = int(db.execute("SELECT count(*) FROM accounts WHERE state IN ('busy','authenticating','reviewing')")
                       .fetchone()[0] < limit)
            pick = """SELECT j.id AS job_id, a.id AS account_id FROM jobs j JOIN accounts a
                ON a.id=j.assigned_account_id AND a.enabled=1 AND a.video_blocked=0 AND a.proxy_mode NOT IN ('standby','briefing')
                AND a.budget+0.000001>=j.cost
                AND ((a.state IN ('new','ready') AND ?=1) OR (a.state='busy'
                     AND (SELECT count(*) FROM jobs r WHERE r.status='running' AND r.account_id=a.id) < MAX(a.threads, 1)
                     AND NOT EXISTS (SELECT 1 FROM jobs r WHERE r.status='running' AND r.account_id=a.id AND r.submitted=0)))
                WHERE j.status='waiting' AND COALESCE(j.network_mode, 0) = 0
                  AND COALESCE(j.send_state, 'unsent') != 'uncertain'
                  AND COALESCE(j.duration, 0) <= 10 {guard} ORDER BY j.created,j.rowid LIMIT 1""".replace(
                "{guard}", ("AND j.id NOT IN (" + ",".join("?" * len(blocked)) + ")") if blocked else "")
            # Prompt đã chia cho tài khoản nào thì chỉ tài khoản đó chạy: tài khoản khác làm xong phần mình thì CHỜ, không
            # nhận prompt của tài khoản đang chạy (không mở thêm tab chạy chen). Tài khoản bị tắt/hết lượt thì plan_waiting
            # vẫn chia lại prompt của nó như cũ.
            params = [room, *blocked]
            any_project = (pick, list(params))
            batch = None
            if sequential:  # chỉ dự án tới lượt được nhận việc; dự án sau đợi dự án trước xong
                batch = self.current_project(db, blocked)
                if batch is None:
                    return None
                pick = pick.replace("ORDER BY j.created", "AND j.batch=? ORDER BY j.created", 1)
                params.append(batch)
            pair = db.execute(pick, params).fetchone()
            if not pair and self.steal_for_idle(db, room, blocked, batch):
                pair = db.execute(pick, params).fetchone()  # tài khoản rảnh vừa nhận một prompt đang chờ của tài khoản bận
            if not pair and batch and (self.setting("max_accounts", 0) or 0) >= self.MANY_ACCOUNTS:
                # Người dùng chọn chạy nhiều tài khoản: dự án tới lượt hết việc cho tài khoản rảnh thì làm luôn dự án sau.
                pair = db.execute(*any_project).fetchone()
                if not pair and self.steal_for_idle(db, room, blocked, None):
                    pair = db.execute(*any_project).fetchone()
            if not pair:
                return None
            job = dict(db.execute("SELECT * FROM jobs WHERE id=?", (pair["job_id"],)).fetchone())
            image_files = [self.image_file(token) for token in json.loads(job["images"] or "[]")]
            if any(not image for image in image_files):
                db.execute("UPDATE jobs SET status='error',phase='Thiếu ảnh tham chiếu',error=?,updated=? WHERE id=?",
                           ("Ảnh tham chiếu không còn trong thư mục dữ liệu. Gắn lại ảnh bằng một prompt mới.",
                            time.time(), job["id"]))
                return None
            job["images"] = [str(image[0]) for image in image_files]
            account = dict(db.execute("SELECT * FROM accounts WHERE id=?", (pair["account_id"],)).fetchone())
            db.execute("UPDATE jobs SET status='running',phase='Đăng nhập Muse',progress=3,account_id=?,updated=? WHERE id=?",
                       (account["id"], time.time(), job["id"]))
            db.execute("UPDATE accounts SET state='busy',detail='Đang chạy tác vụ',budget=budget-?,last_used=? WHERE id=?",
                       (job["cost"], time.time(), account["id"]))
            job["account_id"] = account["id"]
            job["progress"] = 3
            return job, account

    API_SOURCE = "muse-api:"  # jobs.source_url của prompt chạy bằng Muse API: "muse-api:<video_id>" (rỗng sau dấu : = chưa gửi)

    def claim_api(self, limit):
        """Nhận MỘT prompt đang chờ để chạy bằng Muse API (không cần tài khoản Muse / Chrome). Giữ đúng các chặn của claim:
        thiếu ảnh nhân vật, Reference Studio chưa đủ ảnh, chạy lần lượt từng dự án. limit = số video API chạy cùng lúc."""
        self.plan_waiting()
        blocked = self.guard_jobs()
        sequential = self.sequential()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            references = self.references.blocked(db)
            if references:
                blocked = {**blocked, **references}
            db.executemany("UPDATE jobs SET phase=? WHERE id=? AND status='waiting' AND phase!=?",
                           [(REF_PHASE + reason, job_id, REF_PHASE + reason) for job_id, reason in references.items()])
            running = db.execute("SELECT count(*) FROM jobs WHERE status='running' AND source_url LIKE ?",
                                 (self.API_SOURCE + "%",)).fetchone()[0]
            if running >= max(1, limit):
                return None
            pick = """SELECT id FROM jobs j WHERE j.status='waiting'
                AND COALESCE(j.network_mode, 0) = 0 AND COALESCE(j.send_state, 'unsent') != 'uncertain'
                AND COALESCE(j.duration, 0) <= 10 {guard} ORDER BY j.created,j.rowid LIMIT 1""".replace(
                "{guard}", ("AND j.id NOT IN (" + ",".join("?" * len(blocked)) + ")") if blocked else "")
            params = list(blocked)
            if sequential:  # dự án cũ nhất còn prompt đang chạy / đang chờ (không cần tài khoản như claim)
                guard = ("AND j.id NOT IN (" + ",".join("?" * len(blocked)) + ")") if blocked else ""
                current = db.execute(f"""SELECT j.batch FROM jobs j
                    WHERE (j.status='running' AND COALESCE(j.network_mode, 0) = 0)
                       OR (j.status='waiting' AND COALESCE(j.network_mode, 0) = 0
                           AND COALESCE(j.send_state, 'unsent') != 'uncertain'
                           AND COALESCE(j.duration, 0) <= 10 {guard})
                    GROUP BY j.batch ORDER BY (SELECT MIN(x.created) FROM jobs x WHERE x.batch=j.batch), MIN(j.rowid)
                    LIMIT 1""", tuple(blocked)).fetchone()
                if current is None:
                    return None
                pick = pick.replace("ORDER BY", "AND j.batch=? ORDER BY", 1)
                params.append(current["batch"])
            row = db.execute(pick, params).fetchone()
            if not row:
                return None
            job = dict(db.execute("SELECT * FROM jobs WHERE id=?", (row["id"],)).fetchone())
            image_files = [self.image_file(token) for token in json.loads(job["images"] or "[]")]
            if any(not image for image in image_files):
                db.execute("UPDATE jobs SET status='error',phase='Thiếu ảnh tham chiếu',error=?,updated=? WHERE id=?",
                           ("Ảnh tham chiếu không còn trong thư mục dữ liệu. Gắn lại ảnh bằng một prompt mới.",
                            time.time(), job["id"]))
                return None
            job["images"] = [str(image[0]) for image in image_files]
            db.execute("""UPDATE jobs SET status='running',phase='Muse API: chuẩn bị gửi',progress=3,account_id=NULL,
                          source_url=?,updated=? WHERE id=?""", (self.API_SOURCE, time.time(), job["id"]))
            job.update(account_id=None, progress=3, source_url=self.API_SOURCE)
            return job

    def api_started(self, job_id, video_id, source=""):
        """source: nguồn API đã nhận việc. Sau này đổi nguồn trong Cài đặt thì vẫn hỏi / tải video đúng nơi đã đặt."""
        with self.connect() as db:
            db.execute("UPDATE jobs SET source_url=?,api_source=?,phase='Muse API đã nhận việc; chờ video',updated=? WHERE id=?",
                       (self.API_SOURCE + str(video_id)[:200], source, time.time(), job_id))

    def api_video_id(self, job):
        """Mã video bên nhà cung cấp API của tác vụ đã gửi, '' nếu không phải tác vụ API."""
        url = str(job["source_url"] or "")
        return url[len(self.API_SOURCE):] if job["submitted"] and url.startswith(self.API_SOURCE) else ""

    def begin_api_fetch(self, job_id):
        """Lấy lại video của tác vụ API đã gửi (đã trả tiền) mà bị lỗi khi chờ / tải. Không đặt lại. None: không phải tác vụ API."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            job = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not job or job["status"] != "error" or not self.api_video_id(job):
                return None
            db.execute("UPDATE jobs SET status='running',phase='Lấy lại video đã đặt qua API',error='',updated=? WHERE id=?",
                       (time.time(), job_id))
            return dict(job, status="running")

    def api_requeue(self, job_id, reason):
        """Muse API báo rõ là CHƯA nhận việc (giới hạn tốc độ, máy chủ bận): trả prompt về hàng chờ, không tính lỗi."""
        with self.connect() as db:
            db.execute("""UPDATE jobs SET status='waiting',phase=?,progress=0,account_id=NULL,submitted=0,source_url='',
                          updated=? WHERE id=? AND status='running'""", (f"Đợi Muse API: {reason}"[:200], time.time(), job_id))

    def api_resumable(self):
        """Prompt Muse API đã gửi xong nhưng app tắt khi đang chờ: chạy tiếp (chỉ hỏi và tải video, không gửi lại)."""
        with self.connect() as db:
            return [dict(r) for r in db.execute(
                "SELECT * FROM jobs WHERE status='running' AND submitted=1 AND source_url LIKE ? AND length(source_url)>?",
                (self.API_SOURCE + "%", len(self.API_SOURCE)))]

    def claim_reference(self, limit=1):
        """Tác vụ tạo ảnh tham chiếu (Master / ảnh cảnh) + tài khoản Muse rảnh, hoặc None."""
        self.release_limits()
        return self.references.claim(limit)

    def plan_waiting(self, fresh=None):
        """Chạy theo lượt (nếu bật) rồi chia prompt đang chờ; báo engine tài khoản vừa đổi proxy để mở lại Chrome."""
        self._rotated = {"activated": [], "changed": []}
        result = self._plan_waiting(fresh)
        changed = list(self._rotated.get("activated") or [])  # chỉ tài khoản vừa nhận proxy mới cần mở lại Chrome
        callback = getattr(self, "on_rotate", None)
        if changed and callable(callback):
            try:
                callback(changed)
            except Exception:
                pass
        return result

    def _rotation_apply(self, fn):
        from . import account_rotation
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            cfg = self.setting_in(db, "account_rotation", None) or {}
            result = fn(db, cfg, account_rotation)
        callback = getattr(self, "on_rotate", None)
        if result.get("activated") and callable(callback):
            try:
                callback(list(result["activated"]))
            except Exception:
                pass
        self.plan_waiting(result.get("activated") or None)
        return result

    def setup_rotation(self, on, slots=5, proxies=(), brief=None):
        """Bật/tắt Chạy theo lượt. proxies: id proxy profile (mỗi lượt giữ 1 proxy); trống thì dùng `slots`.
        brief: nội dung huấn luyện kịch bản — mọi tài khoản vào lượt phải học xong mới tạo video ('' = bỏ; None = giữ)."""
        old = self.setting("account_rotation", None) or {}
        cfg = {"on": bool(on), "slots": max(1, min(50, int(slots or 5))), "proxies": [str(p) for p in proxies or () if p],
               "brief_id": old.get("brief_id") or "", "yielded": {}}
        if brief is not None:
            text = str(brief or "").strip()
            if not text:
                cfg["brief_id"] = ""
            elif text != self.rotation_brief_text(cfg["brief_id"]):
                cfg["brief_id"] = self._new_brief(text)
        self.save_setting("account_rotation", cfg)

        def run(db, _cfg, rot):
            if cfg["on"]:
                return rot.setup(db, cfg)
            changed = [r[0] for r in db.execute("SELECT id FROM accounts WHERE proxy_mode IN ('standby','briefing')")]
            # Tài khoản đang học kịch bản cũng ra khỏi chế độ lượt: để lại thì học xong / lỗi nó kẹt «chờ lượt» mãi.
            db.execute("""UPDATE accounts SET proxy_mode=CASE WHEN proxy_mode='briefing' AND COALESCE(proxy_profile_id,'')!=''
                          THEN 'profile' ELSE 'default' END WHERE proxy_mode IN ('standby','briefing')""")
            return {"activated": [], "changed": changed}
        return self._rotation_apply(run)

    def _new_brief(self, text):
        from .muse_training import MAX_TEXT, SCHEMA
        if len(text) > MAX_TEXT:
            raise ValueError(f"Bản huấn luyện kịch bản dài quá {MAX_TEXT} ký tự.")
        with self.connect() as db:
            db.executescript(SCHEMA)
            brief_id = uuid.uuid4().hex
            db.execute("INSERT INTO muse_training(id,text,created) VALUES(?,?,?)", (brief_id, text, time.time()))
        return brief_id

    def rotation_brief_text(self, brief_id=None):
        if brief_id is None:
            brief_id = (self.setting("account_rotation", None) or {}).get("brief_id") or ""
        if not brief_id:
            return ""
        with self.connect() as db:
            row = db.execute("SELECT text FROM muse_training WHERE id=?", (brief_id,)).fetchone()
        return row[0] if row else ""

    def rotation_brief_draft(self):
        """Bản nháp huấn luyện kịch bản từ prompt đang chờ của kịch bản chạy trước nhất (tiếng Anh: lời dẫn + cảnh đánh số)."""
        with self.connect() as db:
            row = db.execute("SELECT batch FROM jobs WHERE status IN ('waiting','running') ORDER BY created,rowid LIMIT 1").fetchone()
            if not row:
                raise ValueError("Chưa có kịch bản nào đang chờ chạy trong Tạo video hàng loạt.")
            prompts = [r[0] for r in db.execute(
                "SELECT prompt FROM jobs WHERE batch=? ORDER BY ordinal", (row[0],))]
        from .account_rotation import brief_text
        return brief_text(prompts)

    def briefed(self, account_id, ok):
        from .account_rotation import briefed
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            moved = briefed(db, account_id, ok)
        if moved:
            self.plan_waiting([account_id] if ok else None)
        return moved

    def _rotation_yield(self, account_id, on):
        cfg = self.setting("account_rotation", None) or {}
        yielded = {k: v for k, v in (cfg.get("yielded") or {}).items() if time.time() - float(v or 0) < 86400}
        if on:
            yielded[account_id] = time.time()
        else:
            yielded.pop(account_id, None)
        cfg["yielded"] = yielded
        self.save_setting("account_rotation", cfg)

    def rotation_promote(self, account_id, from_id=None):
        self._rotation_yield(account_id, False)
        if from_id:
            self._rotation_yield(from_id, True)
        return self._rotation_apply(lambda db, cfg, rot: rot.promote(db, cfg, account_id, from_id))

    def rotation_demote(self, account_id):
        self._rotation_yield(account_id, True)
        return self._rotation_apply(lambda db, cfg, rot: rot.demote(db, account_id))

    def rotation_summary(self, accounts=None):
        from .account_rotation import rank, summary
        with self.connect() as db:
            if accounts is None:
                accounts = [dict(r) for r in db.execute(
                    "SELECT id,enabled,state,video_blocked,proxy_mode FROM accounts ORDER BY rowid")]
            result = summary(accounts, self.setting_in(db, "account_rotation", None))
            if len(result["queue"]) > 1:  # thứ tự vào lượt thật (đã chấm điểm), để cột «Chờ lượt #n» đúng
                cfg = self.setting_in(db, "account_rotation", None)
                result["queue"] = [r["id"] for r in rank(db, [{"id": i} for i in result["queue"]], cfg=cfg)]
        return result

    def setting_in(self, db, key, default=None):
        row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def _plan_waiting(self, fresh=None):
        """Balance unassigned prompts across eligible accounts and retain each assignment.
        fresh: id các tài khoản vừa sẵn sàng — được chia thêm prompt đang chờ của tài khoản khác."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            from .account_rotation import rotate
            self._rotated = rotate(db, self.setting_in(db, "account_rotation", None))
            if self._rotated["activated"]:
                fresh = list(fresh or ()) + list(self._rotated["activated"])
            accounts = [dict(row) for row in db.execute(
                """SELECT id,budget,rowid FROM accounts
                   WHERE enabled=1 AND video_blocked=0 AND proxy_mode NOT IN ('standby','briefing') AND state IN ('new','ready','busy','checking') ORDER BY rowid""")]
            eligible = {account["id"] for account in accounts}
            stale = db.execute(
                """SELECT j.id FROM jobs j LEFT JOIN accounts a ON a.id=j.assigned_account_id
                   WHERE j.status='waiting' AND j.assigned_account_id IS NOT NULL
                   AND (a.id IS NULL OR a.enabled!=1 OR a.video_blocked=1 OR a.proxy_mode IN ('standby','briefing') OR a.state NOT IN ('new','ready','busy','checking'))"""
            ).fetchall()
            stale_ids = [row["id"] for row in stale]
            if stale_ids:
                db.executemany("UPDATE jobs SET assigned_account_id=NULL WHERE id=?",
                               [(job_id,) for job_id in stale_ids])
            for account in accounts:
                assigned = db.execute(
                    """SELECT id,cost FROM jobs WHERE status='waiting' AND assigned_account_id=?
                       ORDER BY created DESC,rowid DESC""", (account["id"],)).fetchall()
                planned_cost = sum(row["cost"] for row in assigned)
                while assigned and planned_cost > account["budget"] + 0.000001:
                    job = assigned.pop(0)
                    db.execute("UPDATE jobs SET assigned_account_id=NULL WHERE id=?", (job["id"],))
                    planned_cost -= job["cost"]
            counts = {account_id: 0 for account_id in eligible}
            budgets = {account["id"]: account["budget"] for account in accounts}
            for row in db.execute(
                    """SELECT account_id,COUNT(*) AS count FROM jobs
                       WHERE status='running' AND account_id IS NOT NULL GROUP BY account_id"""):
                if row["account_id"] in counts:
                    counts[row["account_id"]] += row["count"]
            for row in db.execute(
                    """SELECT assigned_account_id,cost FROM jobs
                       WHERE status='waiting' AND assigned_account_id IS NOT NULL"""):
                account_id = row["assigned_account_id"]
                if account_id in counts:
                    counts[account_id] += 1
                    budgets[account_id] -= row["cost"]
            unassigned = db.execute(
                "SELECT id,cost,failed_accounts FROM jobs WHERE status='waiting' AND assigned_account_id IS NULL ORDER BY created,rowid"
            ).fetchall()
            for job in unassigned:
                failed = set(self._failed_accounts(job["failed_accounts"]))
                choices = [account for account in accounts
                           if account["id"] not in failed and budgets[account["id"]] + 0.000001 >= job["cost"]]
                if not choices:
                    continue
                account = min(choices, key=lambda item: (counts[item["id"]], item["rowid"]))
                db.execute("UPDATE jobs SET assigned_account_id=? WHERE id=?",
                           (account["id"], job["id"]))
                budgets[account["id"]] -= job["cost"]
                counts[account["id"]] += 1
            # Tài khoản VỪA sẵn sàng (thêm mới, đăng nhập lại, kiểm tra xong, hết giới hạn) nhận ngay phần prompt đang chờ
            # của tài khoản đang ôm nhiều hơn, kể cả khi đang chạy. Tài khoản chạy xong phần mình thì vẫn CHỜ như cũ (không
            # lấy prompt của tài khoản khác). Prompt người dùng tự chọn nick (assigned_manual) hoặc từng lỗi trên tài khoản
            # nhận (failed_accounts) giữ nguyên.
            moved = 0
            for receiver in [a for a in accounts if a["id"] in set(fresh or ())]:
                movable = {a["id"]: [dict(row) for row in db.execute(
                    """SELECT id,cost,failed_accounts FROM jobs WHERE status='waiting' AND assigned_manual=0 AND assigned_account_id=?
                       ORDER BY created DESC,rowid DESC""", (a["id"],))
                    if receiver["id"] not in self._failed_accounts(row["failed_accounts"])]
                    for a in accounts if a["id"] != receiver["id"]}
                while True:
                    donors = [a for a in accounts if movable.get(a["id"])]
                    if not donors:
                        break
                    donor = max(donors, key=lambda item: (counts[item["id"]], -item["rowid"]))
                    job = movable[donor["id"]][0]
                    if (counts[donor["id"]] - counts[receiver["id"]] <= 1
                            or budgets[receiver["id"]] + 0.000001 < job["cost"]):
                        break
                    movable[donor["id"]].pop(0)
                    db.execute("UPDATE jobs SET assigned_account_id=? WHERE id=?", (receiver["id"], job["id"]))
                    counts[donor["id"]] -= 1
                    counts[receiver["id"]] += 1
                    budgets[donor["id"]] += job["cost"]
                    budgets[receiver["id"]] -= job["cost"]
                    moved += 1
            return len(unassigned) + moved

    def phase(self, job_id, phase, source_url=None):
        progress = self.phase_progress(phase)
        with self.connect() as db:
            if source_url:
                db.execute("UPDATE jobs SET phase=?,source_url=?,progress=MAX(progress,?),updated=? WHERE id=?",
                           (phase, source_url, progress, time.time(), job_id))
            else:
                db.execute("UPDATE jobs SET phase=?,progress=MAX(progress,?),updated=? WHERE id=?",
                           (phase, progress, time.time(), job_id))

    @staticmethod
    def phase_progress(phase):
        if phase == "Đã tải MP4":
            return 100
        if "Đang tải MP4" in phase:
            return 94
        if "video sẵn sàng" in phase.lower() or "đã có video" in phase.lower():
            return 90
        if "Muse đang tạo video" in phase:
            return 20
        if "đã bắt đầu gửi" in phase.lower():
            return 18
        if "chuẩn bị gửi prompt" in phase.lower():
            return 15
        if "tải ảnh nhân vật" in phase.lower():
            return 12
        if "kiểm tra hộp thư" in phase.lower() or "chờ otp" in phase.lower():
            return 8
        if "đăng nhập" in phase.lower() or "kiểm tra phiên muse" in phase.lower():
            return 5
        return 0

    def submitting(self, job_id):
        # Commit BEFORE pressing Enter: even an ambiguous network failure must not resend.
        with self.connect() as db:
            db.execute("UPDATE jobs SET submitted=1,phase='Đã bắt đầu gửi; chờ video',updated=? WHERE id=? AND status='running'",
                       (time.time(), job_id))

    def finish(self, job_id, output=None, error="", account_state="ready"):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            job = db.execute("SELECT * FROM jobs WHERE id=? AND status='running'", (job_id,)).fetchone()
            if not job:
                return
            if error and not job["submitted"]:
                db.execute("UPDATE accounts SET budget=budget+? WHERE id=?", (job["cost"], job["account_id"]))
            db.execute("UPDATE jobs SET status=?,phase=?,progress=?,output=?,error=?,updated=? WHERE id=?",
                       ("error" if error else "done", "Cần kiểm tra" if error else "Đã tải MP4",
                        job["progress"] if error else 100, output, error, time.time(), job_id))
            state = account_after(db, job["account_id"], account_state, job_id)
            db.execute("UPDATE accounts SET state=?,detail=? WHERE id=?",
                       (state, "Đang chạy tác vụ" if state == "busy" and account_state == "ready" else error, job["account_id"]))
            if not error:  # vừa tải được video: phiên chắc chắn còn sống
                db.execute("UPDATE accounts SET health='LIVE',last_checked=?,last_error='',check_failures=0 WHERE id=?",
                           (time.time(), job["account_id"]))
        if output and not error:
            try:
                self.media.sync_generated()  # video vừa tải hiện ngay trong Thư viện Video & Ảnh
            except Exception:
                pass  # thư viện lỗi không được làm hỏng kết quả tác vụ; bấm Làm mới để đồng bộ lại

    CORE_FIELDS = ("setting", "camera", "behavior", "action")  # 4 trường của dạng "Bối cảnh N: …, góc quay: …" tiếng Việt
    # Mọi trường của prompt khung đầy đủ (SETTING/ENVIRONMENT, CHARACTERS, CAMERA, CHARACTER BEHAVIOR, ACTION, AUDIO,
    # CONTINUITY, RENDERING RULES, ENDING FRAME): hiện và sửa được ở Prompt Studio, sửa xong gán ngược vào prompt.
    DETAIL_FIELDS = ("setting", "characters", "camera", "behavior", "action", "audio", "continuity", "rendering", "ending")
    SCENE_PROMPT = re.compile(
        r"^\s*b[ốo]i\s*c[ảa]nh\s*\d*\s*:\s*(?P<setting>.*?),\s*g[óo]c\s*quay\s*:\s*(?P<camera>.*?),\s*"
        r"h[àa]nh\s*vi\s*nh[âa]n\s*v[ậa]t\s*:\s*(?P<behavior>.*?),\s*n[ộo]i\s*dung\s*h[àa]nh\s*[đd][ộo]ng"
        r"(?:\s*nh[âa]n\s*v[ậa]t)?\s*:\s*(?P<action>.*?)\s*;?\s*$", re.IGNORECASE | re.DOTALL)

    def job_detail(self, job_id):
        """Toàn bộ thông tin một tác vụ cho Prompt Studio."""
        with self.connect() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            raise ValueError("Không tìm thấy prompt này trong hàng đợi.")
        job = dict(row)
        job["images"] = [token for token in json.loads(job["images"] or "[]") if self.image_file(token)]
        job["name"] = f"Prompt {job['ordinal'] + 1}"
        try:
            details = json.loads(job.pop("details") or "{}")
        except (TypeError, ValueError):
            details = {}
        parsed = self.prompt_details(job["prompt"])  # trường tách thẳng từ prompt; ghi chú đã lưu thì ưu tiên
        job["details"] = {field: str(details.get(field) or parsed.get(field) or "") for field in self.DETAIL_FIELDS}
        job["editable"] = job["status"] != "running"
        return job

    def update_job(self, job_id, prompt, details=None, images=None, mode="text", account_id=None, video=None):
        """Lưu chỉnh sửa từ Prompt Studio. Không sửa được tác vụ đang chạy.
        video: {aspect, duration, resolution} riêng của prompt này (không truyền = giữ nguyên)."""
        video = video_options(video) if isinstance(video, dict) else None
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 20000:
            raise ValueError("Prompt trống hoặc dài quá 20.000 ký tự.")
        if mode not in ("text", "image"):
            raise ValueError("Loại tác vụ không hợp lệ.")
        details = details if isinstance(details, dict) else {}
        details = {field: str(details.get(field) or "").strip()[:5000] for field in self.DETAIL_FIELDS}
        images = images if images is not None else []
        if (not isinstance(images, list) or len(images) > 10 or
                any(not isinstance(t, str) or not re.fullmatch(r"[a-f0-9]{32}", t) or not self.image_file(t) for t in images)):
            raise ValueError("Ảnh tham chiếu không hợp lệ hoặc quá 10 ảnh.")
        if mode == "image" and not images:
            raise ValueError("Loại Ảnh → video cần ít nhất một ảnh tham chiếu.")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT status,images,images_origin,prompt FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not row:
                raise ValueError("Không tìm thấy prompt này trong hàng đợi.")
            if row["status"] == "running":
                raise ValueError("Prompt đang chạy, không sửa được. Đợi chạy xong rồi sửa và bấm Chạy lại.")
            if row["status"] == "downloading":
                raise ValueError("Đang tải lại video của prompt này, chưa sửa được. Đợi tải xong rồi sửa.")
            if prompt.strip() == row["prompt"]:
                # Chỉ sửa ở ô trường (không sửa chữ prompt): gán giá trị mới của từng trường vào đúng chỗ trong prompt
                before = self.prompt_details(row["prompt"])
                changed = {k: v for k, v in details.items() if v.strip() and v.strip() != before.get(k, "")}
                if changed:
                    prompt = apply_fields(row["prompt"], changed)
            from .simple_prompt import clean
            prompt = clean(prompt) or prompt  # không nhận trường có nhãn
            # Người dùng đổi ảnh: từ giờ là ảnh tự gắn, Auto Character Mapper không ghi đè nếu chưa xác nhận.
            origin = "manual" if json.loads(row["images"] or "[]") != images else row["images_origin"]
            if account_id:
                account = db.execute("SELECT enabled FROM accounts WHERE id=?", (account_id,)).fetchone()
                if not account:
                    raise ValueError("Tài khoản đã chọn không còn trong danh sách.")
            db.execute("UPDATE jobs SET prompt=?,details=?,images=?,generation_mode=?,assigned_account_id=?,assigned_manual=?,images_origin=?,failed_accounts='[]',updated=? WHERE id=?",
                       (prompt.strip(), json.dumps(details, ensure_ascii=False), json.dumps(images), mode,
                        account_id or None, int(bool(account_id)), origin, time.time(), job_id))
            if video:
                db.execute("UPDATE jobs SET aspect=?,duration=?,resolution=? WHERE id=?",
                           (video["aspect"], video["duration"], video["resolution"], job_id))
        self.plan_waiting()
        self.cleanup_images()
        return self.job_detail(job_id)

    def fixed_targets(self, db, fixed, jobs):
        """Ảnh nhân vật cố định dành cho từng tác vụ. jobs: [(khóa, scene_id, character_ids JSON)].
        Ảnh thường: vào mọi tác vụ. Ảnh Master đã duyệt của nhân vật X: chỉ vào tác vụ có X (nhân vật chọn riêng cho
        prompt; không có thì nhân vật của cảnh gốc). Tác vụ không có liên kết nhân vật–cảnh nào (prompt dán tay) nhận như
        ảnh cố định thường. Trả về {khóa: [token]} giữ thứ tự đã chọn."""
        jobs = list(jobs)
        if not fixed:
            return {key: [] for key, _scene, _chars in jobs}
        marks = ",".join("?" * len(fixed))
        masters = {}
        for row in db.execute(f"""SELECT a.image_token, c.id FROM characters c JOIN character_assets a ON a.id=c.approved_asset_id
                                  WHERE a.image_token IN ({marks})""", list(fixed)):
            masters.setdefault(row[0], set()).add(row[1])
        scene_ids = list({scene for _key, scene, _chars in jobs if scene})
        known, links = set(), {}
        if masters and scene_ids:
            known = {row[0] for row in db.execute(
                f"SELECT id FROM scenes WHERE id IN ({','.join('?' * len(scene_ids))})", scene_ids)}
            for row in db.execute(f"SELECT scene_id, character_id FROM scene_characters WHERE scene_id IN "
                                  f"({','.join('?' * len(scene_ids))})", scene_ids):
                links.setdefault(row[0], set()).add(row[1])
        result = {}
        for key, scene, chars in jobs:
            try:
                own = {c for c in json.loads(chars or "[]") if isinstance(c, str)}
            except (TypeError, ValueError):
                own = set()
            mapped = bool(own) or scene in known
            linked = own or links.get(scene, set())
            result[key] = [t for t in fixed if t not in masters or not mapped or masters[t] & linked]
        return result

    def apply_waiting(self, options, previous=None, images_only=False):
        """Áp thiết lập video ở khung bên phải (tỉ lệ, thời lượng, độ phân giải, ảnh nhân vật cố định) cho MỌI prompt
        đang chờ, chưa gửi Muse — không phải dán lại prompt. images_only=True: chỉ đổi ảnh nhân vật cố định, giữ tỉ lệ /
        thời lượng / độ phân giải riêng của từng prompt. Ảnh riêng đã gắn cho prompt luôn được giữ. previous: ảnh cố định
        cũ (cho prompt thêm từ bản trước, chưa ghi fixed_images). Prompt mà ảnh cố định + ảnh riêng vượt 10 ảnh thì
        KHÔNG đổi và được liệt kê trong "over" để người dùng xử lý. Trả về {updated, trimmed, over}."""
        options = video_options(options)
        fixed = options["characters"]
        for token in fixed:
            if not self.image_file(token):
                raise ValueError("Ảnh nhân vật cố định không còn trong thư viện.")
        previous = [t for t in (previous if isinstance(previous, list) else [])
                    if isinstance(t, str) and re.fullmatch(r"[a-f0-9]{32}", t)][:10]
        changed, over = 0, []
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("SELECT id,prompt,ordinal,folder,scene_id,character_ids,images,fixed_images,generation_mode,"
                              "aspect,duration,resolution FROM jobs WHERE status='waiting' ORDER BY created,rowid").fetchall()
            targets = self.fixed_targets(db, fixed, [(r["id"], r["scene_id"], r["character_ids"]) for r in rows])
            for row in rows:
                images = json.loads(row["images"] or "[]")
                old = set(json.loads(row["fixed_images"] or "[]")) | set(previous)
                own = [t for t in images if t not in old]
                target = targets[row["id"]]
                merged = list(dict.fromkeys(target + own))
                if len(merged) > MAX_IMAGES:
                    over.append({"id": row["id"], "name": f"Prompt {row['ordinal'] + 1}", "folder": row["folder"] or "",
                                 "images": len(merged)})
                    continue
                added = [t for t in target if t not in own]
                mode = "image" if merged else "text"
                if images_only:
                    aspect, duration, resolution = row["aspect"], row["duration"], row["resolution"]
                else:
                    aspect = options["aspect"] or prompt_aspect(row["prompt"])
                    resolution = options["resolution"]
                    duration = prompt_seconds(row["prompt"]) or options["duration"]
                values = (aspect, duration, resolution, json.dumps(merged), json.dumps(added), mode)
                if values == (row["aspect"], row["duration"], row["resolution"], row["images"], row["fixed_images"],
                              row["generation_mode"]):
                    continue
                db.execute("UPDATE jobs SET aspect=?,duration=?,resolution=?,images=?,fixed_images=?,generation_mode=?,"
                           "updated=? WHERE id=?", values + (time.time(), row["id"]))
                changed += 1
        if changed:
            self.cleanup_images()
        return {"updated": changed, "trimmed": len(over), "over": over}

    def rerun(self, job_id, confirmed=False):
        """Đưa một prompt đã Xong hoặc Lỗi về Chờ để chạy lại. File video cũ vẫn giữ trong thư mục lưu."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT status,submitted,send_state FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not row:
                raise ValueError("Không tìm thấy prompt này trong hàng đợi.")
            if row["status"] == "running":
                raise ValueError("Prompt đang chạy.")
            if row["status"] == "downloading":
                raise ValueError("Đang tải lại video của prompt này. Đợi tải xong rồi hãy tạo lại.")
            if row["status"] == "waiting":
                raise ValueError("Prompt đang chờ chạy rồi.")
            send_state = str(row["send_state"] or "unsent")
            if not confirmed and (
                send_state == "uncertain"
                or (row["status"] in ("error", "needs_review") and row["submitted"])
                or (row["status"] == "needs_review" and send_state == "sent")
            ):
                raise ValueError("Prompt này có thể đã được gửi lên Muse. Kiểm tra Muse trước; xác nhận để vẫn chạy lại.")
            db.execute("""UPDATE jobs SET status='waiting',phase='Đợi tài khoản',progress=0,error='',account_id=NULL,
                          assigned_account_id=CASE WHEN assigned_manual=1 THEN assigned_account_id END,
                          submitted=0,auto_retries=0,failed_accounts='[]',output=NULL,
                          source_url='',post_status='',upscaled_output=NULL,network_mode=0,network_worker='',
                          send_state='unsent',download_url='',download_attempts=0,download_error='',review_note='',
                          updated=? WHERE id=?""",
                       (time.time(), job_id))
            # Cảnh chạy lại: video ghép (nếu có) sẽ được ghép lại khi lượt đó xong hết.
            db.execute("""UPDATE batch_options SET stitch_status='',stitch_error='' WHERE stitch=1
                          AND batch=(SELECT batch FROM jobs WHERE id=?)""", (job_id,))
        self.plan_waiting()

    AUTO_RETRIES = 2

    def job_state(self, job_id):
        with self.connect() as db:
            row = db.execute("SELECT status,submitted,source_url FROM jobs WHERE id=?", (job_id,)).fetchone()
        return dict(row) if row else {}

    FAILED_RETRIES = 2  # Muse lỗi / không trả video: tự chạy lại tối đa 2 lần (có thể bằng tài khoản khác)

    def mark_limited(self, account_id, until, note):
        """Tài khoản hết hạn mức: tạm dừng tới `until` (không có ngày thì 24 giờ), chia lại mọi prompt đang chờ của nó."""
        until = until if until and until > time.time() else time.time() + 24 * 3600
        with self.connect() as db:
            db.execute("UPDATE accounts SET state='limited',detail=?,limited_until=? WHERE id=?", (note[:300], until, account_id))
            from .muse_capacity import record_limit
            record_limit(db, account_id, note)   # mốc chạm hạn mức → ước lượng số video/ngày
            db.execute("UPDATE jobs SET assigned_account_id=NULL,assigned_manual=0 WHERE status='waiting' AND assigned_account_id=?",
                       (account_id,))
        self.plan_waiting()

    def release_limits(self):
        """Hạn mức đã đặt lại: cho tài khoản chạy tiếp. Trả về danh sách ID tài khoản vừa được mở lại."""
        with self.connect() as db:
            now = time.time()
            fresh = [row[0] for row in db.execute(
                "SELECT id FROM accounts WHERE state='limited' AND limited_until>0 AND limited_until<=?", (now,))]
            if fresh:
                db.execute("""UPDATE accounts SET state='ready',detail='Hạn mức đã đặt lại; tài khoản chạy tiếp.',limited_until=0,
                              health=CASE WHEN health='QUOTA_LIMITED' THEN 'LIVE' ELSE health END,
                              last_error=CASE WHEN health='QUOTA_LIMITED' THEN '' ELSE last_error END
                              WHERE state='limited' AND limited_until>0 AND limited_until<=?""", (now,))
        if fresh:
            self.plan_waiting(fresh)
        return fresh

    def clear_limited(self, account_ids=None) -> int:
        """Mở khóa ngay các tài khoản đang bị khóa hạn mức (`state='limited'` hoặc `health='QUOTA_LIMITED'`).
        Truyền `account_ids=None` để mở khóa tất cả, hoặc danh sách ID cụ thể. Trả về số tài khoản đã mở."""
        if account_ids is not None:
            ids = [str(account_ids)] if isinstance(account_ids, str) else [str(aid) for aid in account_ids if aid]
            if not ids:
                return 0
        else:
            ids = None
        unlocked: list[str] = []
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if ids is None:
                unlocked = [row[0] for row in db.execute(
                    "SELECT id FROM accounts WHERE state='limited' OR health='QUOTA_LIMITED' OR limited_until>0"
                )]
                if unlocked:
                    db.execute("""UPDATE accounts
                                  SET state=CASE WHEN state='limited' THEN 'ready' ELSE state END,
                                      detail=CASE WHEN state='limited' THEN '' ELSE detail END,
                                      limited_until=0,
                                      health=CASE WHEN health='QUOTA_LIMITED' THEN 'LIVE' ELSE health END,
                                      last_error=CASE WHEN health='QUOTA_LIMITED' THEN '' ELSE last_error END
                                  WHERE state='limited' OR health='QUOTA_LIMITED' OR limited_until>0""")
            else:
                for aid in dict.fromkeys(ids):
                    row = db.execute(
                        "SELECT id FROM accounts WHERE id=? AND (state='limited' OR health='QUOTA_LIMITED' OR limited_until>0)",
                        (aid,),
                    ).fetchone()
                    if not row:
                        continue
                    db.execute("""UPDATE accounts
                                  SET state=CASE WHEN state='limited' THEN 'ready' ELSE state END,
                                      detail=CASE WHEN state='limited' THEN '' ELSE detail END,
                                      limited_until=0,
                                      health=CASE WHEN health='QUOTA_LIMITED' THEN 'LIVE' ELSE health END,
                                      last_error=CASE WHEN health='QUOTA_LIMITED' THEN '' ELSE last_error END
                                  WHERE id=?""", (aid,))
                    unlocked.append(aid)
        if unlocked:
            self.plan_waiting(unlocked)
        return len(unlocked)

    def clear_all_limits_once(self, sentinel_key: str = "muse_network_clear_limits_v1") -> int:
        """Chạy đúng 1 lần theo khóa `sentinel_key`: mở khóa toàn bộ tài khoản từng bị gắn nhầm hạn mức."""
        if self.setting(sentinel_key, False):
            return 0
        count = self.clear_limited()
        self.save_setting(sentinel_key, True)
        return count

    def requeue_failed(self, job_id, note, refund=True, limit=None):
        """Muse không tạo được video (lỗi, hết hạn mức, quá lâu không trả video): đưa tác vụ về hàng đợi để chạy lại, có thể
        bằng tài khoản khác. Tối đa FAILED_RETRIES lần. Trả về True nếu đã đưa lại."""
        limit = self.FAILED_RETRIES if limit is None else limit
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            job = db.execute("SELECT * FROM jobs WHERE id=? AND status='running'", (job_id,)).fetchone()
            if not job or job["auto_retries"] >= limit:
                return False
            if refund:
                db.execute("UPDATE accounts SET budget=budget+? WHERE id=?", (job["cost"], job["account_id"]))
            db.execute("UPDATE accounts SET state=?,detail=? WHERE id=? AND state='busy'",
                       (account_after(db, job["account_id"], "ready", job_id), "", job["account_id"]))
            db.execute("""UPDATE jobs SET status='waiting',phase=?,progress=0,error='',account_id=NULL,assigned_account_id=NULL,
                          assigned_manual=0,submitted=0,auto_retries=auto_retries+1,updated=? WHERE id=?""",
                       (f"Tự chạy lại (lần {job['auto_retries'] + 1}/{limit}): {note}"[:300], time.time(), job_id))
        self.plan_waiting()
        return True

    UNSENT_MARKER = "Muse không hiển thị đầy đủ prompt trong ô nhập. Chưa gửi yêu cầu."

    def repair_unsent_marker(self):
        """Sửa một lần lỗi bản 1.1.403–1.1.405: prompt có phần đầu SCENE / Duration bị tool tưởng là gõ thiếu nên KHÔNG gửi,
        3 lần như vậy thì tài khoản bị tạm dừng («Cần kiểm tra»). Đưa các prompt chưa gửi đó về Chờ và mở lại tài khoản
        bị tạm dừng chỉ vì lỗi này (phiên Muse vẫn còn; nếu phiên thật sự hết thì lần chạy tới tự báo đăng nhập)."""
        if self.setting("repair_unsent_marker", False):
            return 0
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            paused = [r["id"] for r in db.execute(
                "SELECT id FROM accounts WHERE state='attention' AND detail LIKE '3 tác vụ liền bị lỗi%'").fetchall()]
            for account_id in paused:
                errors = [r["error"] for r in db.execute("""SELECT error FROM jobs WHERE account_id=? AND status IN ('done','error')
                                                            ORDER BY updated DESC LIMIT 3""", (account_id,)).fetchall()]
                if errors and all(e == self.UNSENT_MARKER for e in errors):
                    db.execute("UPDATE accounts SET state='ready',detail='' WHERE id=?", (account_id,))
            jobs = db.execute("""UPDATE jobs SET status='waiting',phase='Đợi tài khoản',progress=0,error='',account_id=NULL,
                                 updated=? WHERE status='error' AND submitted=0 AND error=?""",
                              (time.time(), self.UNSENT_MARKER)).rowcount
        self.save_setting("repair_unsent_marker", True)
        if jobs:
            self.plan_waiting()
        return jobs

    def failing_streak(self, account_id, count=3):
        """True nếu `count` tác vụ gần nhất của tài khoản đều lỗi (tài khoản có vấn đề: tạm dừng, chia prompt cho tài khoản khác)."""
        with self.connect() as db:
            rows = db.execute("""SELECT status FROM jobs WHERE account_id=? AND status IN ('done','error')
                                 ORDER BY updated DESC LIMIT ?""", (account_id, count)).fetchall()
        return len(rows) == count and all(r["status"] == "error" for r in rows)

    def has_waiting(self):
        with self.connect() as db:
            return db.execute("SELECT 1 FROM jobs WHERE status='waiting' LIMIT 1").fetchone() is not None

    def failover_to_other_account(self, job_id, failed_account_id, note, account_state="ready", refund=True):
        """Muse lỗi không tạo được video ở `failed_account_id`: nếu còn tài khoản khác chạy được (kể cả đang bận —
        tác vụ sẽ xếp hàng chờ tài khoản đó), KHÔNG đánh lỗi mà chuyển prompt sang tài khoản đó và ghi lại tài khoản
        vừa lỗi vào `failed_accounts` để không xoay vòng lại. Trả về False nếu không còn tài khoản nào chạy được
        (để bộ chạy đánh lỗi như yêu cầu)."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            job = db.execute("SELECT * FROM jobs WHERE id=? AND status='running'", (job_id,)).fetchone()
            if not job:
                return False
            tried = self._failed_accounts(job["failed_accounts"])
            if failed_account_id and failed_account_id not in tried:
                tried.append(failed_account_id)
            tried_set = set(tried)
            accounts = [dict(row) for row in db.execute(
                """SELECT id,budget,rowid FROM accounts
                   WHERE enabled=1 AND video_blocked=0 AND proxy_mode NOT IN ('standby','briefing') AND state IN ('new','ready','busy','checking')
                   ORDER BY rowid""")]
            candidates = [acc for acc in accounts
                          if acc["id"] not in tried_set and acc["budget"] + 0.000001 >= job["cost"]]
            if not candidates:
                return False
            candidate_ids = {acc["id"] for acc in candidates}
            counts = {acc_id: 0 for acc_id in candidate_ids}
            budgets = {acc["id"]: acc["budget"] for acc in candidates}
            for row in db.execute(
                    """SELECT account_id,COUNT(*) AS count FROM jobs
                       WHERE status='running' AND account_id IS NOT NULL GROUP BY account_id"""):
                if row["account_id"] in counts:
                    counts[row["account_id"]] += row["count"]
            for row in db.execute(
                    """SELECT assigned_account_id,cost FROM jobs
                       WHERE status='waiting' AND assigned_account_id IS NOT NULL"""):
                acc_id = row["assigned_account_id"]
                if acc_id in counts:
                    counts[acc_id] += 1
                    budgets[acc_id] -= row["cost"]
            preferred = [acc for acc in candidates if budgets[acc["id"]] + 0.000001 >= job["cost"]]
            target = min(preferred or candidates, key=lambda item: (counts[item["id"]], item["rowid"]))
            if refund and failed_account_id:
                db.execute("UPDATE accounts SET budget=budget+? WHERE id=?", (job["cost"], failed_account_id))
            if failed_account_id:
                next_state = account_after(db, failed_account_id, account_state, job_id)
                if next_state == "attention":
                    db.execute("UPDATE accounts SET state='attention',detail=? WHERE id=?",
                               (str(note or "")[:300], failed_account_id))
                    db.execute("UPDATE jobs SET assigned_account_id=NULL,assigned_manual=0 WHERE status='waiting' AND assigned_account_id=?",
                               (failed_account_id,))
                elif next_state == "limited":
                    db.execute("UPDATE accounts SET state='limited' WHERE id=?", (failed_account_id,))
                elif next_state == "ready":
                    db.execute("UPDATE accounts SET state='ready',detail='' WHERE id=? AND state='busy'",
                               (failed_account_id,))
                else:
                    db.execute("UPDATE accounts SET state=? WHERE id=?", (next_state, failed_account_id))
            reason = str(note or "Muse lỗi không tạo được video").strip()
            phase = f"Đổi sang tài khoản khác chờ chạy: {reason}"[:300]
            db.execute("""UPDATE jobs SET status='waiting',phase=?,progress=0,error='',account_id=NULL,
                          assigned_account_id=?,assigned_manual=0,submitted=0,source_url='',failed_accounts=?,updated=?
                          WHERE id=?""",
                       (phase, target["id"], json.dumps(tried), time.time(), job_id))
        self.plan_waiting()
        return True

    def reassign_blocked(self, job_id, account_id):
        """Muse báo tài khoản không dùng được tạo video ở khu vực của nó: Muse KHÔNG tạo video nên đưa tác vụ về hàng
        đợi cho tài khoản khác (kể cả prompt người dùng đã chọn tài khoản này), trả lại credit dự kiến, chia lại mọi prompt
        đang chờ của tài khoản này. Không còn tài khoản nào dùng được thì trả về False (tác vụ báo lỗi như cũ)."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE accounts SET video_blocked=1 WHERE id=?", (account_id,))
            db.execute("UPDATE jobs SET assigned_account_id=NULL,assigned_manual=0 WHERE status='waiting' AND assigned_account_id=?",
                       (account_id,))
            job = db.execute("SELECT * FROM jobs WHERE id=? AND status='running'", (job_id,)).fetchone()
            if not job:
                return False
            tried = self._failed_accounts(job["failed_accounts"])
            if account_id not in tried:
                tried.append(account_id)
            others = db.execute(
                """SELECT id FROM accounts WHERE id!=? AND enabled=1 AND video_blocked=0 AND proxy_mode NOT IN ('standby','briefing')
                   AND state IN ('new','ready','busy','checking') AND budget+0.000001>=? ORDER BY rowid""",
                (account_id, job["cost"])).fetchall()
            other = next((row for row in others if row["id"] not in set(tried)), None)
            if not other:
                return False
            state = account_after(db, account_id, "ready", job_id)
            db.execute("UPDATE accounts SET budget=budget+?,state=?,detail=? WHERE id=?",
                       (job["cost"], state, "Muse chặn tạo video ở khu vực của tài khoản này; đã chuyển prompt sang tài khoản khác.",
                        account_id))
            db.execute("""UPDATE jobs SET status='waiting',phase=?,progress=0,error='',account_id=NULL,assigned_account_id=?,
                          assigned_manual=0,submitted=0,source_url='',failed_accounts=?,updated=? WHERE id=?""",
                       ("Tài khoản trước bị Muse chặn tạo video ở khu vực; chuyển sang tài khoản khác",
                        other["id"], json.dumps(tried), time.time(), job_id))
        self.plan_waiting()
        return True

    def set_video_blocked(self, account_id, blocked=True):
        with self.connect() as db:
            db.execute("UPDATE accounts SET video_blocked=? WHERE id=?", (int(bool(blocked)), account_id))

    def set_source(self, job_id, url):
        """Địa chỉ cuộc trò chuyện Muse của tác vụ (để lấy video về sau mà không gửi lại prompt)."""
        if str(url or "").startswith("https://"):
            with self.connect() as db:
                db.execute("UPDATE jobs SET source_url=? WHERE id=?", (str(url)[:1000], job_id))

    def begin_fetch(self, job_id, limit):
        """Bắt đầu lấy video của tác vụ ĐÃ GỬI bị báo lỗi (Muse làm xong muộn). Không gửi lại prompt."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            job = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not job or job["status"] != "error" or not job["submitted"] or not str(job["source_url"]).startswith("https://"):
                raise ValueError("Chỉ lấy video cho tác vụ đã gửi lên Muse và còn liên kết cuộc trò chuyện.")
            account = db.execute("SELECT * FROM accounts WHERE id=?", (job["account_id"],)).fetchone()
            if not account:
                raise ValueError("Tài khoản Muse đã gửi tác vụ này không còn trong tool.")
            if account["state"] not in ("new", "ready", "attention"):
                raise ValueError("Tài khoản Muse của tác vụ này đang bận. Đợi tài khoản rảnh rồi bấm lại.")
            if db.execute("SELECT count(*) FROM accounts WHERE state IN ('busy','authenticating','reviewing')").fetchone()[0] >= limit:
                raise ValueError("Đã đủ số luồng đang chạy. Đợi một luồng xong rồi bấm lại.")
            db.execute("UPDATE jobs SET status='running',phase='Lấy video Muse đã tạo',error='',updated=? WHERE id=?",
                       (time.time(), job_id))
            db.execute("UPDATE accounts SET state='busy',detail='Đang lấy video đã tạo' WHERE id=?", (account["id"],))
            result = dict(job)
            result["status"] = "running"
            return result, dict(account)

    def requeue_unsent(self, job_id, note, account_state="ready", count=True):
        """Lỗi Chrome/trang Muse TRƯỚC khi gửi (submitted=0, Muse chưa nhận prompt): tự đưa tác vụ về hàng đợi, cho tài
        khoản khác nhận, tối đa AUTO_RETRIES lần. Trả về True nếu đã đưa lại; False nếu đã gửi hoặc hết lượt."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            job = db.execute("SELECT * FROM jobs WHERE id=? AND status='running'", (job_id,)).fetchone()
            if not job or job["submitted"] or (count and job["auto_retries"] >= self.AUTO_RETRIES):
                return False
            db.execute("UPDATE accounts SET budget=budget+?,state=?,detail=? WHERE id=?",
                       (job["cost"], account_after(db, job["account_id"], account_state, job_id), note, job["account_id"]))
            assigned = job["assigned_account_id"] if job["assigned_manual"] else None
            db.execute("""UPDATE jobs SET status='waiting',phase=?,progress=0,error='',account_id=NULL,
                          assigned_account_id=?,auto_retries=auto_retries+?,updated=? WHERE id=?""",
                       (f"Tự chạy lại (lần {job['auto_retries'] + 1}): {note}"[:300] if count else note[:300], assigned,
                        int(count), time.time(), job_id))
            return True

    def retry(self, job_id):
        with self.connect() as db:
            cursor = db.execute("""UPDATE jobs SET status='waiting',phase='Đợi tài khoản',progress=0,error='',account_id=NULL,
                                   assigned_account_id=CASE WHEN assigned_manual=1 THEN assigned_account_id END,
                                   auto_retries=0,failed_accounts='[]',updated=?
                                   WHERE id=? AND status='error' AND submitted=0 AND COALESCE(send_state, 'unsent') != 'uncertain'""",
                                (time.time(), job_id))
            if cursor.rowcount != 1:
                raise ValueError("Chỉ thử lại tác vụ chắc chắn chưa gửi. Tác vụ đã gửi cần kiểm tra trên Muse trước.")
        self.plan_waiting()

    # ---- hậu kỳ: nâng độ phân giải, ghép video --------------------------------------------------------------------
    def post_pending(self):
        """Tác vụ đã tải xong video nhưng chưa qua bước nâng độ phân giải (cả khi app bị tắt giữa chừng)."""
        with self.connect() as db:
            return [row[0] for row in db.execute("""SELECT id FROM jobs WHERE status='done' AND resolution!=''
                    AND post_status IN ('','queued','running') ORDER BY updated""")]

    def batch_stitch(self, batch):
        with self.connect() as db:
            row = db.execute("SELECT stitch FROM batch_options WHERE batch=?", (batch,)).fetchone()
        return bool(row and row["stitch"])

    def job_post_info(self, job_id):
        with self.connect() as db:
            row = db.execute("SELECT id,status,output,aspect,resolution FROM jobs WHERE id=?", (job_id,)).fetchone()
        return dict(row) if row else None

    def set_post(self, job_id, status, upscaled=None):
        with self.connect() as db:
            db.execute("UPDATE jobs SET post_status=?,upscaled_output=COALESCE(?,upscaled_output) WHERE id=?",
                       (status, upscaled, job_id))

    def stitch_candidates(self):
        """Các lượt bật Tự ghép mà tất cả cảnh đã xong (và đã qua nâng độ phân giải) nhưng chưa ghép."""
        with self.connect() as db:
            return [row[0] for row in db.execute("""SELECT b.batch FROM batch_options b WHERE b.stitch=1
                    AND b.stitch_status IN ('','running')
                    AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.batch=b.batch AND (j.status!='done'
                        OR (j.resolution!='' AND j.post_status IN ('','queued','running'))))
                    AND EXISTS (SELECT 1 FROM jobs j WHERE j.batch=b.batch)""")]

    def batch_scenes(self, batch):
        with self.connect() as db:
            return [dict(row) for row in db.execute("""SELECT id,ordinal,status,output,upscaled_output,aspect,resolution,folder
                    FROM jobs WHERE batch=? ORDER BY ordinal""", (batch,))]

    def set_stitch(self, batch, status, output=None, error=""):
        with self.connect() as db:
            db.execute("""UPDATE batch_options SET stitch_status=?,stitch_output=COALESCE(?,stitch_output),stitch_error=?
                          WHERE batch=?""", (status, output, error, batch))

    # ---- Muse Video Network (chế độ tạo video hàng loạt qua mạng đa tác tử) ----------------------------------------
    NETWORK_JOB_FIELDS = frozenset({
        "network_mode", "network_worker", "send_state", "download_url",
        "download_attempts", "download_error", "review_note", "status",
        "phase", "error", "source_url", "submitted", "duration", "output",
        "account_id", "progress",
    })

    def get_job(self, job_id: str) -> dict | None:
        """Trả về bản ghi một tác vụ theo job_id (hoặc None nếu không tồn tại)."""
        with self.connect() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return dict(row) if row else None

    def network_settings(self) -> dict:
        """Đọc cấu hình Muse Network (số tác tử 1..50 mặc định 5; thời lượng hợp lệ mặc định 5 giây)."""
        from .video_tools import MUSE_NETWORK_DURATIONS
        saved = self.setting("muse_network_settings", {})
        if not isinstance(saved, dict):
            saved = {}
        raw_agents = saved.get("agent_count")
        if raw_agents is None or isinstance(raw_agents, bool):
            agent_count = 5
        else:
            try:
                agent_count = max(1, min(50, int(raw_agents)))
            except (TypeError, ValueError):
                agent_count = 5
        raw_dur = saved.get("duration")
        if raw_dur is None or isinstance(raw_dur, bool):
            duration = 5
        else:
            try:
                dur_val = int(raw_dur)
            except (TypeError, ValueError):
                duration = 5
            else:
                duration = dur_val if (dur_val == 0 or dur_val in MUSE_NETWORK_DURATIONS) else 5
        return {"agent_count": agent_count, "duration": duration, "queue_per_worker": bool(saved.get("queue_per_worker", False))}

    def save_network_settings(self, data: dict) -> dict:
        """Kiểm tra và lưu cấu hình Muse Network (agent_count 1..50; duration 0 hoặc 2,3,4,5,6,8,10,30)."""
        from .video_tools import MUSE_NETWORK_DURATIONS
        if not isinstance(data, dict):
            raise ValueError("Cấu hình Muse Network không hợp lệ.")
        current = self.network_settings()
        if "agent_count" in data and data["agent_count"] is not None:
            raw_agents = data["agent_count"]
            if isinstance(raw_agents, bool):
                raise ValueError("Số tác tử Muse Network phải từ 1 đến 50.")
            if isinstance(raw_agents, float):
                if not math.isfinite(raw_agents) or not raw_agents.is_integer():
                    raise ValueError("Số tác tử Muse Network phải là số nguyên từ 1 đến 50.")
                agent_count = int(raw_agents)
            else:
                try:
                    agent_count = int(str(raw_agents).strip())
                except (TypeError, ValueError):
                    raise ValueError("Số tác tử Muse Network phải là số nguyên từ 1 đến 50.") from None
            if not 1 <= agent_count <= 50:
                raise ValueError("Số tác tử Muse Network phải từ 1 đến 50.")
        else:
            agent_count = current["agent_count"]

        if "duration" in data and data["duration"] is not None:
            raw_dur = data["duration"]
            if isinstance(raw_dur, bool):
                raise ValueError("Thời lượng Muse Network phải là 0 hoặc 2, 3, 4, 5, 6, 8, 10, 30 giây.")
            if isinstance(raw_dur, float):
                if not math.isfinite(raw_dur) or not raw_dur.is_integer():
                    raise ValueError("Thời lượng Muse Network phải là 0 hoặc 2, 3, 4, 5, 6, 8, 10, 30 giây.")
                duration = int(raw_dur)
            else:
                raw_str = str(raw_dur).strip()
                if raw_str == "":
                    duration = 0
                else:
                    try:
                        duration = int(raw_str)
                    except (TypeError, ValueError):
                        raise ValueError("Thời lượng Muse Network phải là 0 hoặc 2, 3, 4, 5, 6, 8, 10, 30 giây.") from None
            if duration != 0 and duration not in MUSE_NETWORK_DURATIONS:
                raise ValueError("Thời lượng Muse Network phải là 0 hoặc 2, 3, 4, 5, 6, 8, 10, 30 giây.")
        else:
            duration = current["duration"]

        if "queue_per_worker" in data:
            queue_per_worker = bool(data.get("queue_per_worker"))
        else:
            queue_per_worker = bool(current.get("queue_per_worker", False))
        normalized = {"agent_count": agent_count, "duration": duration, "queue_per_worker": queue_per_worker}
        self.save_setting("muse_network_settings", normalized)
        return normalized

    def network_waiting_jobs(self, limit: int, job_ids: list[str] | None = None) -> list[dict]:
        """Lấy tối đa `limit` tác vụ đang chờ an toàn (không lấy tác vụ send_state='uncertain') cho Muse Network.
        Khi không chỉ định `job_ids`, chỉ chọn từ batch cũ nhất có cảnh đang chờ hợp lệ để tránh trùng `ordinal`."""
        try:
            cap = max(0, int(limit or 0))
        except (TypeError, ValueError):
            cap = 0
        if cap == 0:
            return []
        with self.connect() as db:
            if job_ids:
                clean_ids = list(dict.fromkeys(
                    str(jid).strip() for jid in job_ids if isinstance(jid, str) and jid.strip()
                ))
                if not clean_ids:
                    return []
                marks = ",".join("?" * len(clean_ids))
                rows = db.execute(
                    f"""SELECT * FROM jobs
                        WHERE status='waiting' AND COALESCE(send_state, 'unsent') != 'uncertain'
                          AND id IN ({marks})
                        ORDER BY ordinal ASC, created ASC
                        LIMIT ?""",
                    (*clean_ids, cap),
                ).fetchall()
            else:
                batch_row = db.execute(
                    """SELECT j.batch FROM jobs j
                       WHERE j.status='waiting' AND COALESCE(j.send_state, 'unsent') != 'uncertain'
                       GROUP BY j.batch
                       ORDER BY (SELECT MIN(x.created) FROM jobs x WHERE x.batch=j.batch) ASC, MIN(j.rowid) ASC
                       LIMIT 1"""
                ).fetchone()
                if not batch_row:
                    return []
                rows = db.execute(
                    """SELECT * FROM jobs
                       WHERE batch=? AND status='waiting' AND COALESCE(send_state, 'unsent') != 'uncertain'
                       ORDER BY ordinal ASC, created ASC
                       LIMIT ?""",
                    (batch_row["batch"], cap),
                ).fetchall()
        return [dict(row) for row in rows]

    def set_job_network_fields(self, job_id: str, **fields) -> dict | None:
        """Cập nhật an toàn các trường được phép của tác vụ Muse Network và thời gian updated."""
        updates = {}
        for key, value in fields.items():
            if key not in self.NETWORK_JOB_FIELDS:
                continue
            if key in ("network_mode", "submitted"):
                updates[key] = int(bool(value))
            elif key == "download_attempts":
                updates[key] = max(0, int(value or 0))
            elif key == "progress":
                updates[key] = max(0, min(100, int(value or 0)))
            elif key in ("download_url", "source_url"):
                updates[key] = str(value or "")[:2000]
            elif key in ("output", "account_id"):
                updates[key] = None if value is None else str(value)
            elif key == "duration":
                updates[key] = 0 if value is None else value
            else:
                updates[key] = str(value or "")[:2000]
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if updates:
                assignments = ", ".join(f"{col}=?" for col in updates)
                params = [*updates.values(), time.time(), job_id]
                db.execute(f"UPDATE jobs SET {assignments}, updated=? WHERE id=?", params)
            row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return dict(row) if row else None

    def missing_network_video_downloads(self) -> list[dict]:
        """Các tác vụ Muse Network có link tải nhưng lỗi tải, đang tải dở, hoặc báo Xong nhưng file thiếu/hỏng."""
        from .muse_network import verify_media_file
        with self.connect() as db:
            rows = [
                dict(row)
                for row in db.execute(
                    """SELECT * FROM jobs
                       WHERE network_mode=1
                         AND (COALESCE(download_url, '') != '' OR COALESCE(source_url, '') LIKE 'https://%')
                         AND status IN ('download_failed', 'downloading', 'done')
                       ORDER BY ordinal ASC, created ASC"""
                ).fetchall()
            ]
        missing: list[dict] = []
        for job in rows:
            if job["status"] in ("download_failed", "downloading"):
                missing.append(job)
                continue
            output = str(job.get("output") or "").strip()
            if not output or not Path(output).is_file():
                missing.append(job)
                continue
            if not verify_media_file(output, "video")[0]:
                missing.append(job)
        return missing

    def snapshot(self):
        import datetime
        today_start = datetime.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        with self.connect() as db:
            accounts = [dict(r) for r in db.execute(
                """SELECT a.id,a.email,a.enabled,a.budget,a.state,a.detail,a.health,a.last_checked,a.last_error,a.video_blocked,a.threads,a.chat_mode,a.limited_until,a.proxy_mode,a.proxy_profile_id,a.proxy_endpoint,a.quota_info,a.quota_reply,a.quota_at,
                   (SELECT count(*) FROM jobs j WHERE j.status='running' AND j.account_id=a.id) AS jobs_running,
                   (SELECT count(*) FROM jobs j WHERE j.status='waiting' AND j.assigned_account_id=a.id) AS jobs_assigned,
                   (SELECT count(*) FROM jobs j WHERE j.status='done' AND j.account_id=a.id) AS jobs_completed,
                   (SELECT count(*) FROM jobs j WHERE j.status='done' AND j.account_id=a.id AND j.updated>=?) AS jobs_today,
                   (SELECT count(*) FROM jobs j WHERE j.status='error' AND j.account_id=a.id) AS jobs_failed
                   FROM accounts a ORDER BY a.rowid""", (today_start,))]
            from .muse_capacity import analyze
            analyze(db, accounts)   # số video/ngày ước lượng + tải video còn chạy không (chỉ đọc dữ liệu trên máy)
            jobs = []
            for row in db.execute("SELECT * FROM jobs ORDER BY created DESC,rowid DESC LIMIT 2000"):
                job = dict(row)
                tokens = json.loads(job.pop("images") or "[]")
                job["image_count"] = len(tokens)
                job["image_tokens"] = tokens[:4]  # ảnh tham chiếu đầu tiên cho thẻ hàng đợi (xem đủ ở Prompt Studio)
                job["name"] = f"Prompt {job['ordinal'] + 1}"
                jobs.append(job)
            batches = [dict(row) for row in db.execute("""SELECT b.*,
                (SELECT count(*) FROM jobs j WHERE j.batch=b.batch) AS scenes,
                (SELECT count(*) FROM jobs j WHERE j.batch=b.batch AND j.status='done') AS done,
                (SELECT count(*) FROM jobs j WHERE j.batch=b.batch AND j.status='error') AS failed
                FROM batch_options b WHERE b.stitch=1 ORDER BY b.created DESC LIMIT 20""")]
            totals = {s: 0 for s in ("waiting", "running", "done", "error", "needs_review", "download_failed")}
            totals.update({r[0]: r[1] for r in db.execute("SELECT status,count(*) FROM jobs GROUP BY status")})
            result = {"accounts": accounts, "jobs": jobs, "totals": totals, "batches": batches,
                      "assign_hint": self.assign_hint(db) if totals["waiting"] else ""}
        needs, blocked = self.character_needs() if totals["waiting"] else ([], {})
        result["character_needs"] = needs
        with self.connect() as db:
            result["project_queue"] = self.project_queue(db, blocked)
        result["project_sequential"] = self.sequential()
        result["character_guard"] = self.setting("character_guard", True) is not False
        result["rotation"] = self.rotation_summary(accounts)
        return result

    @staticmethod
    def assign_hint(db):
        """Vì sao prompt đang chờ chưa có tài khoản (hiện trên hàng đợi)."""
        if not db.execute("SELECT 1 FROM jobs WHERE status='waiting' AND assigned_account_id IS NULL LIMIT 1").fetchone():
            return ""
        enabled = [dict(r) for r in db.execute("SELECT state,budget,video_blocked FROM accounts WHERE enabled=1")]
        if not enabled:
            return "Chưa có tài khoản Muse nào đang bật. Thêm hoặc bật tài khoản trong Tài khoản Muse."
        if all(a["video_blocked"] for a in enabled):
            return "Các tài khoản đang bật đều bị Muse chặn tạo video ở khu vực của tài khoản. Thêm tài khoản tạo được video."
        enabled = [a for a in enabled if not a["video_blocked"]]
        usable = [a for a in enabled if a["state"] in ("new", "ready", "busy", "checking")]
        if not usable:
            return "Các tài khoản Muse đều đang tạm dừng / cần đăng nhập lại. Mở Tài khoản Muse → Đăng nhập."
        cheapest = db.execute("SELECT MIN(cost) FROM jobs WHERE status='waiting'").fetchone()[0] or 0
        if all(a["budget"] + 0.000001 < cheapest for a in usable):
            return "Các tài khoản đã hết số lượt video đã đặt. Tăng số lượt trong Tài khoản Muse."
        return ""

    SUPPORT_DEFAULT = {"message": "Mời cafe Reelix", "phone": "0983105651", "qr": None}

    def support_bar(self):
        """Thanh hỗ trợ trên cùng: lời nhắn, số điện thoại hỗ trợ và ảnh QR (người dùng tự tải lên; trống = chưa có)."""
        saved = self.setting("support_bar", {}) or {}
        bar = {**self.SUPPORT_DEFAULT, **{k: v for k, v in saved.items() if k in self.SUPPORT_DEFAULT}}
        if bar["qr"] and not self.image_file(bar["qr"]):
            bar["qr"] = None  # ảnh QR đã bị xóa khỏi thư viện
        return bar

    def save_support_bar(self, message, phone, qr):
        message = re.sub(r"\s+", " ", str(message or "")).strip()[:120]
        phone = str(phone or "").strip()
        if not re.fullmatch(r"\+?[0-9][0-9 .]{5,19}", phone):
            raise ValueError("Số điện thoại hỗ trợ không hợp lệ.")
        if qr is not None and (not isinstance(qr, str) or not re.fullmatch(r"[a-f0-9]{32}", qr) or not self.image_file(qr)):
            raise ValueError("Ảnh QR không còn trong thư viện. Tải lại ảnh QR.")
        self.save_setting("support_bar", {"message": message or self.SUPPORT_DEFAULT["message"], "phone": phone, "qr": qr})
        return self.support_bar()

    def community(self):
        """Trang Cộng đồng: nhóm (Zalo, Facebook…) và video demo do người dùng tự thêm."""
        saved = self.setting("community", {}) or {}
        return {"groups": list(saved.get("groups") or []), "videos": list(saved.get("videos") or [])}

    def save_community(self, groups, videos):
        def clean(items, label):
            if not isinstance(items, list) or len(items) > 50:
                raise ValueError(f"Tối đa 50 {label}.")
            result = []
            for item in items:
                if not isinstance(item, dict):
                    raise ValueError(f"{label.capitalize()} không hợp lệ.")
                name = re.sub(r"\s+", " ", str(item.get("name") or "")).strip()[:80]
                url = str(item.get("url") or "").strip()
                if not name:
                    raise ValueError(f"Nhập tên cho {label}.")
                parsed = urlparse(url)
                if parsed.scheme != "https" or not parsed.hostname or len(url) > 500 or any(c in url for c in " <>\"'"):
                    raise ValueError(f"Link của \"{name}\" phải bắt đầu bằng https:// (ví dụ https://zalo.me/g/...).")
                result.append({"name": name, "url": url})
            return result
        data = {"groups": clean(groups, "nhóm"), "videos": clean(videos, "video")}
        self.save_setting("community", data)
        return data

    def community_link(self, url):
        """Chỉ mở link đã lưu trong trang Cộng đồng."""
        data = self.community()
        return any(item["url"] == url for item in data["groups"] + data["videos"])

    def setting(self, key, default=None):
        with self.connect() as db:
            row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
            return json.loads(row[0]) if row else default

    def save_setting(self, key, value):
        with self.connect() as db:
            db.execute("INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, json.dumps(value)))
