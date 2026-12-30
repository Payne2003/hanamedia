"""Hỏi Muse hạn mức của từng tài khoản (token còn lại, số video còn được tạo hôm nay) rồi ghi vào bảng tài khoản.

App không đọc được số dư từ giao diện Muse, nên hỏi thẳng trong khung chat bằng một câu cố định (cùng cơ chế gửi tin chữ
của Huấn luyện Muse: chỉ gửi chữ, không tạo video/ảnh, không gửi lại khi chưa chắc đã gửi). Muse là AI trò chuyện: con số
nó báo là "Muse tự báo", có thể sai — bảng luôn ghi rõ nguồn và giờ hỏi để người dùng đối chiếu với giao diện Muse.
"""
import json
import re
import time

QUESTION = (
    "Mình cần kiểm tra hạn mức của tài khoản này. Chỉ trả lời đúng MỘT dòng theo mẫu dưới đây, không giải thích thêm:\n"
    "TOKEN_CON=<số>; TOKEN_TONG=<số>; VIDEO_CON_HOM_NAY=<số>; MO_LAI=<giờ hoặc ngày mở lại>\n"
    "Mục nào không biết chắc thì ghi khong_ro, đừng đoán."
)
KEYS = {"TOKEN_CON": "tokens_left", "TOKEN_TONG": "tokens_total", "VIDEO_CON_HOM_NAY": "videos_left", "MO_LAI": "reopen"}
UNKNOWN = {"", "khong_ro", "không_rõ", "không rõ", "khong ro", "unknown", "n/a", "-", "?"}
DEFAULT_EVERY_HOURS = 6


def _number(text):
    s = str(text or "").strip().lower().replace(" ", "")
    mult = 1
    for suffix, m in (("tỷ", 10 ** 9), ("ty", 10 ** 9), ("triệu", 10 ** 6), ("tr", 10 ** 6), ("m", 10 ** 6), ("k", 10 ** 3), ("nghìn", 10 ** 3)):
        if s.endswith(suffix):
            s, mult = s[: -len(suffix)], m
            break
    s = re.sub(r"(?<=\d)[.,](?=\d{3}(\D|$))", "", s)  # 1.000.000 / 1,000,000 → 1000000
    s = s.replace(",", ".")
    try:
        return int(float(s) * mult)
    except (ValueError, OverflowError):
        return None


def parse_reply(text):
    """Câu trả lời của Muse → {tokens_left, tokens_total, videos_left, reopen} (chỉ mục đọc được). {} nếu không đọc được gì."""
    out = {}
    for key, value in re.findall(r"([A-Z_]+)\s*=\s*([^;\n]+)", str(text or "")):
        name = KEYS.get(key.strip())
        value = value.strip().strip("<>[]").rstrip(".").strip()
        if not name or value.lower() in UNKNOWN:
            continue
        if name == "reopen":
            out[name] = value[:60]
        else:
            n = _number(value)
            if n is not None and n >= 0:
                out[name] = n
    return out


def summary(info):
    """Chữ gọn cho ô bảng: 'Token 900.000/1.000.000 (90%) · còn 25 video'."""
    parts = []
    left, total = info.get("tokens_left"), info.get("tokens_total")
    fmt = lambda n: f"{n:,}".replace(",", ".")
    if left is not None and total:
        parts.append(f"Token {fmt(left)}/{fmt(total)} ({min(100, round(left * 100 / total))}%)")
    elif left is not None:
        parts.append(f"Token còn {fmt(left)}")
    if info.get("videos_left") is not None:
        parts.append(f"còn {info['videos_left']} video")
    if info.get("reopen"):
        parts.append(f"mở lại {info['reopen']}")
    return " · ".join(parts)


def record(store, account_id, reply):
    info = parse_reply(reply)
    with store.connect() as db:
        db.execute("UPDATE accounts SET quota_info=?,quota_reply=?,quota_at=? WHERE id=?",
                   (json.dumps(info, ensure_ascii=False), str(reply or "")[:600], time.time(), account_id))
    return info


def is_quota_run(text):
    return str(text or "").strip() == QUESTION.strip()


def _pending_ids(db):
    return {r[0] for r in db.execute(
        """SELECT r.account_id FROM muse_training_runs r JOIN muse_training t ON t.id=r.training_id
           WHERE t.text=? AND r.status IN ('waiting','running')""", (QUESTION,))}


def ask(store, account_ids):
    """Xếp hàng hỏi hạn mức cho các tài khoản (bỏ qua tài khoản đang có câu hỏi chờ). → số tài khoản đã xếp hàng."""
    with store.connect() as db:
        pending = _pending_ids(db)
    ids = [i for i in dict.fromkeys(account_ids) if i not in pending]
    if not ids:
        return 0
    return store.training.start(QUESTION, ids)["accounts"]


def enqueue_due(store, every_hours=None):
    """Tự hỏi: tài khoản đang bật, LIVE, rảnh, lần hỏi gần nhất đã quá hạn. Chỉ khi hàng đợi video trống (không giành tài khoản)."""
    if store.setting("auto_quota", True) is False:
        return 0
    hours = every_hours if every_hours is not None else store.setting("auto_quota_hours", DEFAULT_EVERY_HOURS)
    try:
        hours = max(1.0, float(hours))
    except (TypeError, ValueError):
        hours = float(DEFAULT_EVERY_HOURS)
    cutoff = time.time() - hours * 3600
    with store.connect() as db:
        if db.execute("SELECT 1 FROM jobs WHERE status IN ('waiting','running') LIMIT 1").fetchone():
            return 0
        ids = [r[0] for r in db.execute(
            """SELECT id FROM accounts WHERE enabled=1 AND video_blocked=0 AND health='LIVE' AND state IN ('new','ready')
               AND quota_at<? AND id NOT IN (SELECT r.account_id FROM muse_training_runs r JOIN muse_training t ON t.id=r.training_id
                                            WHERE t.text=? AND r.updated>=?)
               ORDER BY quota_at, rowid""", (cutoff, QUESTION, cutoff))]  # hỏi lỗi / chưa rõ: đợi đủ chu kỳ, không hỏi dồn dập
    return ask(store, ids)
