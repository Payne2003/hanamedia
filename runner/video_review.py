"""Agent kiểm duyệt video: mỗi video Muse vừa tải về được soát như người dùng tự xem.

1. Đo trên máy (ffmpeg, không tốn token): video có đứng hình / cứng đơ không, có đoạn lặp lại (vòng lặp) không.
   Máy cũng đo hướng di chuyển của vùng chuyển động (trái→phải, số lần đảo hướng).
2. ffmpeg cắt 12 khung có nhãn giây; AI có thị giác (Claude Code / Codex trên máy, hoặc Gemini / ChatGPT / Claude qua khóa
   API) phân tích TỪNG khung: số con vật, con nào làm gì, đi hướng nào; rồi kết luận đúng số con, hướng hợp lý, diễn biến
   logic, đủ các tình tiết «1 là … 2 là …» đúng thứ tự, hành động rất nhanh, mạnh, liên tục, không lỗi hình.
3. Không đạt và bật «Tự tạo lại»: đưa prompt về hàng chờ để Muse tạo lại (tối đa max_retries lần mỗi prompt; video cũ vẫn
   giữ trong thư mục lưu). Hết lượt thì giữ video tốt nhất hiện có và ghi lý do để người dùng xem.
Lỗi AI / ffmpeg → báo cáo lỗi, KHÔNG tự gọi lại và KHÔNG tự tạo lại video (tạo lại tốn lượt Muse).
"""
import json
import re
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

from . import simple_prompt
from .qc_cli import SKILL_NAME, run as run_cli

SCHEMA = """
CREATE TABLE IF NOT EXISTS video_review (
    id TEXT PRIMARY KEY, job_id TEXT NOT NULL, output TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'pending',
    provider TEXT NOT NULL DEFAULT '', model TEXT NOT NULL DEFAULT '', verdict TEXT NOT NULL DEFAULT '', score INTEGER,
    issues TEXT NOT NULL DEFAULT '[]', summary TEXT NOT NULL DEFAULT '', metrics TEXT NOT NULL DEFAULT '{}',
    action TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '', created REAL NOT NULL, updated REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS video_review_job ON video_review(job_id);
CREATE INDEX IF NOT EXISTS video_review_status ON video_review(status);
"""

CLI_PROVIDERS = ("cli", "claude_cli", "codex_cli")
API_PROVIDERS = ("gemini", "chatgpt", "claude")
PROVIDERS = CLI_PROVIDERS + API_PROVIDERS
DEFAULTS = {"enabled": False, "provider": "cli", "min_score": 70, "auto_retry": True, "max_retries": 2}
CATEGORIES = ("intent", "stiff", "repeat", "speed", "anatomy", "count", "direction", "logic", "artifact", "text", "style",
              "other")
FRAMES = 12         # khung gửi AI (cắt bằng ffmpeg, có nhãn giây thật)
PROBE_FRAMES = 24   # khung nhỏ để đo chuyển động trên máy
PROBE_SIZE = (64, 36)
STILL_DIFF = 1.6    # chênh lệch trung bình (0–255) dưới mức này = hai khung gần như y hệt
LOW_MOTION = 3.0

ROLE = """Bạn là Agent kiểm duyệt video cho kênh phim động vật hoang dã kiểu BBC Earth (video AI tạo bằng Muse).
Người xem muốn: hành động RẤT NHANH, rượt đuổi kịch tính, vồ mồi mạnh mẽ, diễn biến rõ ràng đúng như prompt.
Video bị loại khi: không đúng ý prompt (thiếu tình tiết, sai thứ tự, sai con vật), cảnh cứng đơ / đứng hình / chuyển động
chậm chạp, một động tác bị lặp lại nhiều lần, lỗi giải phẫu (thừa / thiếu chân, đầu, dính nhau), thừa con vật, có chữ / logo.
Hãy khắt khe như người biên tập trước khi đăng; chỉ báo lỗi có thật, ghi rõ khung số mấy."""

