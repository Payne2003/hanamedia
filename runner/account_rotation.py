"""Chạy theo lượt: chỉ N tài khoản Muse chạy cùng lúc, hết hạn mức thì nhường chỗ (và proxy) cho tài khoản kế tiếp.

Ví dụ 20 tài khoản, 5 proxy: tài khoản 1–5 chạy, mỗi cái giữ 1 proxy. Tài khoản nào hết hạn mức (hoặc cần đăng nhập lại,
bị chặn video) lập tức chuyển sang "chờ lượt" và proxy của nó được giao ngay cho tài khoản kế tiếp còn hạn mức (6, 7, …).
Cứ thế tới hết danh sách; khi chỉ còn 1–5 tài khoản còn hạn mức thì chỉ chừng đó cái chạy. Tài khoản đã hết hạn mức được
mở lại (release_limits) thì vào lại hàng chờ, theo thứ tự trong danh sách. Prompt của kịch bản đang chạy dở được chia lại
cho tài khoản vừa vào lượt nên một kịch bản chạy liền mạch qua nhiều lượt tài khoản.

Không có proxy: vẫn chỉ cho chạy N tài khoản (N do người dùng chọn), tài khoản vào lượt dùng proxy Mặc định.

Huấn luyện theo kịch bản: nếu có bản huấn luyện (brief_id = một muse_training), mọi tài khoản vào lượt — cả 5 cái đầu lẫn
tài khoản vào thay — phải được Muse huấn luyện kịch bản đó xong (proxy_mode='briefing', chưa nhận prompt) rồi mới tạo
video, để cả nhóm bám sát cùng một kịch bản. Tài khoản đã học bản đó rồi thì vào chạy ngay.

Cấu hình (settings['account_rotation']): {"on": bool, "slots": N, "proxies": [id proxy profile, ...], "brief_id": "..."}.
Tài khoản "chờ lượt" có proxy_mode='standby'; mọi câu chọn tài khoản để chạy trong store đều bỏ qua chế độ này.
"""
from __future__ import annotations

import time
import uuid

RUN_STATES = ("new", "ready", "busy", "checking", "authenticating", "reviewing")
LOCKED = ("busy", "authenticating", "reviewing", "checking")
DEFAULT_SLOTS = 5
HOLDS_PROXY = ("profile", "briefing")  # tài khoản đang học kịch bản cũng đang giữ proxy của lượt


def slots_of(cfg):
    proxies = [p for p in (cfg or {}).get("proxies") or [] if p]
    if proxies:
        return len(proxies)
    try:
        return max(1, int((cfg or {}).get("slots") or DEFAULT_SLOTS))
    except (TypeError, ValueError):
        return DEFAULT_SLOTS


def _healthy(r):
    return r["video_blocked"] == 0 and r["state"] in RUN_STATES


def _rows(db):
    return [dict(r) for r in db.execute(
        """SELECT id,email,state,enabled,video_blocked,proxy_mode,proxy_profile_id,rowid FROM accounts
           WHERE enabled=1 ORDER BY rowid""")]


def _standby(db, r, changed):
    db.execute("UPDATE accounts SET proxy_mode='standby',proxy_profile_id='',proxy_endpoint='' WHERE id=?", (r["id"],))
    changed.append(r["id"])


def trained(db, account_id, brief_id):
    """Tài khoản đã nhận bản huấn luyện kịch bản này chưa (Muse đã trả lời, hoặc đã gửi mà chưa rõ trả lời)."""
    return bool(db.execute("""SELECT 1 FROM muse_training_runs WHERE training_id=? AND account_id=?
                              AND status IN ('done','uncertain') LIMIT 1""", (brief_id, account_id)).fetchone())


