"""Agent QC ảnh tham chiếu (Reference Studio).

Mỗi ảnh Master / ảnh cảnh mới tạo được một AI có thị giác (Gemini / ChatGPT / Claude qua khóa API người dùng đã lưu ở
Cài đặt) chấm như một QC chuyên nghiệp: giải phẫu, đúng nhân vật so với Master, đủ số khung hành động, liên tục bối cảnh,
lỗi ảnh (chữ, logo, méo, mờ), phong cách. Kết quả: verdict pass / warn / fail, điểm 0–100, danh sách lỗi có mức độ và gợi ý
sửa prompt.

Nguyên tắc:
- QC chỉ tốn token API (không tốn lượt Muse). Lỗi API / bị ngắt giữa chừng → trạng thái lỗi, KHÔNG tự gọi lại.
- QC không tự tạo lại ảnh (tạo lại tốn lượt Muse → người dùng bấm, có xác nhận).
- Dự án bật "Tự duyệt": ảnh chỉ được duyệt khi QC đạt (pass, điểm ≥ ngưỡng). QC lỗi → giữ làm ứng viên.
"""
import io
import json
import re
import tempfile
import time
import uuid
from pathlib import Path

from .qc_cli import run as run_cli, skill_text

SCHEMA = """
CREATE TABLE IF NOT EXISTS reference_qc (
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, kind TEXT NOT NULL, target_id TEXT NOT NULL,
    image_token TEXT NOT NULL, ref_id TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'pending',
    provider TEXT NOT NULL DEFAULT '', model TEXT NOT NULL DEFAULT '', verdict TEXT NOT NULL DEFAULT '',
    score INTEGER, issues TEXT NOT NULL DEFAULT '[]', summary TEXT NOT NULL DEFAULT '', fix_prompt TEXT NOT NULL DEFAULT '',
    auto_approve INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '', created REAL NOT NULL, updated REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS reference_qc_token ON reference_qc(image_token);
CREATE INDEX IF NOT EXISTS reference_qc_status ON reference_qc(status);
"""

CLI_PROVIDERS = ("cli", "claude_cli", "codex_cli", "gemini_cli")  # Claude Code / Codex / Gemini CLI trên máy: đăng nhập của CLI, không cần khóa API
API_PROVIDERS = ("gemini", "chatgpt", "claude")
PROVIDERS = CLI_PROVIDERS + API_PROVIDERS
SETTINGS_REV = 2  # bản 2: mặc định QC bằng CLI trên máy (bản trước mặc định khóa API, hay báo "chưa cấu hình khóa")
SEVERITIES = ("critical", "major", "minor")
CATEGORIES = ("anatomy", "identity", "count", "continuity", "composition", "artifact", "text", "style", "prompt", "other")
DEFAULTS = {"enabled": False, "provider": "cli", "min_score": 75}
MAX_SIDE = 1536

QC_ROLE = """Bạn là Agent QC ảnh tham chiếu chuyên nghiệp cho phim tài liệu động vật kiểu BBC Earth / Nat Geo.
Nhiệm vụ: soi thật kỹ ẢNH 1 (ảnh vừa tạo) và tìm MỌI lỗi khiến ảnh không dùng được làm ảnh tham chiếu cho video AI.
Hãy khắt khe như QC trước khi giao khách: phóng to từng vùng, đếm chân / đầu / tai / mắt / sừng / đuôi của từng con vật
trong từng khung, so màu lông, hoa văn, kích thước, tuổi với ảnh Master. Không khen chung chung; chỉ báo lỗi có thật và
chỉ rõ khung nào, vị trí nào."""

CHECKLIST = """Danh mục kiểm tra (category):
- anatomy: thừa / thiếu / dính chân, đầu, tai, mắt, sừng, đuôi; cơ thể biến dạng; hai con vật dính vào nhau; tư thế phi vật lý.
- identity: nhân vật khác Master (loài, màu lông, hoa văn, vết, kích thước, tuổi, giới tính); con non thành con trưởng thành.
- count: số khung (panel) sai; số nhân vật trong khung sai; thừa con vật / người lạ; thiếu nhân vật bắt buộc.
- continuity: giữa các khung đổi bối cảnh, ánh sáng, giờ trong ngày, góc máy vô lý; hành động không theo thứ tự thời gian.
- composition: chủ thể bị cắt mất, quá nhỏ, che khuất; khung không đúng tỉ lệ; viền / khoảng trắng lạ.
- artifact: mờ nhòe, vỡ hạt, vệt AI, lặp hoa văn, chi tiết tan chảy, nền lỗi.
- text: có chữ, số, nhãn, logo, watermark trong ảnh.
- style: không phải ảnh chụp chân thực (hoạt hình, 3D, tranh vẽ), màu quá ảo.
- prompt: ảnh không thể hiện đúng hành động / nội dung yêu cầu.
Mức độ (severity): critical = ảnh không dùng được; major = cần tạo lại để đạt chuẩn; minor = chấp nhận được."""