CHECKLIST = """Danh mục (category):
- intent: không đúng ý prompt — thiếu tình tiết, sai thứ tự, sai con vật, sai kết quả (vd prompt «vồ hụt» mà video vồ trúng).
- stiff: cứng đơ, đứng hình, con vật đứng yên quá lâu, chuyển động như ảnh tĩnh trượt.
- repeat: một động tác / đoạn hình lặp đi lặp lại (vòng lặp), video «dậm chân tại chỗ».
- speed: hành động chậm chạp, thiếu lực, không kịch tính so với prompt (rượt đuổi, vồ mồi phải rất nhanh, mạnh).
- anatomy: thừa / thiếu / dính chân, đầu, đuôi; cơ thể biến dạng, tan chảy.
- count: thừa hoặc thiếu con vật so với prompt; số con thay đổi giữa các khung (con vật tự mọc ra / biến mất).
- direction: hướng di chuyển vô lý — đang chạy trái→phải bỗng đảo ngược, con mồi chạy VỀ PHÍA kẻ săn, kẻ đuổi chạy ngược
  hướng con bị đuổi, nhân vật «dịch chuyển tức thời» sang chỗ khác — trừ khi prompt yêu cầu quay đầu.
- logic: diễn biến không hợp lý — nguyên nhân / kết quả sai thứ tự, vồ mà không chạm, đang lao xuống dốc lại ở trên đỉnh,
  kết quả khác prompt (prompt «vồ hụt» mà vồ trúng), vật lý phi thực tế (bay lơ lửng, xuyên qua đá).
- artifact: mờ nhòe, nhấp nháy, vệt AI, nền vỡ.
- text: có chữ, số, logo, watermark.
- style: không chân thực (hoạt hình, 3D, màu ảo).
Mức độ (severity): critical = không dùng được; major = nên tạo lại; minor = chấp nhận được."""

OUTPUT = """Chỉ trả về MỘT đối tượng JSON, không thêm chữ nào khác:
{"verdict":"pass|fail","score":0-100,
 "expected_count":<số con vật prompt yêu cầu>,
 "frames":[{"frame":1,"count":<số con thấy trong khung>,"action":"con nào đang làm gì","direction":"trái→phải|phải→trái|lại gần|ra xa|đứng yên"}],
 "count_ok":true|false,"direction_ok":true|false,"logic_ok":true|false,
 "beats":[{"beat":1,"seen":true|false,"note":"thấy ở khung nào / thiếu gì"}],
 "issues":[{"severity":"critical|major|minor","category":"intent|stiff|repeat|speed|anatomy|count|artifact|text|style|other",
            "frame":<số khung hoặc null>,"description":"mô tả lỗi tiếng Việt"}],
 "summary":"nhận xét 1-2 câu tiếng Việt"}
Quy tắc: ghi ĐỦ từng khung trong "frames". Thiếu tình tiết chính, sai số con, hướng vô lý, sai logic, cứng đơ, lặp lại hoặc
lỗi critical → fail. Video đẹp, đúng ý, đúng số con, hướng và diễn biến hợp lý, hành động nhanh rõ → pass."""


# ---------------------------------------------------------------------------------------------------------------------
def settings(store):
    value = store.setting("video_review", {})
    value = value if isinstance(value, dict) else {}
    out = dict(DEFAULTS)
    for key in ("enabled", "auto_retry"):
        if isinstance(value.get(key), bool):
            out[key] = value[key]
    if value.get("provider") in PROVIDERS:
        out["provider"] = value["provider"]
    for key, low, high in (("min_score", 0, 100), ("max_retries", 0, 5)):
        if isinstance(value.get(key), int) and not isinstance(value.get(key), bool) and low <= value[key] <= high:
            out[key] = value[key]
    return out