def _queue_brief(db, account_id, brief_id):
    """Xếp lượt huấn luyện kịch bản cho tài khoản (không tạo trùng nếu đang chờ / đang gửi)."""
    if db.execute("""SELECT 1 FROM muse_training_runs WHERE training_id=? AND account_id=? AND status IN ('waiting','running')
                     LIMIT 1""", (brief_id, account_id)).fetchone():
        return
    now = time.time()
    db.execute("""INSERT INTO muse_training_runs(id,training_id,account_id,status,created,updated)
                  VALUES(?,?,?,'waiting',?,?)""", (uuid.uuid4().hex, brief_id, account_id, now, now))


def _activate(db, r, pid, changed, activated, cfg=None):
    """Cho tài khoản vào lượt với proxy `pid`. Có bản huấn luyện kịch bản mà tài khoản chưa học → 'briefing': giữ proxy,
    chưa nhận prompt, Muse được huấn luyện kịch bản trước; học xong (briefed) mới chạy prompt."""
    brief = (cfg or {}).get("brief_id") or ""
    mode = "profile" if pid else "default"
    if brief and db.execute("SELECT 1 FROM muse_training WHERE id=?", (brief,)).fetchone() and not trained(db, r["id"], brief):
        mode = "briefing"
        _queue_brief(db, r["id"], brief)
    db.execute("UPDATE accounts SET proxy_mode=?,proxy_profile_id=?,proxy_endpoint='' WHERE id=?", (mode, pid or "", r["id"]))
    changed.append(r["id"])
    activated.append(r["id"])


def briefed(db, account_id, ok):
    """Gọi khi lượt huấn luyện kịch bản xong. ok → tài khoản bắt đầu nhận prompt; lỗi chưa gửi → nhường lượt.
    Trả True nếu trạng thái tài khoản đổi."""
    row = db.execute("SELECT proxy_mode,proxy_profile_id FROM accounts WHERE id=?", (account_id,)).fetchone()
    if not row or row["proxy_mode"] != "briefing":
        return False
    if ok:
        db.execute("UPDATE accounts SET proxy_mode=? WHERE id=?", ("profile" if row["proxy_profile_id"] else "default", account_id))
    else:
        db.execute("UPDATE accounts SET proxy_mode='standby',proxy_profile_id='',proxy_endpoint='' WHERE id=?", (account_id,))
    return True


def rotate(db, cfg):
    """Đổi lượt trong giao dịch đang mở. Trả {"activated": [...], "changed": [...]}."""
    changed, activated = [], []
    if not cfg or not cfg.get("on"):
        return {"activated": activated, "changed": changed}
    proxies = [str(p) for p in cfg.get("proxies") or [] if p]
    slots = slots_of(cfg)
    rows = _rows(db)
    active = [r for r in rows if r["proxy_mode"] != "standby"]
    # 1) Tài khoản đang giữ lượt mà hết hạn mức / cần đăng nhập / bị chặn video → nhường lượt (và proxy) ngay.
    for r in active:
        if not _healthy(r) and r["state"] not in LOCKED:
            _standby(db, r, changed)
    running = [r for r in active if r["id"] not in changed]
    # 2) Đang chạy nhiều hơn số lượt (vừa giảm số lượt): trả bớt từ cuối danh sách, không đụng tài khoản đang chạy dở.
    while len(running) > slots:
        extra = next((r for r in reversed(running) if r["state"] not in LOCKED), None)
        if not extra:
            break
        running.remove(extra)
        _standby(db, extra, changed)
    # 3) Còn chỗ trống → tài khoản chờ lượt kế tiếp (còn hạn mức, đã sẵn sàng) vào lượt, nhận proxy đang rảnh.
    held = {r["proxy_profile_id"] for r in running if r["proxy_mode"] in HOLDS_PROXY}
    free = [p for p in proxies if p not in held]
    queue = [r for r in rows if r["proxy_mode"] == "standby" and r["id"] not in changed
             and r["video_blocked"] == 0 and r["state"] in ("new", "ready")]
    # tài khoản vừa nhường lượt xếp cuối hàng (tránh vừa hết hạn mức đã quay lại)
    if len(running) < slots and queue:
        queue = rank(db, queue, cfg=cfg)
    while len(running) < slots and queue:
        if proxies and not free:
            break
        r = queue.pop(0)
        _activate(db, r, free.pop(0) if proxies else "", changed, activated, cfg)
        running.append(r)
    return {"activated": activated, "changed": changed}