OUTPUT = """Chỉ trả về MỘT đối tượng JSON, không thêm chữ nào khác:
{"verdict":"pass|warn|fail","score":0-100,"panels_found":<số khung thấy trong ẢNH 1>,
 "issues":[{"severity":"critical|major|minor","category":"anatomy|identity|count|continuity|composition|artifact|text|style|prompt|other",
            "panel":<số khung, 1 = trên trái, đọc trái→phải, trên→dưới; null nếu cả ảnh>,"description":"mô tả lỗi bằng tiếng Việt",
            "fix":"cách sửa ngắn"}],
 "summary":"nhận xét 1-2 câu tiếng Việt",
 "fix_prompt":"MỘT câu tiếng Việt ngắn (dưới 25 từ) nói cần sửa gì ở lần tạo sau, không liệt kê điều cấm (rỗng nếu đạt)"}
Quy tắc: có lỗi critical → verdict fail; có lỗi major → tối đa warn và điểm < 80; ảnh sạch → pass."""


def settings(store):
    value = store.setting("reference_qc", {})
    value = value if isinstance(value, dict) else {}
    out = dict(DEFAULTS)
    if value.get("enabled") is True:
        out["enabled"] = True
    if value.get("provider") in PROVIDERS and value.get("rev") == SETTINGS_REV:
        out["provider"] = value["provider"]  # lựa chọn lưu từ bản cũ (khóa API) → chuyển sang CLI trên máy
    if isinstance(value.get("min_score"), int) and not isinstance(value.get("min_score"), bool) and 0 <= value["min_score"] <= 100:
        out["min_score"] = value["min_score"]
    return out


def save_settings(store, body):
    if not isinstance(body, dict):
        raise ValueError("Cấu hình QC không hợp lệ.")
    current = settings(store)
    if "enabled" in body:
        current["enabled"] = body["enabled"] is True
    if "provider" in body:
        if body["provider"] not in PROVIDERS:
            raise ValueError("AI QC phải là Claude Code / Codex trên máy, Gemini, ChatGPT hoặc Claude.")
        current["provider"] = body["provider"]
    if "min_score" in body:
        score = body["min_score"]
        if not isinstance(score, int) or isinstance(score, bool) or not 0 <= score <= 100:
            raise ValueError("Điểm đạt phải từ 0 đến 100.")
        current["min_score"] = score
    store.save_setting("reference_qc", {**current, "rev": SETTINGS_REV})
    return current


def build_prompt(kind, target, generation_prompt, characters, panels):
    """Prompt QC: vai trò + bối cảnh (ảnh 1 = ảnh cần soát, ảnh 2.. = Master) + danh mục + định dạng trả lời."""
    lines = [QC_ROLE, ""]
    if kind == "character":
        lines.append(f"ẢNH 1 là ảnh Master (sheet nhân vật nhiều góc) của nhân vật {target}. Yêu cầu: MỘT cá thể duy nhất được "
                     "vẽ ở nhiều góc (trước, 3/4, nghiêng, sau, cận mặt); mọi góc phải là CÙNG một con: cùng màu, hoa văn, "
                     "tỉ lệ, tuổi. Nền trung tính, không chữ. Góc nào là con khác / sai giải phẫu là lỗi.")
    else:
        if panels and panels > 1:
            lines.append(f"ẢNH 1 là ảnh tham chiếu cảnh {target}: MỘT ảnh ghép {panels} khung hành động liên tiếp của cảnh "
                         "(đọc trái→phải, trên→dưới). Mọi khung phải cùng bối cảnh, ánh sáng, cùng các nhân vật.")
        else:
            lines.append(f"ẢNH 1 là KHUNG HÌNH MỞ ĐẦU của cảnh {target}: MỘT ảnh duy nhất (không lưới, không ghép nhiều khung), "
                         "đúng bối cảnh, ánh sáng và vị trí nhân vật lúc clip bắt đầu. Ảnh bị chia khung / ghép nhiều ảnh là lỗi.")
        if characters:
            refs = "; ".join(f"ẢNH {n} = Master của {c}" for n, c in enumerate(characters, 2))
            lines.append(f"Ảnh tham chiếu đúng của nhân vật: {refs}. Nhân vật trong ẢNH 1 phải giống hệt Master.")
        else:
            lines.append("Cảnh này không có nhân vật cố định.")
    lines += ["", "Prompt đã dùng để tạo ẢNH 1:", (generation_prompt or "")[:3000], "", CHECKLIST, "", OUTPUT]
    return "\n".join(lines)