def save_settings(store, body):
    if not isinstance(body, dict):
        raise ValueError("Cấu hình kiểm duyệt video không hợp lệ.")
    current = settings(store)
    for key in ("enabled", "auto_retry"):
        if key in body:
            current[key] = body[key] is True
    if "provider" in body:
        if body["provider"] not in PROVIDERS:
            raise ValueError("AI kiểm duyệt phải là Claude Code / Codex trên máy, Gemini, ChatGPT hoặc Claude.")
        current["provider"] = body["provider"]
    for key, low, high, name in (("min_score", 0, 100, "Điểm đạt"), ("max_retries", 0, 5, "Số lần tạo lại")):
        if key in body:
            value = body[key]
            if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
                raise ValueError(f"{name} phải từ {low} đến {high}.")
            current[key] = value
    store.save_setting("video_review", current)
    return current


# ---------------------------------------------------------------------------------------------------------------------
def gray_frames(path, duration, count=PROBE_FRAMES, size=PROBE_SIZE, runner=None):
    """Các khung xám nhỏ (bytes w*h) rải đều trong video, đọc bằng ffmpeg."""
    from . import video_tools
    w, h = size
    rate = max(count / max(duration, 0.5), 0.2)
    args = [video_tools.ffmpeg(), "-hide_banner", "-v", "error", "-i", str(path), "-vf",
            f"fps={rate:.4f},scale={w}:{h}:flags=area", "-frames:v", str(count), "-f", "rawvideo", "-pix_fmt", "gray", "-"]
    result = (runner or subprocess.run)(args, capture_output=True, timeout=180,
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    raw = result.stdout or b""
    step = w * h
    return [raw[i:i + step] for i in range(0, len(raw) - step + 1, step)]


def diff(a, b):
    return sum(abs(x - y) for x, y in zip(a, b)) / max(len(a), 1)


def centroid(a, b, size=PROBE_SIZE, threshold=25):
    """Tâm vùng thay đổi giữa hai khung (x, y theo tỉ lệ 0–1) hoặc None nếu gần như không đổi."""
    w, _ = size
    total = sx = sy = 0
    for i, (x, y) in enumerate(zip(a, b)):
        d = abs(x - y)
        if d > threshold:
            total += d
            sx += d * (i % w)
            sy += d * (i // w)
    if total < 255 * 6:
        return None
    return sx / total / max(w - 1, 1), sy / total / max(len(a) // w - 1, 1)


def trajectory(frames):
    """Hướng di chuyển của vùng chuyển động theo thời gian: trái→phải / phải→trái / không rõ + số lần đảo hướng ngang."""
    points = [c for c in (centroid(frames[i], frames[i + 1]) for i in range(len(frames) - 1)) if c]
    if len(points) < 4:
        return {"direction": "không rõ", "reversals": 0, "path": []}
    xs = [p[0] for p in points]
    smooth = [sum(xs[max(0, i - 1):i + 2]) / len(xs[max(0, i - 1):i + 2]) for i in range(len(xs))]
    moves = [b - a for a, b in zip(smooth, smooth[1:]) if abs(b - a) > 0.04]
    reversals = sum(1 for a, b in zip(moves, moves[1:]) if (a > 0) != (b > 0))
    dx = smooth[-1] - smooth[0]
    direction = "trái→phải" if dx > 0.15 else "phải→trái" if dx < -0.15 else "không rõ"
    step = max(1, len(points) // 6)
    return {"direction": direction, "reversals": reversals,
            "path": [f"{p[0]:.2f},{p[1]:.2f}" for p in points[::step]][:8]}


def motion_metrics(frames):
    """Đo chuyển động: motion (chênh lệch trung bình giữa khung liền nhau), still (tỉ lệ cặp gần như y hệt), repeat (khung
    xa nhau mà giống hệt trong khi giữa chúng có chuyển động = vòng lặp) và kết luận stiff / looped."""
    if len(frames) < 3:
        return {"frames": len(frames), "motion": 0.0, "still": 1.0, "repeat": 0, "stiff": False, "looped": False}
    steps = [diff(frames[i], frames[i + 1]) for i in range(len(frames) - 1)]
    motion = sum(steps) / len(steps)
    still = sum(1 for d in steps if d < STILL_DIFF) / len(steps)
    repeat = 0
    for i in range(len(frames)):
        for j in range(i + 3, len(frames)):
            between = steps[i:j]
            if diff(frames[i], frames[j]) < min(STILL_DIFF, 0.25 * sum(between) / len(between)) and max(between) > LOW_MOTION * 1.5:
                repeat += 1
    return {"frames": len(frames), "motion": round(motion, 2), "still": round(still, 2), "repeat": repeat,
            "stiff": motion < LOW_MOTION or still >= 0.5, "looped": repeat >= 2, **trajectory(frames)}


def sample_frames(path, duration, folder, count=FRAMES):
    """Cắt count khung JPEG (rộng 640) rải đều trong video bằng ffmpeg, ghi nhãn «Khung N · X.Xs» lên góc ảnh để Agent đối
    chiếu thứ tự / thời điểm. Bỏ 0.2 giây đầu / cuối (khung đen chuyển cảnh). Trả [đường dẫn]."""
    from . import frames as framelib
    paths = []
    span = max(duration - 0.4, 0.1)
    for n in range(count):
        moment = 0.2 + span * (n + 0.5) / count
        target = Path(folder) / f"{n + 1}.jpg"
        real = framelib.extract(path, moment, target, width=640, fit="width", quality=3)
        if real is not None:
            framelib.label(target, f"Khung {n + 1} · {real:.1f}s")
            paths.append(target)
    return paths


def build_prompt(prompt, metrics, frames):
    text = simple_prompt.strip_header(prompt)
    steps = simple_prompt.beats(text)
    lines = [ROLE, "", f"Bạn được xem {frames} khung hình cắt từ video bằng ffmpeg (1.jpg → {frames}.jpg theo thời gian, nhãn "
             "«Khung N · giây» ở góc ảnh).",
             "Làm theo thứ tự: (1) từng khung: đếm số con vật, ghi con nào đang làm gì và đi hướng nào; (2) so số con với prompt và "
             "giữa các khung; (3) xét hướng di chuyển có nhất quán, hợp lý không (kẻ đuổi phải theo hướng con bị đuổi); "
             "(4) xét diễn biến có logic, đúng thứ tự tình tiết; (5) xét tốc độ, cứng đơ, lặp lại, lỗi hình.",
             "", "PROMPT người dùng đã gửi Muse:", text[:3000], ""]
    if steps:
        lines.append("Các tình tiết phải thấy, đúng thứ tự: " + " ".join(f"{n} là {s}." for n, s in enumerate(steps, 1)))
    else:
        lines.append("Prompt không đánh số tình tiết: tự rút 2–4 hành động chính của prompt rồi kiểm từng hành động.")
    lines += ["", "Đo trên máy (24 khung nhỏ): " + json.dumps(
        {k: metrics.get(k) for k in ("motion", "still", "repeat", "direction", "reversals", "path")}, ensure_ascii=False)
        + (f" → vùng chuyển động đi {metrics.get('direction')}." if metrics.get("direction") not in (None, "không rõ") else "")
        + (f" → máy thấy đảo hướng ngang {metrics.get('reversals')} lần, kiểm kỹ hướng." if (metrics.get("reversals") or 0) >= 2 else "")
        + (" → máy nghi CỨNG ĐƠ / ít chuyển động." if metrics.get("stiff") else "")
        + (" → máy nghi có ĐOẠN LẶP LẠI." if metrics.get("looped") else ""),
        "(motion < 3 là gần như đứng yên; rượt đuổi nhanh thường > 8. path = tâm vùng chuyển động x,y theo thời gian, "
        "0,0 = góc trên trái. Số đo chỉ là gợi ý, kết luận theo hình.)", "", CHECKLIST, "", OUTPUT]
    return "\n".join(lines)


def parse_report(answer, min_score, metrics=None):
    text = (answer or "").strip()
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        raise ValueError("Agent kiểm duyệt không trả về JSON.")
    try:
        data = json.loads(match.group(0))
    except ValueError:
        raise ValueError("Agent kiểm duyệt trả JSON hỏng.") from None
    if not isinstance(data, dict):
        raise ValueError("Agent kiểm duyệt trả JSON không đúng dạng.")
    issues = []
    for item in data.get("issues") or []:
        if not isinstance(item, dict):
            continue
        frame = item.get("frame") if isinstance(item.get("frame"), int) and not isinstance(item.get("frame"), bool) else None
        issues.append({"severity": item.get("severity") if item.get("severity") in ("critical", "major", "minor") else "major",
                       "category": item.get("category") if item.get("category") in CATEGORIES else "other",
                       "frame": frame, "description": str(item.get("description") or "")[:400]})
    beats = [{"beat": b.get("beat"), "seen": b.get("seen") is True, "note": str(b.get("note") or "")[:200]}
             for b in (data.get("beats") or []) if isinstance(b, dict)][:8]
    seen = []
    for f in (data.get("frames") or [])[:20]:
        if isinstance(f, dict):
            count = f.get("count") if isinstance(f.get("count"), int) and not isinstance(f.get("count"), bool) else None
            seen.append({"frame": f.get("frame"), "count": count, "action": str(f.get("action") or "")[:160],
                         "direction": str(f.get("direction") or "")[:30]})
    checks = {k: data.get(k) is not False for k in ("count_ok", "direction_ok", "logic_ok")}
    expected = data.get("expected_count") if isinstance(data.get("expected_count"), int) else None
    counts = [f["count"] for f in seen if f["count"] is not None]
    if expected and counts and sum(1 for c in counts if c != expected) > len(counts) // 3:
        checks["count_ok"] = False  # quá 1/3 số khung sai số con so với prompt
    for key, category, text in (("count_ok", "count", "Số con vật sai hoặc thay đổi giữa các khung."),
                                ("direction_ok", "direction", "Hướng di chuyển của nhân vật không hợp lý."),
                                ("logic_ok", "logic", "Diễn biến không hợp lý / sai thứ tự.")):
        if not checks[key] and not any(i["category"] == category for i in issues):
            issues.append({"severity": "major", "category": category, "frame": None, "description": text})
    score = data.get("score")
    score = max(0, min(100, int(score))) if isinstance(score, (int, float)) and not isinstance(score, bool) else 0
    verdict = "pass" if data.get("verdict") == "pass" else "fail"
    metrics = metrics or {}
    if metrics.get("stiff") and not any(i["category"] == "stiff" for i in issues) and metrics.get("motion", 99) < LOW_MOTION / 2:
        issues.append({"severity": "major", "category": "stiff", "frame": None,
                       "description": f"Máy đo gần như không có chuyển động (motion {metrics.get('motion')})."})
    # «looped» chỉ là gợi ý cho AI (nền đứng yên + con vật nhỏ di chuyển cũng có thể giống lặp): không tự đánh trượt.
    if any(i["severity"] in ("critical", "major") for i in issues) or any(not b["seen"] for b in beats) or score < min_score:
        verdict = "fail"
    return {"verdict": verdict, "score": score, "issues": issues[:20], "beats": beats, "frames": seen,
            "expected_count": expected, **checks, "summary": str(data.get("summary") or "")[:600]}


def skill_text():
    return f"""---
name: {SKILL_NAME}
description: Kiểm duyệt video AI (xem các khung hình liên tiếp) như biên tập viên phim động vật và trả về báo cáo JSON.
---

# Kỹ năng: kiểm duyệt video

{ROLE}

## Quy trình
1. Mở và xem LẦN LƯỢT từng ảnh 1.jpg, 2.jpg… (khung cắt bằng ffmpeg từ MỘT video, theo thời gian, có nhãn giây).
2. Từng khung: đếm số con vật, ghi con nào làm gì, đi hướng nào.
3. So với prompt: đủ tình tiết, đúng thứ tự, đúng số con; hướng di chuyển nhất quán; diễn biến hợp logic.
4. Đánh giá tốc độ / độ kịch tính, cứng đơ, lặp lại, lỗi giải phẫu, chữ.
5. Không sửa, không tạo file, không chạy lệnh nào khác. Trả lời đúng JSON ở cuối.

## Danh mục
{CHECKLIST}

## Định dạng trả lời
{OUTPUT}
"""


class VideoReview:
    """Hàng đợi kiểm duyệt (bảng video_review) + chạy một lượt. Store.video_review."""

    def __init__(self, store, api=None, cli=None):
        self.store = store
        self._api = api
        self.cli_run = cli or run_cli
        self.probe = None  # test thay được: fn(path) -> (duration, gray_frames)
        self.sample = sample_frames

    @property
    def api(self):
        if self._api is None:
            from .ai_api import APIClients
            self._api = APIClients(Path(self.store.path).parent)
        return self._api

    def settings(self):
        return settings(self.store)

    def migrate(self, db):
        db.executescript(SCHEMA)
        columns = {row["name"] for row in db.execute("PRAGMA table_info(jobs)")}
        if "review_retries" not in columns:  # số lần Agent kiểm duyệt đã tự tạo lại prompt này
            db.execute("ALTER TABLE jobs ADD COLUMN review_retries INTEGER NOT NULL DEFAULT 0")

    # ---------- hàng đợi ----------
    def enqueue(self, job_id, force=False):
        """Video vừa xong → chờ kiểm duyệt (khi bật, hoặc người dùng bấm kiểm tra: force)."""
        if not force and not self.settings()["enabled"]:
            return None
        now = time.time()
        with self.store.connect() as db:
            job = db.execute("SELECT id,output,status FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not job or job["status"] != "done" or not job["output"]:
                if force:
                    raise ValueError("Chỉ kiểm duyệt được video đã tải xong.")
                return None
            if db.execute("SELECT 1 FROM video_review WHERE job_id=? AND status IN ('pending','running')", (job_id,)).fetchone():
                if force:
                    raise ValueError("Video này đang được kiểm duyệt.")
                return None
            review_id = uuid.uuid4().hex
            db.execute("INSERT INTO video_review(id,job_id,output,status,created,updated) VALUES(?,?,?,'pending',?,?)",
                       (review_id, job_id, job["output"], now, now))
            db.execute("UPDATE jobs SET phase='Chờ Agent kiểm duyệt video',updated=? WHERE id=?", (now, job_id))
        return review_id

    def claim(self):
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM video_review WHERE status='pending' ORDER BY created LIMIT 1").fetchone()
            if not row:
                return None
            db.execute("UPDATE video_review SET status='running',updated=? WHERE id=?", (time.time(), row["id"]))
            db.execute("UPDATE jobs SET phase='Agent đang kiểm duyệt video',updated=? WHERE id=? AND status='done'",
                       (time.time(), row["job_id"]))
            return dict(row)

    def recover(self):
        with self.store.connect() as db:
            db.execute("""UPDATE jobs SET phase='Kiểm duyệt bị ngắt (tool tắt). Bấm Kiểm duyệt để chạy lại.' WHERE status='done'
                          AND id IN (SELECT job_id FROM video_review WHERE status='running')""")
            db.execute("""UPDATE video_review SET status='error',error='Tool bị tắt khi đang kiểm duyệt. Bấm Kiểm duyệt để chạy lại.',
                          updated=? WHERE status='running'""", (time.time(),))

    def latest(self, job_ids=None):
        """{job_id: báo cáo mới nhất}."""
        with self.store.connect() as db:
            rows = db.execute("SELECT * FROM video_review ORDER BY created").fetchall()
        out = {}
        for row in rows:
            if job_ids is None or row["job_id"] in job_ids:
                item = dict(row)
                item["issues"] = json.loads(item["issues"] or "[]")
                item["metrics"] = json.loads(item["metrics"] or "{}")
                out[row["job_id"]] = item
        return out

    # ---------- chạy một lượt ----------
    def measure(self, path):
        if self.probe:
            return self.probe(path)
        from . import video_tools
        duration = video_tools.probe(path)["duration"] or 8.0
        return duration, gray_frames(path, duration)

    def run_one(self, review):
        config = self.settings()
        with self.store.connect() as db:
            job = db.execute("SELECT id,prompt,output,status,review_retries FROM jobs WHERE id=?", (review["job_id"],)).fetchone()
        try:
            if not job or job["status"] != "done" or not job["output"] or job["output"] != review["output"]:
                raise ValueError("Video đã đổi hoặc bị xóa trước khi kiểm duyệt.")
            path = Path(job["output"])
            if not path.is_file():
                raise ValueError("Không còn file video để kiểm duyệt.")
            duration, small = self.measure(path)
            metrics = motion_metrics(small)
            with tempfile.TemporaryDirectory() as folder:
                files = self.sample(path, duration, folder)
                if len(files) < 3:
                    raise ValueError("Không trích được khung hình từ video.")
                question = build_prompt(job["prompt"], metrics, len(files))
                names = [Path(f).name for f in files]
                if config["provider"] in CLI_PROVIDERS:
                    answer = self.cli_run(config["provider"].replace("_cli", ""), question, folder, names, skill_text())
                else:
                    answer = self.api.complete(config["provider"], question, [str(f) for f in files])
            report = parse_report(answer["answer"], config["min_score"], metrics)
        except Exception as error:  # lỗi → ghi lỗi, KHÔNG tự gọi lại, KHÔNG tạo lại video
            message = str(error)[:400] or "Kiểm duyệt lỗi."
            with self.store.connect() as db:
                db.execute("UPDATE video_review SET status='error',error=?,provider=?,updated=? WHERE id=?",
                           (message, config["provider"], time.time(), review["id"]))
                db.execute("UPDATE jobs SET phase=?,updated=? WHERE id=? AND status='done'",
                           ("Kiểm duyệt lỗi: " + message[:120], time.time(), review["job_id"]))
            return None
        action = self.decide(job, report, config)
        with self.store.connect() as db:
            db.execute("""UPDATE video_review SET status='done',provider=?,model=?,verdict=?,score=?,issues=?,summary=?,metrics=?,
                          action=?,error='',updated=? WHERE id=?""",
                       (config["provider"], str(answer.get("model") or "")[:80], report["verdict"], report["score"],
                        json.dumps(report["issues"], ensure_ascii=False),
                        report["summary"], json.dumps({**metrics, "beats": report["beats"], "frames": report["frames"],
                                   "expected_count": report["expected_count"],
                                   **{k: report[k] for k in ("count_ok", "direction_ok", "logic_ok")}}, ensure_ascii=False),
                        action, time.time(), review["id"]))
        self.apply(job, report, action, config)
        report["action"] = action
        return report

    @staticmethod
    def decide(job, report, config):
        if report["verdict"] == "pass":
            return "pass"
        if config["auto_retry"] and (job["review_retries"] or 0) < config["max_retries"]:
            return "retry"
        return "keep"

    @staticmethod
    def reason(report):
        top = next((i for i in report["issues"] if i["severity"] != "minor"), None) or (report["issues"] or [None])[0]
        missing = [str(b["beat"]) for b in report["beats"] if not b["seen"]]
        if missing:
            return "thiếu tình tiết " + ", ".join(missing)
        return (top or {}).get("description") or report["summary"] or "chưa đạt"

    def apply(self, job, report, action, config):
        now = time.time()
        if action == "pass":
            phase = f"Agent duyệt: ĐẠT {report['score']}/100"
        elif action == "retry":
            attempt = (job["review_retries"] or 0) + 1
            with self.store.connect() as db:
                db.execute("UPDATE jobs SET review_retries=? WHERE id=?", (attempt, job["id"]))
            try:
                self.store.rerun(job["id"])
            except ValueError:
                return
            with self.store.connect() as db:
                db.execute("UPDATE jobs SET phase=?,updated=? WHERE id=? AND status='waiting'",
                           (f"Agent yêu cầu tạo lại ({attempt}/{config['max_retries']}): {self.reason(report)[:120]}", now, job["id"]))
            return
        else:
            phase = (f"Agent: CHƯA ĐẠT {report['score']}/100 — {self.reason(report)[:120]}"
                     + (" (hết lượt tự tạo lại)" if config["auto_retry"] and config["max_retries"] else ""))
        with self.store.connect() as db:
            db.execute("UPDATE jobs SET phase=?,updated=? WHERE id=? AND status='done'", (phase, now, job["id"]))