def score(db, account_id, now=None):
    """Điểm ưu tiên vào lượt (nhỏ hơn = vào trước), từ dữ liệu chạy thật trên máy (muse_capacity):
    1. Đang «Không tải được» video → cuối hàng (vào lượt cũng không lấy được video).
    2. Đã dùng hết ước lượng video/TUẦN (vd ~15/tuần) → sau các tài khoản còn hạn mức tuần, dù Muse đã mở lại theo ngày.
    3. Đã dùng hết ước lượng video/NGÀY hôm nay → sau nữa.
    Bằng điểm thì giữ thứ tự trong danh sách (5 tài khoản đầu chạy trước, rồi 5 tài khoản tiếp theo…)."""
    import time as _time
    from . import muse_capacity as mc
    now = now or _time.time()
    since = now - (mc.HISTORY_DAYS + 1) * 86400
    done = [r[0] for r in db.execute(
        "SELECT updated FROM jobs WHERE account_id=? AND status='done' AND updated>=?", (account_id, since))]
    mc.ensure(db)
    hits = [r[0] for r in db.execute(
        "SELECT at FROM account_quota_events WHERE account_id=? AND at>=?", (account_id, since))]
    day = mc.estimate(done, hits, now)
    week = mc.weekly(done, hits, now)
    attempts = db.execute(
        """SELECT updated,status,output,error FROM jobs WHERE account_id=? AND status IN ('done','error') AND updated>=?
           ORDER BY updated DESC LIMIT 40""", (account_id, now - mc.DOWNLOAD_WINDOW)).fetchall()
    dl = mc.download_health([tuple(r) for r in attempts], now)
    week_left = week["week_left"] if week["week_left"] is not None else 1
    day_left = day["left_today"] if day["left_today"] is not None else 1
    return (1 if dl["status"] == "fail" else 0, 1 if week_left <= 0 else 0, 1 if day_left <= 0 else 0)


YIELD_HOURS = 6


def rank(db, queue, now=None, cfg=None):
    """Xếp hàng chờ theo điểm ưu tiên (ổn định: bằng điểm giữ thứ tự danh sách). Tài khoản vừa bấm «Nhường lượt»
    (trong 6 giờ) xếp sau cùng để lượt thật sự sang tài khoản khác."""
    yielded = (cfg or {}).get("yielded") or {}
    cutoff = (now or time.time()) - YIELD_HOURS * 3600
    try:
        scored = [(score(db, r["id"], now) + (1 if float(yielded.get(r["id"]) or 0) > cutoff else 0,), i, r)
                  for i, r in enumerate(queue)]
    except Exception:
        return queue
    return [r for _s, _i, r in sorted(scored, key=lambda x: (x[0], x[1]))]


def setup(db, cfg):
    """Bật/đổi cấu hình: mọi tài khoản (trừ cái đang chạy dở) về hàng chờ rồi chia lượt lại từ đầu danh sách."""
    changed = []
    for r in _rows(db):
        if r["state"] in LOCKED:
            continue
        _standby(db, r, changed)
    result = rotate(db, cfg)
    result["changed"] = sorted(set(changed + result["changed"]))
    return result