def parse_report(answer, min_score):
    """Đọc JSON QC (bỏ ```json, chữ thừa). Chuẩn hóa: lỗi critical → fail; major → không quá warn; điểm dưới ngưỡng → không pass."""
    text = (answer or "").strip()
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        raise ValueError("Agent QC không trả về JSON.")
    try:
        data = json.loads(match.group(0))
    except ValueError:
        raise ValueError("Agent QC trả JSON hỏng.") from None
    if not isinstance(data, dict):
        raise ValueError("Agent QC trả JSON không đúng dạng.")
    issues = []
    for item in data.get("issues") or []:
        if not isinstance(item, dict):
            continue
        severity = item.get("severity") if item.get("severity") in SEVERITIES else "major"
        category = item.get("category") if item.get("category") in CATEGORIES else "other"
        panel = item.get("panel") if isinstance(item.get("panel"), int) and not isinstance(item.get("panel"), bool) else None
        issues.append({"severity": severity, "category": category, "panel": panel,
                       "description": str(item.get("description") or "")[:500], "fix": str(item.get("fix") or "")[:300]})
    issues = issues[:30]
    score = data.get("score")
    score = max(0, min(100, int(score))) if isinstance(score, (int, float)) and not isinstance(score, bool) else 0
    verdict = data.get("verdict") if data.get("verdict") in ("pass", "warn", "fail") else "warn"
    if any(i["severity"] == "critical" for i in issues):
        verdict = "fail"
    elif any(i["severity"] == "major" for i in issues):
        verdict = "fail" if verdict == "fail" else "warn"
        score = min(score, 79)
    if verdict == "pass" and score < min_score:
        verdict = "warn"
    panels = data.get("panels_found")
    return {"verdict": verdict, "score": score, "issues": issues,
            "panels_found": panels if isinstance(panels, int) and not isinstance(panels, bool) else None,
            "summary": str(data.get("summary") or "")[:600], "fix_prompt": str(data.get("fix_prompt") or "")[:800]}


