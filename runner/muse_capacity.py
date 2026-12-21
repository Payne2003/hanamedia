"""Ước lượng số video một tài khoản Muse tạo được mỗi ngày và kiểm tra tải video có còn chạy không — từ dữ liệu thật.

Muse không có API báo hạn mức, câu "Muse tự báo" (muse_quota) có thể sai, và có lúc Muse báo hết hạn mức nhưng vẫn tạo
được video. Vì vậy module này chỉ dựa vào những gì app đã quan sát được trên máy:

1. Mỗi lần Muse báo hết hạn mức, ghi một "mốc chạm hạn mức" (account_quota_events).
2. Số video/ngày của một ngày chạm hạn mức = số video THẬT SỰ tải xong trong cả ngày đó (tính lại lúc phân tích), nên nếu
   sau khi báo hết Muse vẫn tạo tiếp thì con số tự lớn lên — hạn mức "mềm" không làm ước lượng bị thấp.
3. Ước lượng = trung vị các ngày chạm hạn mức trong 30 ngày (chống ngày lệch); chưa từng chạm thì chỉ biết cận dưới
   "≥ N" (N = ngày nhiều nhất 14 ngày qua). Độ tin cậy theo số ngày chạm hạn mức và độ lệch giữa các ngày.
4. Còn lại hôm nay = ước lượng − đã tạo hôm nay; nếu Muse tự báo "còn X video" trong 12 giờ qua thì lấy số nhỏ hơn.
5. Tải video (kiểm tra sống): xét 10 lượt gần nhất (48 giờ) của tài khoản: lượt xong phải có tệp thật trên đĩa (>0 byte);
   lượt lỗi tải là lỗi có chữ "tải"/"download". Hai lượt gần nhất đều hỏng → KHÔNG TẢI ĐƯỢC; lượt gần nhất tốt và tỉ lệ
   ≥ 80% → TẢI ĐƯỢC; còn lại → CHẬP CHỜN; không có lượt nào → CHƯA RÕ.

6. Theo tuần (Muse có thể giới hạn theo tuần, vd chỉ ~15 video/tuần): đếm video tải xong trong 7 ngày gần nhất;
   mỗi mốc chạm hạn mức cho một mẫu = số video trong 7 ngày tính tới mốc đó; ước lượng/tuần = trung vị các mẫu.
   Chưa chạm hạn mức thì chỉ biết cận dưới "≥ N/tuần".

Không gửi gì lên Muse, không tốn lượt tạo.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import statistics
import time

SCHEMA = """CREATE TABLE IF NOT EXISTS account_quota_events (
    account_id TEXT NOT NULL, at REAL NOT NULL, note TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS account_quota_events_acc ON account_quota_events(account_id, at);"""

HISTORY_DAYS = 30
LOWER_BOUND_DAYS = 14
DOWNLOAD_WINDOW = 48 * 3600
DOWNLOAD_SAMPLE = 10
REPORT_FRESH = 12 * 3600
DOWNLOAD_ERROR = re.compile(r"t[ảa]i\b|download|tệp|file", re.IGNORECASE)


def ensure(db):
    db.executescript(SCHEMA)


def record_limit(db, account_id, note="", now=None):
    """Ghi một mốc chạm hạn mức (gọi trong mark_limited). Hai mốc cách nhau < 10 phút coi là một."""
    ensure(db)
    now = now or time.time()
    last = db.execute("SELECT max(at) FROM account_quota_events WHERE account_id=?", (account_id,)).fetchone()[0]
    if last and now - float(last) < 600:
        return False
    db.execute("INSERT INTO account_quota_events (account_id,at,note) VALUES (?,?,?)", (account_id, now, str(note)[:200]))
    return True


def _day(ts):
    return _dt.datetime.fromtimestamp(float(ts)).date()


def _day_start(day):
    return _dt.datetime.combine(day, _dt.time()).timestamp()


def estimate(done_times, limit_times, now=None):
    """done_times: thời điểm các video tải xong; limit_times: các mốc chạm hạn mức. Trả dict ước lượng/ngày."""
    now = now or time.time()
    today = _day(now)
    per_day = {}
    for t in done_times:
        d = _day(t)
        per_day[d] = per_day.get(d, 0) + 1
    hit_days = sorted({_day(t) for t in limit_times if now - float(t) <= HISTORY_DAYS * 86400})
    samples = [per_day.get(d, 0) for d in hit_days if per_day.get(d, 0) > 0 and d != today]
    # hôm nay đã chạm hạn mức thì cũng là một mẫu (số đã tạo hôm nay là tối thiểu của hôm nay)
    if today in hit_days and per_day.get(today, 0) > 0:
        samples.append(per_day[today])
    made_today = per_day.get(today, 0)
    recent = [n for d, n in per_day.items() if (today - d).days < LOWER_BOUND_DAYS]
    if samples:
        est = int(round(statistics.median(samples)))
        spread = (max(samples) - min(samples)) / max(1, est)
        confidence = "cao" if len(samples) >= 3 and spread <= 0.3 else "vừa" if len(samples) >= 2 else "thấp"
        return {"per_day": est, "exact": True, "samples": len(samples), "confidence": confidence,
                "min": min(samples), "max": max(samples), "today": made_today,
                "left_today": max(0, est - made_today), "hit_today": today in hit_days}
    best = max(recent) if recent else 0
    return {"per_day": best, "exact": False, "samples": 0, "confidence": "chưa đủ dữ liệu", "min": best, "max": best,
            "today": made_today, "left_today": None, "hit_today": False}


WEEK = 7 * 86400


def weekly(done_times, limit_times, now=None):
    """Số video 7 ngày gần nhất và ước lượng số video/tuần từ các mốc chạm hạn mức."""
    now = now or time.time()
    done = sorted(float(t) for t in done_times)
    week_done = sum(1 for t in done if now - t <= WEEK)
    hits = sorted(float(t) for t in limit_times if now - float(t) <= HISTORY_DAYS * 86400)
    # gộp mốc cách nhau < 1 ngày (một lần hết hạn mức báo nhiều lần) — lấy mốc cuối của mỗi cụm
    groups = []
    for t in hits:
        if groups and t - groups[-1] < 86400:
            groups[-1] = t
        else:
            groups.append(t)
    samples = [n for n in (sum(1 for d in done if h - WEEK < d <= h + 3600) for h in groups) if n > 0]
    if samples:
        est = int(round(statistics.median(samples)))
        return {"week_done": week_done, "per_week": est, "week_exact": True, "week_samples": len(samples),
                "week_left": max(0, est - week_done), "week_hits": sum(1 for h in groups if now - h <= WEEK)}
    return {"week_done": week_done, "per_week": week_done, "week_exact": False, "week_samples": 0,
            "week_left": None, "week_hits": 0}


def download_health(attempts, now=None, exists=os.path.isfile, size=os.path.getsize):
    """attempts: [(thời điểm, 'done'|'error', output, error)] mới nhất trước. Trả {status, ok, total, last}."""
    now = now or time.time()
    checks = []
    for at, status, output, error in attempts:
        if now - float(at or 0) > DOWNLOAD_WINDOW:
            break
        if status == "done":
            ok = False
            try:
                ok = bool(output) and exists(output) and size(output) > 0
            except OSError:
                ok = False
            checks.append((ok, at, "" if ok else "Video báo xong nhưng không thấy tệp trên máy"))
        elif status == "error" and DOWNLOAD_ERROR.search(str(error or "")):
            checks.append((False, at, str(error)[:160]))
        if len(checks) >= DOWNLOAD_SAMPLE:
            break
    if not checks:
        return {"status": "unknown", "label": "Chưa rõ", "ok": 0, "total": 0, "last": None, "reason": "Chưa có lượt tải gần đây"}
    ok = sum(1 for c in checks if c[0])
    total = len(checks)
    if len(checks) >= 2 and not checks[0][0] and not checks[1][0]:
        status, label = "fail", "Không tải được"
    elif checks[0][0] and ok / total >= 0.8:
        status, label = "ok", "Tải được"
    elif not checks[0][0] and total == 1:
        status, label = "fail", "Không tải được"
    else:
        status, label = "flaky", "Chập chờn"
    reason = next((c[2] for c in checks if not c[0] and c[2]), "")
    return {"status": status, "label": label, "ok": ok, "total": total, "last": checks[0][1], "reason": reason}


def _reported_left(account, now):
    try:
        info = json.loads(account.get("quota_info") or "{}")
    except (TypeError, ValueError):
        return None
    at = float(account.get("quota_at") or 0)
    if info.get("videos_left") is None or now - at > REPORT_FRESH:
        return None
    return int(info["videos_left"])


def analyze(db, accounts, now=None):
    """Gắn account['capacity'] và account['download'] cho từng tài khoản trong danh sách (đọc từ db)."""
    ensure(db)
    now = now or time.time()
    since = now - (HISTORY_DAYS + 1) * 86400
    for a in accounts:
        aid = a.get("id")
        done = [r[0] for r in db.execute(
            "SELECT updated FROM jobs WHERE account_id=? AND status='done' AND updated>=?", (aid, since))]
        hits = [r[0] for r in db.execute(
            "SELECT at FROM account_quota_events WHERE account_id=? AND at>=?", (aid, since))]
        cap = estimate(done, hits, now)
        cap.update(weekly(done, hits, now))
        reported = _reported_left(a, now)
        if reported is not None:
            cap["reported_left"] = reported
            cap["left_today"] = reported if cap["left_today"] is None else min(cap["left_today"], reported)
        # Muse báo hết hạn mức nhưng sau đó vẫn tạo xong video → hạn mức mềm
        last_hit = max(hits) if hits else 0
        cap["after_limit"] = sum(1 for t in done if last_hit and t > last_hit) if last_hit else 0
        a["capacity"] = cap
        attempts = db.execute(
            """SELECT updated,status,output,error FROM jobs WHERE account_id=? AND status IN ('done','error') AND updated>=?
               ORDER BY updated DESC LIMIT 40""", (aid, now - DOWNLOAD_WINDOW)).fetchall()
        a["download"] = download_health([tuple(r) for r in attempts], now)
    return accounts


def capacity_text(cap):
    """Chữ gọn cho bảng: '~25/ngày · còn 7' hoặc '≥12/ngày (chưa chạm hạn mức)'."""
    if not cap:
        return ""
    if cap.get("exact"):
        text = f"~{cap['per_day']}/ngày"
        if cap.get("left_today") is not None:
            text += f" · còn {cap['left_today']}"
    elif cap.get("per_day"):
        text = f"≥{cap['per_day']}/ngày (chưa chạm hạn mức)"
        if cap.get("left_today") is not None:
            text += f" · Muse báo còn {cap['left_today']}"
    else:
        text = "Chưa đủ dữ liệu"
    if cap.get("week_exact"):
        text += f" · tuần: {cap['week_done']}/~{cap['per_week']}"
    elif cap.get("week_done"):
        text += f" · 7 ngày: {cap['week_done']} video"
    if cap.get("after_limit"):
        text += f" · vẫn tạo được {cap['after_limit']} sau khi báo hết"
    return text