def promote(db, cfg, account_id, from_id=None):
    """Làm tay: cho tài khoản này vào lượt ngay. Hết chỗ thì lấy lượt (và proxy) của `from_id` hoặc tài khoản cuối lượt."""
    rows = {r["id"]: r for r in _rows(db)}
    target = rows.get(account_id)
    if not target:
        raise ValueError("Tài khoản đang tắt hoặc không tồn tại.")
    if target["proxy_mode"] != "standby":
        raise ValueError("Tài khoản này đang trong lượt chạy rồi.")
    if target["video_blocked"] or target["state"] not in ("new", "ready"):
        raise ValueError("Tài khoản chưa sẵn sàng (đang hết hạn mức, cần đăng nhập hoặc đang kiểm tra).")
    proxies = [str(p) for p in (cfg or {}).get("proxies") or [] if p]
    running = [r for r in rows.values() if r["proxy_mode"] != "standby"]
    changed, activated = [], []
    held = {r["proxy_profile_id"] for r in running if r["proxy_mode"] in HOLDS_PROXY}
    free = [p for p in proxies if p not in held]
    give = None
    if len(running) >= slots_of(cfg) or (proxies and not free):
        donor = rows.get(from_id) if from_id else None
        if donor is None or donor["proxy_mode"] == "standby":
            donor = next((r for r in reversed(running) if r["state"] not in LOCKED), None)
        if donor is None:
            raise ValueError("Mọi tài khoản trong lượt đang chạy dở; chờ một tài khoản chạy xong rồi chuyển.")
        if donor["state"] in LOCKED:
            raise ValueError(f"{donor['email']} đang chạy dở; chờ chạy xong rồi chuyển proxy.")
        give = donor["proxy_profile_id"] if donor["proxy_mode"] in HOLDS_PROXY else ""
        _standby(db, donor, changed)
    pid = give if give else (free[0] if free else "")
    _activate(db, target, pid if proxies else "", changed, activated, cfg)
    return {"activated": activated, "changed": changed}


def demote(db, account_id):
    """Làm tay: đưa tài khoản về hàng chờ (lượt và proxy nhường cho tài khoản kế tiếp ở lần chia sau)."""
    row = db.execute("SELECT id,state,proxy_mode FROM accounts WHERE id=?", (account_id,)).fetchone()
    if not row:
        raise ValueError("Không tìm thấy tài khoản.")
    if row["state"] in LOCKED:
        raise ValueError("Tài khoản đang chạy dở; chờ chạy xong rồi đưa về hàng chờ.")
    changed = []
    _standby(db, dict(row), changed)
    return {"activated": [], "changed": changed}


BRIEF_INTRO = (
    "You are one of several accounts producing videos for ONE single script. Study this script carefully and remember it: "
    "keep the same characters (faces, outfits, colors, proportions), the same setting, visual style, lighting and camera "
    "language in every video you make for it. Each later message will ask for one scene of this script; follow that scene "
    "exactly, stay consistent with the beats before and after it, and do not invent new characters or change the story. "
    "Reply with a short confirmation and a one-line summary of the script.")


def brief_text(prompts, limit=18000):
    """Bản huấn luyện kịch bản: lời dẫn + các cảnh đánh số (tiếng Anh, không có nhãn trường)."""
    beats, used = [], len(BRIEF_INTRO) + 40
    for i, p in enumerate(prompts, 1):
        line = f"{i}. " + " ".join(str(p or "").split())
        if used + len(line) + 1 > limit:
            beats.append(f"... ({len(prompts) - i + 1} more scenes follow the same story and style.)")
            break
        beats.append(line)
        used += len(line) + 1
    return BRIEF_INTRO + "\n\nThe script, scene by scene:\n" + "\n".join(beats)


def summary(rows, cfg):
    """Tóm tắt cho giao diện: lượt đang chạy, hàng chờ theo thứ tự, số tài khoản đã hết hạn mức."""
    cfg = cfg or {}
    on = bool(cfg.get("on"))
    enabled = [r for r in rows if r.get("enabled")]
    running = [r["id"] for r in enabled if r.get("proxy_mode") != "standby"] if on else []
    queue = [r["id"] for r in enabled if r.get("proxy_mode") == "standby" and not r.get("video_blocked")
             and r.get("state") in ("new", "ready")] if on else []
    spent = [r["id"] for r in enabled if r.get("state") == "limited"]
    briefing = [r["id"] for r in enabled if r.get("proxy_mode") == "briefing"] if on else []
    return {"briefing": briefing, "brief_id": cfg.get("brief_id") or "","on": on, "slots": slots_of(cfg), "proxies": [p for p in cfg.get("proxies") or [] if p],
            "running": running, "queue": queue, "spent": spent}