def to_jpeg(data, max_side=MAX_SIDE):
    """Ảnh bất kỳ (png / jpg / webp) → JPEG ≤ max_side cho API (API chỉ nhận jpg/png ≤ 5 MB). Pillow, không có thì Qt."""
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as source:
            picture = source.convert("RGB")
        picture.thumbnail((max_side, max_side))
        out = io.BytesIO()
        picture.save(out, "JPEG", quality=90)
        return out.getvalue()
    except ImportError:
        pass
    from PySide6.QtCore import QBuffer, QByteArray, Qt
    from PySide6.QtGui import QImage
    image = QImage.fromData(data)
    if image.isNull():
        raise ValueError("Không đọc được ảnh để QC.")
    if max(image.width(), image.height()) > max_side:
        image = image.scaled(max_side, max_side, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    raw = QByteArray()
    buffer = QBuffer(raw)
    buffer.open(QBuffer.WriteOnly)
    image.save(buffer, "JPEG", 90)
    return bytes(raw)


def compose_grid(images, max_side=2048):
    """Muse trả nhiều ảnh rời cho một yêu cầu bảng hành động → ghép thành MỘT ảnh lưới (2 cột) theo thứ tự hiện trên trang.
    Trả về bytes PNG. Không ghép được (thiếu thư viện ảnh) → None."""
    if len(images) < 2:
        return images[0] if images else None
    cols = 2
    rows = (len(images) + cols - 1) // cols
    try:
        from PIL import Image
        pictures = []
        for data in images:
            with Image.open(io.BytesIO(data)) as source:
                pictures.append(source.convert("RGB"))
        w = min(p.width for p in pictures)
        h = min(p.height for p in pictures)
        sheet = Image.new("RGB", (w * cols, h * rows), (0, 0, 0))
        for n, picture in enumerate(pictures):
            sheet.paste(picture.resize((w, h)), ((n % cols) * w, (n // cols) * h))
        sheet.thumbnail((max_side, max_side))
        out = io.BytesIO()
        sheet.save(out, "PNG")
        return out.getvalue()
    except ImportError:
        pass
    try:
        from PySide6.QtCore import QBuffer, QByteArray, Qt
        from PySide6.QtGui import QImage, QPainter
        pictures = [QImage.fromData(d) for d in images]
        if any(p.isNull() for p in pictures):
            return None
        w = min(p.width() for p in pictures)
        h = min(p.height() for p in pictures)
        sheet = QImage(w * cols, h * rows, QImage.Format_RGB32)
        sheet.fill(Qt.black)
        painter = QPainter(sheet)
        for n, picture in enumerate(pictures):
            painter.drawImage((n % cols) * w, (n // cols) * h, picture.scaled(w, h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation))
        painter.end()
        if max(sheet.width(), sheet.height()) > max_side:
            sheet = sheet.scaled(max_side, max_side, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        raw = QByteArray()
        buffer = QBuffer(raw)
        buffer.open(QBuffer.WriteOnly)
        sheet.save(buffer, "PNG")
        return bytes(raw)
    except Exception:
        return None


class ReferenceQC:
    """Hàng đợi QC (bảng reference_qc) + chạy một lượt QC. Store.references.qc."""

    def __init__(self, store, api=None, cli=None):
        self.store = store
        self._api = api
        self.cli_run = cli or run_cli

    @property
    def api(self):
        if self._api is None:
            from .ai_api import APIClients
            self._api = APIClients(Path(self.store.path).parent)  # cùng kho khóa với Cài đặt › Kết nối AI
        return self._api

    def settings(self):
        return settings(self.store)

    # ---------- hàng đợi ----------
    def enqueue(self, project_id, kind, target_id, token, ref_id="", auto_approve=False, db=None):
        now = time.time()
        qc_id = uuid.uuid4().hex

        def write(conn):
            # Một ảnh chỉ có MỘT lượt QC đang chờ / chạy.
            if conn.execute("SELECT 1 FROM reference_qc WHERE image_token=? AND kind=? AND target_id=? AND status IN ('pending','running')",
                            (token, kind, target_id)).fetchone():
                return None
            conn.execute("""INSERT INTO reference_qc(id,project_id,kind,target_id,image_token,ref_id,status,auto_approve,created,updated)
                            VALUES(?,?,?,?,?,?,'pending',?,?,?)""",
                         (qc_id, project_id, kind, target_id, token, ref_id or "", 1 if auto_approve else 0, now, now))
            return qc_id
        if db is not None:
            return write(db)
        with self.store.connect() as conn:
            return write(conn)

    def request(self, kind, target_id, token):
        """Người dùng bấm "Kiểm tra QC" cho một ảnh (Master hoặc ảnh cảnh)."""
        if kind not in ("character", "scene"):
            raise ValueError("Loại ảnh không hợp lệ.")
        for value, name in ((target_id, "Mục"), (token, "Ảnh")):
            if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{32}", value):
                raise ValueError(f"{name} không hợp lệ.")
        with self.store.connect() as db:
            if kind == "character":
                row = db.execute("""SELECT c.project_id,a.id AS ref FROM characters c JOIN character_assets a ON a.character_id=c.id
                                    WHERE c.id=? AND a.image_token=?""", (target_id, token)).fetchone()
            else:
                row = db.execute("""SELECT s.project_id,r.id AS ref FROM scenes s JOIN scene_refs r ON r.scene_id=s.id
                                    WHERE s.id=? AND r.image_token=?""", (target_id, token)).fetchone()
            if not row:
                raise ValueError("Ảnh không thuộc mục này.")
            qc_id = self.enqueue(row["project_id"], kind, target_id, token, row["ref"], db=db)
        if not qc_id:
            raise ValueError("Ảnh này đang được QC.")
        return qc_id

    def claim(self):
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM reference_qc WHERE status='pending' ORDER BY created LIMIT 1").fetchone()
            if not row:
                return None
            db.execute("UPDATE reference_qc SET status='running',updated=? WHERE id=?", (time.time(), row["id"]))
            return dict(row)

    def recover(self):
        """Khởi động lại: lượt QC đang chạy có thể đã tốn token → báo lỗi, không tự gọi lại."""
        with self.store.connect() as db:
            db.execute("""UPDATE reference_qc SET status='error',error='Tool bị tắt khi đang QC. Bấm Kiểm tra QC để chạy lại.',
                          updated=? WHERE status='running'""", (time.time(),))

    def latest(self, db, tokens=None):
        """{image_token: báo cáo QC mới nhất}."""
        rows = db.execute("SELECT * FROM reference_qc ORDER BY created").fetchall()
        out = {}
        for row in rows:
            if tokens is None or row["image_token"] in tokens:
                item = dict(row)
                item["issues"] = json.loads(item["issues"] or "[]")
                out[row["image_token"]] = item
        return out

    # ---------- chạy một lượt ----------
    def context(self, job):
        """(tên mục, prompt tạo ảnh, [mã nhân vật], [token Master], số khung) cho prompt QC."""
        refs = self.store.references
        with self.store.connect() as db:
            if job["kind"] == "character":
                row = db.execute("SELECT * FROM characters WHERE id=?", (job["target_id"],)).fetchone()
                asset = db.execute("SELECT prompt FROM character_assets WHERE image_token=? AND character_id=?",
                                   (job["image_token"], job["target_id"])).fetchone()
                if not row:
                    raise ValueError("Nhân vật đã bị xóa.")
                from .references import character_prompt
                return f"{row['code']} ({row['name']})", (asset["prompt"] if asset and asset["prompt"] else character_prompt(row)), [], [], 0
            scene = db.execute("SELECT * FROM scenes WHERE id=?", (job["target_id"],)).fetchone()
            if not scene:
                raise ValueError("Cảnh đã bị xóa.")
            ref = db.execute("SELECT prompt FROM scene_refs WHERE image_token=? AND scene_id=?",
                             (job["image_token"], job["target_id"])).fetchone()
            chars = refs.scene_characters(db, scene["id"])
        from .references import panel_count, scene_prompt
        prompt = ref["prompt"] if ref and ref["prompt"] else scene_prompt(scene, chars)
        masters = [c for c in chars if refs.token_ok(c["master_token"])]
        return (scene["code"] or "cảnh", prompt, [f"{c['code']} ({c['name']})" for c in masters],
                [c["master_token"] for c in masters], panel_count(scene))

    def run_one(self, job):
        """Gọi AI QC cho job đã claim. Ghi kết quả; QC đạt + job tự duyệt → duyệt ảnh."""
        config = self.settings()
        try:
            name, prompt, char_names, master_tokens, panels = self.context(job)
            tokens = [job["image_token"]] + master_tokens[:7]
            with tempfile.TemporaryDirectory() as folder:
                files = []
                for n, token in enumerate(tokens):
                    found = self.store.image_file(token)
                    path = found[0] if found else None
                    if not path:
                        raise ValueError("Ảnh cần QC không còn trong thư viện." if n == 0 else "Ảnh Master đã mất khỏi thư viện.")
                    target = Path(folder) / f"{n + 1}.jpg"
                    target.write_bytes(to_jpeg(Path(path).read_bytes()))
                    files.append(str(target))
                question = build_prompt(job["kind"], name, prompt, char_names, panels)
                if config["provider"] in CLI_PROVIDERS:
                    answer = self.cli_run(config["provider"].replace("_cli", ""), question, folder,
                                          [Path(f).name for f in files], skill_text(QC_ROLE, CHECKLIST, OUTPUT))
                else:
                    answer = self.api.complete(config["provider"], question, files)
            report = parse_report(answer["answer"], config["min_score"])
        except Exception as error:  # API / ảnh / JSON lỗi: ghi lỗi, KHÔNG tự gọi lại
            with self.store.connect() as db:
                db.execute("UPDATE reference_qc SET status='error',error=?,provider=?,updated=? WHERE id=?",
                           (str(error)[:400] or "QC lỗi.", config["provider"], time.time(), job["id"]))
            return None
        with self.store.connect() as db:
            db.execute("""UPDATE reference_qc SET status='done',provider=?,model=?,verdict=?,score=?,issues=?,summary=?,fix_prompt=?,
                          error='',updated=? WHERE id=?""",
                       (config["provider"], str(answer.get("model") or "")[:80], report["verdict"], report["score"],
                        json.dumps(report["issues"], ensure_ascii=False), report["summary"], report["fix_prompt"], time.time(),
                        job["id"]))
        if job["auto_approve"] and report["verdict"] == "pass":
            self.approve(job)
        return report

    def approve(self, job):
        refs = self.store.references
        try:
            if job["kind"] == "character":
                self.store.characters.approve_asset(job["ref_id"])
            else:
                refs.approve_scene_ref(job["ref_id"])
        except ValueError:
            return False
        with self.store.connect() as db:
            db.execute("""UPDATE reference_tasks SET status='approved',phase='Đã duyệt (QC đạt)',updated=?
                          WHERE result_token=? AND status='candidate'""", (time.time(), job["image_token"]))
        refs.map_apply()
        return True
