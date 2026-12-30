"""Reference Studio: ảnh mở đầu riêng cho từng cảnh, hàng đợi tạo ảnh (Master nhân vật + ảnh cảnh) qua Muse và
Auto Mapper gắn ảnh vào prompt.

Nguyên tắc:
- Khóa chính là uuid hex. Mỗi cảnh có thêm mã đọc được (`code`, ví dụ SCENE_003) và khóa so khớp (`match_key`) để
  nhập lại kịch bản đã sửa / đổi thứ tự mà không lẫn ảnh giữa các cảnh. Số thứ tự chỉ để hiển thị.
- Mỗi nhân vật một ảnh Master (bảng character_assets sẵn có). Mỗi cảnh tối đa một ảnh cảnh đã duyệt (scene_refs).
  Ảnh cảnh mang "dấu vân tay" = prompt ảnh + Master đã duyệt của các nhân vật trong cảnh lúc tạo; đổi một trong hai
  thì ảnh cảnh thành "cũ" (stale) và không được gắn vào prompt nữa.
- Tác vụ tạo ảnh (reference_tasks) có request_key duy nhất theo nội dung: bấm lại không tạo trùng. Đã gửi lên Muse mà
  không chắc kết quả thì để trạng thái "uncertain": KHÔNG tự gửi lại; người dùng lấy ảnh từ cuộc trò chuyện hoặc
  xác nhận tạo lại.
- Dự án bật Reference Studio (projects.refs_enabled=1): prompt đang chờ của dự án chỉ được chạy khi jobs.images thật
  sự chứa ảnh cảnh đã duyệt + đủ Master của nhân vật trong cảnh (kiểm tra trong cùng giao dịch với bước nhận việc).
  Dự án không bật: hàng đợi chạy như trước.
"""
import hashlib
import json
import re
import time
import uuid
from pathlib import Path

from . import simple_prompt
from .simple_prompt import strip_header
from .characters import MAX_REFERENCE_IMAGES, character_code, check_id, text

from .reference_qc import SCHEMA as QC_SCHEMA, ReferenceQC  # noqa: E402

SCHEMA = """
CREATE TABLE IF NOT EXISTS scene_refs (
    id TEXT PRIMARY KEY, scene_id TEXT NOT NULL REFERENCES scenes(id) ON DELETE CASCADE,
    image_token TEXT NOT NULL, origin TEXT NOT NULL DEFAULT 'muse', prompt TEXT NOT NULL DEFAULT '',
    fingerprint TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'candidate', task_id TEXT,
    created REAL NOT NULL);
CREATE INDEX IF NOT EXISTS scene_refs_scene ON scene_refs(scene_id, created);
CREATE TABLE IF NOT EXISTS reference_tasks (
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    kind TEXT NOT NULL, target_id TEXT NOT NULL, prompt TEXT NOT NULL, inputs TEXT NOT NULL DEFAULT '[]',
    fingerprint TEXT NOT NULL DEFAULT '', request_key TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL DEFAULT 'waiting', phase TEXT NOT NULL DEFAULT 'Chờ tới lượt', progress INTEGER NOT NULL DEFAULT 0,
    attempts INTEGER NOT NULL DEFAULT 0, submitted INTEGER NOT NULL DEFAULT 0, account_id TEXT,
    source_url TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '', result_token TEXT,
    created REAL NOT NULL, updated REAL NOT NULL);
CREATE INDEX IF NOT EXISTS reference_tasks_status ON reference_tasks(status, created);
CREATE TABLE IF NOT EXISTS reference_runs (
    project_id TEXT PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
    state TEXT NOT NULL DEFAULT 'idle', auto_approve INTEGER NOT NULL DEFAULT 0,
    max_tasks INTEGER NOT NULL DEFAULT 200, created_tasks INTEGER NOT NULL DEFAULT 0,
    aspect TEXT NOT NULL DEFAULT '16:9', created REAL NOT NULL, updated REAL NOT NULL);
"""
SCHEMA += QC_SCHEMA
SCENE_COLUMNS = {
    "code": "TEXT NOT NULL DEFAULT ''",          # SCENE_001 (mã đọc được, ổn định qua sửa / đổi thứ tự)
    "match_key": "TEXT NOT NULL DEFAULT ''",     # khóa so khớp khi nhập lại: mã cảnh, không có thì băm nội dung prompt
    "title": "TEXT NOT NULL DEFAULT ''",
    "duration": "REAL",
    "ref_prompt": "TEXT NOT NULL DEFAULT ''",    # prompt ẢNH mở đầu (khác prompt video)
    "ref_prompt_manual": "INTEGER NOT NULL DEFAULT 0",  # 1 = người dùng tự sửa mô tả ảnh: nhập lại kịch bản không ghi đè
    "removed": "INTEGER NOT NULL DEFAULT 0",     # cảnh đã bị bỏ khỏi bản kịch bản mới (giữ để không mất liên kết job)
}
TASK_COLUMNS = {
    "engine": "TEXT NOT NULL DEFAULT 'muse'",     # công cụ đã tạo / đang tạo ảnh: muse | veo (Google Flow / Google API)
    "solo": "INTEGER NOT NULL DEFAULT 0",         # 1 = người dùng yêu cầu riêng ảnh này: chạy cả khi dự án chưa bật / tạm dừng
}
ENGINES = {"muse": "Muse", "veo": "Veo 3 (Google)"}
RUN_COLUMNS = {
    "queue_pos": "REAL",                          # thứ tự trong hàng chờ nhiều dự án (NULL = không xếp hàng)
    "queue_active": "INTEGER NOT NULL DEFAULT 0", # 1 = dự án đang tới lượt của hàng chờ
}
PROJECT_COLUMNS = {
    "refs_enabled": "INTEGER NOT NULL DEFAULT 0",
    "folder_key": "TEXT NOT NULL DEFAULT ''",
    # characters (mặc định): chỉ dùng ảnh Master của nhân vật, KHÔNG tạo ảnh từng cảnh — nhanh, đủ để gán nhân vật vào prompt.
    # full: tạo thêm ảnh mở đầu cho TỪNG cảnh (chậm: mấy trăm cảnh là mấy trăm ảnh).
    "refs_mode": "TEXT NOT NULL DEFAULT 'characters'",
}
REFS_MODES = ("characters", "full")
# Cột thêm vào jobs (qua migration của Store).
JOB_REF_COLUMNS = {
    "ref_images": "TEXT NOT NULL DEFAULT '[]'",  # ảnh Auto Mapper đã gắn (ảnh cảnh + Master); phần còn lại là ảnh riêng
    "ref_state": "TEXT NOT NULL DEFAULT ''",     # '' (không áp dụng) | ready | blocked
    "ref_note": "TEXT NOT NULL DEFAULT ''",
}
TASK_STATUSES = ("waiting", "running", "candidate", "approved", "error", "uncertain", "stale", "cancelled")
REF_PHASE = "Chờ ảnh tham chiếu: "
SCENE_CODE = re.compile(r"[A-Z0-9][A-Z0-9_]{0,39}")
ASPECTS = ("16:9", "9:16", "1:1", "4:3", "3:4")


def migrate(db):
    for table, columns in (("scenes", SCENE_COLUMNS), ("projects", PROJECT_COLUMNS), ("reference_runs", RUN_COLUMNS),
                           ("reference_tasks", TASK_COLUMNS)):
        have = {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}
        for name, declaration in columns.items():
            if name not in have:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")


def new_id():
    return uuid.uuid4().hex


def digest(*parts):
    return hashlib.sha1("\x1f".join(str(p) for p in parts).encode("utf-8"), usedforsecurity=False).hexdigest()


def scene_code(value):
    code = character_code(value) if str(value or "").strip() else ""
    return code if code and code != "NHAN_VAT" and SCENE_CODE.fullmatch(code) else ""


def loads(value, default=None):
    try:
        result = json.loads(value or "null")
    except (TypeError, ValueError):
        return default
    return default if result is None else result


# Theo hướng dẫn chính thức của Meta cho Muse Video 2 / Muse Image 2 (dev.meta.ai/docs/muse-video, meta-model-cookbook):
# ảnh tham chiếu tốt là SHEET NHÂN VẬT nhiều góc, ẢNH BỐI CẢNH và KHUNG HÌNH ĐẦU TIÊN; mỗi ảnh gọi tên @Image1, @Image2…
# theo đúng thứ tự đính kèm và nói rõ ảnh đó dùng để làm gì. Ảnh lưới nhiều khung không nằm trong các loại đó.
SHEET = ("Character sheet of ONE single animal, photographed like a BBC wildlife studio shot. Show the same individual "
         "several times side by side on one sheet, evenly spaced, at the same scale and in the same soft, even light: "
         "a full-body front view, a full-body 3/4 view, a full-body side view in profile facing left, a full-body back view "
         "and a close-up of the face. Every view is the same individual with the same fur or feather color, markings, "
         "size and age. Plain light gray seamless background. No text or labels.")


def character_prompt(row):
    """Prompt ảnh Master: MỘT sheet nhiều góc (trước, 3/4, nghiêng, sau, cận mặt) của cùng một cá thể, cùng tỉ lệ, cùng ánh sáng."""
    subject = text(row["image_prompt"]) or f"{row['name']}: {text(row['description']) or row['name']}"
    return f"{SHEET} The animal: {subject}"


def _scene_action(scene):
    return strip_header(text(scene["ref_prompt"]) or text(scene["prompt"], 3000))


def panel_count(scene):
    """Ảnh cảnh giờ là MỘT khung hình mở đầu (không còn lưới nhiều khung): luôn 1."""
    return 1


def scene_prompt(scene, characters):
    """Prompt ảnh tham chiếu cảnh (tiếng Anh): KHUNG HÌNH ĐẦU TIÊN của clip — một ảnh duy nhất, đúng bối cảnh, ánh sáng, vị trí
    nhân vật lúc clip bắt đầu. Video sau đó «mở ra từ @Image1» nên giống ảnh này nhất."""
    action = _scene_action(scene)
    steps = simple_prompt.beats(action)
    start = simple_prompt.intro(action) if steps else action
    first = steps[0].rstrip(". ") if steps else ""
    lines = ["Create the opening frame of a video clip: one single full-frame photograph showing one moment. "
             "Realistic like a BBC wildlife documentary, natural colors with no color cast, medium shot, the whole setting "
             "clearly visible."]
    if start:
        lines.append("The scene: " + start.rstrip(". ") + ".")
    if first:
        lines.append("The moment shown is the very start of the clip, just before this happens: " + first + ".")
    if characters:
        names = "; ".join(f"@Image{n} is the character sheet of {c['code']} ({c['name']})" for n, c in enumerate(characters, 1))
        lines.append(names + ". Keep each character exactly as in its sheet: same species, size, age, fur color and markings. "
                     "Give each character its own place in the frame. Only these characters, no other animals or people.")
    else:
        lines.append("Setting only, no animals or people unless the scene needs them.")
    lines.append("No text, no numbers, no logos.")
    return " ".join(lines)


def master_filename(code, name, original="muse-image.png"):
    """Tên tệp ảnh Master theo nhân vật: «MÃ - Tên.png» (bỏ ký tự không hợp lệ trong tên tệp)."""
    suffix = Path(str(original or "")).suffix.lower() if "." in str(original or "") else ".png"
    if suffix not in (".png", ".jpg", ".jpeg", ".webp"):
        suffix = ".png"
    label = " - ".join(x for x in (text(code, 40), text(name, 80)) if x)
    label = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", label).strip(" .") or "nhan-vat"
    return label + suffix


def video_legend(images, roles=None, characters=None):
    """Câu tiếng Anh gắn CUỐI prompt video, theo hướng dẫn Muse Video 2: gọi tên từng ảnh đính kèm @Image1… (phân biệt hoa/thường,
    đánh số theo thứ tự đính kèm, chỉ thẻ của ảnh thật sự gửi) và nói ảnh đó để làm gì — «The clip opens on @ImageN» cho khung
    mở đầu, «The whole scene takes place in @ImageN» cho bối cảnh, «Tên from @ImageN» cho sheet nhân vật. Viết câu khẳng định
    (tả điều muốn thấy), không viết câu cấm. Rỗng nếu không có ảnh."""
    images = [t for t in (images or []) if t]
    if not images:
        return ""
    roles = roles or {}
    characters = characters or {}
    if not roles:
        if len(images) == 1:
            return ("References: @Image1 is the opening frame. The clip opens on @Image1, matching its subject, setting, "
                    "framing, light and colors, and the action continues from there. Everything shown in @Image1 keeps "
                    "the same look, colors, markings and size for the whole clip, in the same light as @Image1.")
        tags = ", ".join(f"@Image{n}" for n in range(1, len(images) + 1))
        return (f"References, in the order attached: {tags}. The clip opens on @Image1, matching its setting, framing, light "
                f"and colors. Every character, product and place keeps exactly the look it has in {tags}: the same shape, "
                "colors, markings and size in every shot.")
    lines, sheets, opening = [], [], ""
    for n, token in enumerate(images, 1):
        role = roles.get(token, "")
        if role == "scene":
            opening = f"@Image{n}"
            lines.append(f"@Image{n}: the opening frame and the setting of this clip.")
        elif role.startswith("character:"):
            code = role.split(":", 1)[1]
            info = characters.get(token) or {}
            name = text(info.get("name")) or code
            look = text(info.get("description"), 300).rstrip(". ")
            lines.append(f"@Image{n}: character sheet of {name}" + (f", {look}" if look else "") + ".")
            sheets.append(f"{name} from @Image{n}")
        else:
            lines.append(f"@Image{n}: extra reference; what it shows keeps exactly this look.")
    out = []
    if opening:
        out.append(f"The clip opens on {opening}, matching its framing, light and colors, and the whole scene takes place in "
                   f"the place shown in {opening}.")
    if sheets:
        out.append(("; ".join(sheets)) + ": each character keeps exactly the look of its own sheet in every shot, with the "
                   "same species, body size, age, fur color and markings as in the sheet, each one a separate individual.")
    return " ".join(out) + " References: " + " ".join(lines)


class ReferenceStudio:
    def __init__(self, store):
        self.store = store
        self.qc = ReferenceQC(store)

    # ================= Đọc =================
    def scene_characters(self, db, scene_id):
        return [dict(row) for row in db.execute(
            """SELECT c.id,c.code,c.name,c.approved_asset_id,a.image_token AS master_token FROM scene_characters sc
               JOIN characters c ON c.id=sc.character_id LEFT JOIN character_assets a ON a.id=c.approved_asset_id
               WHERE sc.scene_id=? ORDER BY sc.rowid""", (scene_id,))]

    def scene_fingerprint(self, db, scene, characters=None):
        characters = self.scene_characters(db, scene["id"]) if characters is None else characters
        return digest(text(scene["ref_prompt"]) or text(scene["prompt"], 3000),
                      *sorted(f"{c['code']}:{c['approved_asset_id'] or ''}" for c in characters))

    def approved_ref(self, db, scene_id):
        row = db.execute("SELECT * FROM scene_refs WHERE scene_id=? AND status='approved' ORDER BY created DESC LIMIT 1",
                         (scene_id,)).fetchone()
        return dict(row) if row else None

    def mode(self, db, project_id):
        row = db.execute("SELECT refs_mode FROM projects WHERE id=?", (project_id,)).fetchone()
        return row["refs_mode"] if row and row["refs_mode"] in REFS_MODES else "characters"

    def set_mode(self, project_id, mode):
        """characters = chỉ gán ảnh nhân vật (không tạo ảnh cảnh); full = tạo thêm ảnh từng cảnh. Gán lại prompt ngay."""
        check_id(project_id, "Dự án")
        if mode not in REFS_MODES:
            raise ValueError("Chế độ ảnh tham chiếu không hợp lệ.")
        now = time.time()
        with self.store.connect() as db:
            if db.execute("UPDATE projects SET refs_mode=?,updated=? WHERE id=?", (mode, now, project_id)).rowcount != 1:
                raise ValueError("Không tìm thấy dự án.")
            if mode == "characters":  # bỏ các tác vụ ảnh cảnh chưa gửi: không tốn lượt Muse cho ảnh không dùng
                db.execute("""UPDATE reference_tasks SET status='cancelled',phase='Chỉ gán nhân vật: không tạo ảnh cảnh',updated=?
                              WHERE project_id=? AND kind='scene' AND status='waiting'""", (now, project_id))
        self.map_apply(project_id)
        return mode

    def token_ok(self, token):
        return bool(token) and bool(self.store.image_file(token))

    def requirement(self, db, scene_id, override=None):
        """Ảnh bắt buộc của một cảnh: {tokens: [ảnh cảnh, Master...], reasons: [...], roles: {token: vai trò}}."""
        scene = db.execute("SELECT * FROM scenes WHERE id=?", (scene_id,)).fetchone()
        if not scene:
            return {"tokens": [], "reasons": ["Cảnh gốc đã bị xóa"], "roles": {}}
        characters = self.scene_characters(db, scene_id)
        if override:
            rows = {row["id"]: dict(row) for row in db.execute(
                f"""SELECT c.id,c.code,c.name,c.approved_asset_id,a.image_token AS master_token FROM characters c
                    LEFT JOIN character_assets a ON a.id=c.approved_asset_id WHERE c.id IN ({','.join('?' * len(override))})""",
                list(override))}
            characters = [rows[c] for c in override if c in rows]
        reasons, tokens, roles = [], [], {}
        ref = self.approved_ref(db, scene_id)
        fingerprint = self.scene_fingerprint(db, scene, self.scene_characters(db, scene_id))
        if self.mode(db, scene["project_id"]) == "characters":
            pass  # chỉ gán nhân vật: cảnh không cần ảnh riêng
        elif not ref:
            reasons.append("Chờ ảnh cảnh")
        elif ref["fingerprint"] != fingerprint:
            reasons.append("Ảnh cảnh cũ (Master hoặc prompt ảnh đã đổi)")
        elif not self.token_ok(ref["image_token"]):
            reasons.append("Ảnh cảnh đã mất khỏi thư viện")
        else:
            tokens.append(ref["image_token"])
            roles[ref["image_token"]] = "scene"
        missing = [c["code"] for c in characters if not self.token_ok(c["master_token"])]
        if missing:
            reasons.append("Chờ Master: " + ", ".join(missing[:4]) + ("…" if len(missing) > 4 else ""))
        for c in characters:
            if self.token_ok(c["master_token"]) and c["master_token"] not in roles:
                tokens.append(c["master_token"])
                roles[c["master_token"]] = "character:" + c["code"]
        return {"tokens": tokens, "reasons": reasons, "roles": roles}

    def job_check(self, db, job):
        """None nếu prompt không thuộc dự án bật Reference Studio. Ngược lại {ready, reason, tokens, own}."""
        if not job["scene_id"]:
            return None
        project = db.execute("""SELECT p.refs_enabled FROM scenes s JOIN projects p ON p.id=s.project_id
                                WHERE s.id=?""", (job["scene_id"],)).fetchone()
        if not project or not project["refs_enabled"]:
            return None
        override = [c for c in loads(job["character_ids"], []) if isinstance(c, str) and re.fullmatch(r"[a-f0-9]{32}", c)]
        need = self.requirement(db, job["scene_id"], override)
        images = loads(job["images"], [])
        previous = set(loads(job["ref_images"], []))
        own = [t for t in images if t not in previous and t not in need["tokens"]]
        reasons = list(need["reasons"])
        if not reasons:
            absent = [t for t in need["tokens"] if t not in images]
            if absent:
                reasons.append(f"Chưa gắn đủ ảnh ({len(need['tokens']) - len(absent)}/{len(need['tokens'])})")
            elif len(images) > MAX_REFERENCE_IMAGES:
                reasons.append(f"Vượt {MAX_REFERENCE_IMAGES} ảnh")
            elif any(not self.token_ok(t) for t in images):
                reasons.append("Có ảnh đã mất khỏi thư viện")
        return {"ready": not reasons, "reason": "; ".join(reasons), "tokens": need["tokens"], "own": own,
                "roles": need["roles"]}

    def legend_for(self, job):
        """Câu gọi tên ảnh đính kèm (@Image1…) cho prompt video của tác vụ: ảnh cảnh = khung mở đầu, Master = sheet nhân vật,
        ảnh tự gắn = tham chiếu riêng. Lỗi đọc dữ liệu thì vẫn trả câu chung theo số ảnh (không chặn việc tạo video)."""
        images = job.get("images") if isinstance(job, dict) else None
        images = loads(images, []) if isinstance(images, str) else list(images or [])
        if not images:
            return ""
        roles, characters = {}, {}
        try:
            with self.store.connect() as db:
                row = db.execute("SELECT * FROM jobs WHERE id=?", (job.get("id"),)).fetchone()
                tokens = loads(row["images"], []) if row else []
                # lúc chạy jobs.images đã thành đường dẫn tệp; vai trò tra theo mã ảnh trong CSDL (cùng thứ tự đính kèm)
                if len(tokens) == len(images):
                    images = tokens
                check = self.job_check(db, row) if row and images == tokens else None
                if check:
                    roles = {t: r for t, r in check["roles"].items() if t in images}
                    codes = [r.split(":", 1)[1] for r in roles.values() if r.startswith("character:")]
                    if codes:
                        found = {c["code"]: dict(c) for c in db.execute(
                            f"""SELECT c.code,c.name,c.description FROM characters c JOIN scenes s ON s.project_id=c.project_id
                                WHERE s.id=? AND c.code IN ({','.join('?' * len(codes))})""", [row["scene_id"], *codes])}
                        for token, role in roles.items():
                            if role.startswith("character:") and role.split(":", 1)[1] in found:
                                characters[token] = found[role.split(":", 1)[1]]
        except Exception:
            roles, characters = {}, {}
        if roles:
            roles = {t: roles.get(t, "own") for t in images}
        return video_legend(images, roles, characters)

    def blocked(self, db):
        """{job_id: lý do} của prompt đang chờ thuộc dự án bật Reference Studio mà CHƯA đủ ảnh thật trong jobs.images.
        Gọi trong giao dịch nhận việc của Store.claim (không có khoảng hở giữa kiểm tra và giao cho Muse)."""
        rows = db.execute("""SELECT j.id,j.scene_id,j.images,j.ref_images,j.character_ids FROM jobs j
                             JOIN scenes s ON s.id=j.scene_id JOIN projects p ON p.id=s.project_id
                             WHERE j.status='waiting' AND p.refs_enabled=1""").fetchall()
        result = {}
        for job in rows:
            check = self.job_check(db, job)
            if check and not check["ready"]:
                result[job["id"]] = check["reason"]
        return result

    # ================= Auto Mapper =================
    def map_apply(self, project_id=None, job_ids=None):
        """Gắn ảnh cảnh + Master vào mọi prompt ĐANG CHỜ đủ điều kiện (một giao dịch). Giữ ảnh riêng / ảnh cố định của
        prompt; không đụng prompt đang chạy / đã xong; không cắt ảnh bắt buộc — vượt 10 ảnh thì để bị chặn và báo."""
        updated, blocked = 0, []
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            query = """SELECT j.id,j.batch,j.ordinal,j.folder,j.scene_id,j.images,j.ref_images,j.character_ids,j.generation_mode,
                              j.ref_state,j.ref_note FROM jobs j JOIN scenes s ON s.id=j.scene_id
                       JOIN projects p ON p.id=s.project_id WHERE j.status='waiting' AND p.refs_enabled=1"""
            params = []
            if project_id:
                query += " AND p.id=?"
                params.append(check_id(project_id, "Dự án"))
            rows = db.execute(query + " ORDER BY j.created,j.rowid", params).fetchall()
            wanted = set(job_ids or [])
            now = time.time()
            for job in rows:
                if wanted and job["id"] not in wanted:
                    continue
                check = self.job_check(db, job)
                name = f"{job['folder'] or 'Dự án'} · Prompt {job['ordinal'] + 1}"
                need = check["tokens"]
                merged = list(dict.fromkeys(need + check["own"]))
                reason = ""
                if check["reason"] and not check["reason"].startswith("Chưa gắn đủ ảnh"):
                    reason = check["reason"]
                elif len(merged) > MAX_REFERENCE_IMAGES:
                    reason = (f"{len(need)} ảnh bắt buộc + {len(check['own'])} ảnh riêng = {len(merged)} ảnh, vượt "
                              f"{MAX_REFERENCE_IMAGES}. Bỏ bớt ảnh riêng của prompt này.")
                if reason:
                    blocked.append({"id": job["id"], "name": name, "reason": reason})
                    if job["ref_state"] != "blocked" or job["ref_note"] != reason:
                        db.execute("UPDATE jobs SET ref_state='blocked',ref_note=?,updated=? WHERE id=? AND status='waiting'",
                                   (reason, now, job["id"]))
                    continue
                images = loads(job["images"], [])
                if images == merged and job["ref_state"] == "ready" and loads(job["ref_images"], []) == need:
                    continue
                db.execute("""UPDATE jobs SET images=?,ref_images=?,generation_mode='image',ref_state='ready',ref_note='',
                              images_origin=CASE WHEN ?=0 THEN 'auto' ELSE images_origin END,updated=?
                              WHERE id=? AND status='waiting'""",
                           (json.dumps(merged), json.dumps(need), len(check["own"]), now, job["id"]))
                updated += 1
        return {"updated": updated, "blocked": blocked}

    def map_preview(self, project_id):
        """Bảng Prompt/Scene → ảnh: không ghi gì."""
        check_id(project_id, "Dự án")
        out = []
        with self.store.connect() as db:
            scenes = db.execute("SELECT * FROM scenes WHERE project_id=? AND removed=0 ORDER BY ordinal,rowid",
                                (project_id,)).fetchall()
            for scene in scenes:
                need = self.requirement(db, scene["id"])
                jobs = []
                for job in db.execute("""SELECT id,status,images,ref_images,character_ids,scene_id,ref_state,ref_note,
                                         generation_mode,ordinal,folder FROM jobs WHERE scene_id=? ORDER BY created""", (scene["id"],)):
                    check = self.job_check(db, job)
                    images = loads(job["images"], [])
                    jobs.append({"id": job["id"], "name": f"Prompt {job['ordinal'] + 1}", "status": job["status"],
                                 "images": images, "mode": job["generation_mode"],
                                 "ready": bool(check and check["ready"]), "reason": check["reason"] if check else "",
                                 "own": check["own"] if check else images})
                out.append({"scene_id": scene["id"], "code": scene["code"], "title": scene["title"],
                            "ordinal": scene["ordinal"], "tokens": need["tokens"], "roles": need["roles"],
                            "reasons": need["reasons"], "jobs": jobs})
        return out

    # ================= Nhập kịch bản =================
    def sync_workflow(self, name, data, folder_key="", base_dir=None):
        """Nhập / nhập lại kết quả workflow vào MỘT dự án (theo folder_key). Cảnh so khớp bằng mã cảnh (scene_code), không
        có mã thì bằng nội dung prompt — KHÔNG bằng số thứ tự. Cảnh mất khỏi bản mới được đánh dấu removed (giữ liên kết
        prompt cũ). Ảnh có sẵn của workflow (characters[].image, scenes[].scene_ref.image) được nhập và duyệt.
        Trả về {project_id, scene_ids (theo thứ tự cảnh của data), characters, created}."""
        registry = self.store.characters
        scenes = data.get("scenes") or []
        if not scenes:
            raise ValueError("Kết quả không có cảnh nào.")
        with self.store.connect() as db:
            row = db.execute("SELECT id FROM projects WHERE folder_key=? AND folder_key!='' ORDER BY updated DESC LIMIT 1",
                             (folder_key,)).fetchone() if folder_key else None
        created = row is None
        project_id = registry.create_project(name) if created else row["id"]
        now = time.time()
        # Nhân vật: thêm mới theo mã; nhân vật đã có (chưa khóa, còn nháp) được cập nhật mô tả / prompt ảnh.
        with self.store.connect() as db:
            existing = {r["code"]: dict(r) for r in db.execute("SELECT * FROM characters WHERE project_id=?", (project_id,))}
        by_code = {}
        for item in data.get("characters") or []:
            label = text(item.get("name") or item.get("code"), 200)
            if not label:
                continue
            code = character_code(item.get("code") or label)
            old = existing.get(code)
            if old:
                by_code[code] = old["id"]
                if old["status"] == "draft" and not old["locked"]:
                    registry.update_character(old["id"], label, item.get("description") or old["description"],
                                              item.get("image_prompt") or old["image_prompt"])
                continue
            made = registry.add_character(project_id, label, item.get("description") or "", item.get("image_prompt") or "", code)
            by_code[code] = by_code[made["code"]] = made["id"]
        for code, old in existing.items():
            by_code.setdefault(code, old["id"])
        # Cảnh
        keys, codes_seen = [], set()
        for index, scene in enumerate(scenes):
            code = scene_code(scene.get("scene_code"))
            if code in codes_seen:
                code = ""  # mã trùng trong bản sửa (sao chép cảnh): cảnh sau coi như cảnh mới
            codes_seen.add(code)
            key = ("C:" + code) if code else ("H:" + digest(" ".join(str(scene.get("prompt") or "").split()))[:16])
            keys.append((code, key))
        scene_ids = []
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = {r["match_key"]: dict(r) for r in db.execute(
                "SELECT * FROM scenes WHERE project_id=? AND match_key!=''", (project_id,))}
            used_codes = {r["code"] for r in db.execute("SELECT code FROM scenes WHERE project_id=? AND code!=''", (project_id,))}
            taken = set()
            for index, (scene, (code, key)) in enumerate(zip(scenes, keys)):
                old = current.get(key) if key not in taken else None
                taken.add(key)
                ref = scene.get("scene_ref") if isinstance(scene.get("scene_ref"), dict) else {}
                values = dict(ordinal=index, prompt=text(scene.get("prompt"), 20000), title=text(scene.get("title"), 200),
                              duration=scene.get("duration"), ref_prompt=text(ref.get("prompt"), 5000))
                if old:
                    if old["ref_prompt_manual"]:
                        values["ref_prompt"] = old["ref_prompt"]
                    db.execute("""UPDATE scenes SET ordinal=?,prompt=?,title=?,duration=?,ref_prompt=?,removed=0,updated=?
                                  WHERE id=?""", (values["ordinal"], values["prompt"], values["title"], values["duration"],
                                                   values["ref_prompt"], now, old["id"]))
                    scene_ids.append(old["id"])
                    continue
                if not code:
                    number = index + 1
                    code = f"SCENE_{number:03d}"
                    while code in used_codes:
                        number += 1
                        code = f"SCENE_{number:03d}"
                used_codes.add(code)
                scene_id = new_id()
                db.execute("""INSERT INTO scenes(id,project_id,ordinal,prompt,source,code,match_key,title,duration,ref_prompt,
                              created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                           (scene_id, project_id, index, values["prompt"], "workflow:" + str(name)[:80], code,
                            key, values["title"], values["duration"], values["ref_prompt"],
                            now, now))
                scene_ids.append(scene_id)
            keep = set(scene_ids)
            for row in db.execute("SELECT id FROM scenes WHERE project_id=? AND removed=0", (project_id,)).fetchall():
                if row["id"] not in keep:
                    db.execute("UPDATE scenes SET removed=1,updated=? WHERE id=?", (now, row["id"]))
            db.execute("UPDATE projects SET folder_key=?,updated=? WHERE id=?", (folder_key or "", now, project_id))
            manual = {r["id"] for r in db.execute("SELECT id FROM scenes WHERE project_id=? AND manual_characters=1", (project_id,))}
        for scene_id, scene in zip(scene_ids, scenes):
            if scene_id in manual:
                continue
            wanted = [by_code[character_code(c)] for c in scene.get("characters") or [] if character_code(c) in by_code]
            registry.set_scene_characters(scene_id, list(dict.fromkeys(wanted)), source="ai")
        imported = self.import_workflow_scene_images(project_id, scene_ids, scenes, base_dir)
        return {"project_id": project_id, "scene_ids": scene_ids, "characters": len(set(by_code.values())),
                "created": created, "scene_images": imported}

    def import_workflow_scene_images(self, project_id, scene_ids, scenes, base_dir):
        """scenes[].scene_ref.image (đường dẫn tương đối trong thư mục kết quả): nhập làm ảnh cảnh đã duyệt nếu cảnh
        chưa có ảnh cảnh còn hiệu lực. Chỉ nhận file nằm trong base_dir; ảnh hỏng / ngoài thư mục bị bỏ qua."""
        if not base_dir:
            return 0
        from pathlib import Path
        base = Path(base_dir).resolve()
        count = 0
        for scene_id, scene in zip(scene_ids, scenes):
            ref = scene.get("scene_ref") if isinstance(scene.get("scene_ref"), dict) else {}
            if not ref.get("image"):
                continue
            try:
                path = (base / str(ref["image"])).resolve()
                if not path.is_relative_to(base) or not path.is_file() or path.stat().st_size > 10_000_000:
                    continue
                with self.store.connect() as db:
                    scene_row = db.execute("SELECT * FROM scenes WHERE id=?", (scene_id,)).fetchone()
                    current = self.approved_ref(db, scene_id)
                    if current and current["fingerprint"] == self.scene_fingerprint(db, scene_row):
                        continue
                token = self.store.media.add_image(path.read_bytes(), path.name, source="imported")[0]["id"]
                self.add_scene_ref(scene_id, token, "workflow", approve=True)
                count += 1
            except (OSError, ValueError):
                continue
        return count

    # ================= Ảnh cảnh =================
    def add_scene_ref(self, scene_id, token, origin="upload", prompt="", approve=False, task_id=None):
        check_id(scene_id, "Cảnh")
        if origin not in ("muse", "flow", "google", "workflow", "upload", "library"):
            raise ValueError("Nguồn ảnh không hợp lệ.")
        if not self.token_ok(token):
            raise ValueError("Ảnh không còn tồn tại hoặc không hợp lệ.")
        ref_id = new_id()
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            scene = db.execute("SELECT * FROM scenes WHERE id=?", (scene_id,)).fetchone()
            if not scene:
                raise ValueError("Không tìm thấy cảnh.")
            fingerprint = self.scene_fingerprint(db, scene)
            db.execute("""INSERT INTO scene_refs(id,scene_id,image_token,origin,prompt,fingerprint,status,task_id,created)
                          VALUES(?,?,?,?,?,?,'candidate',?,?)""",
                       (ref_id, scene_id, token, origin, text(prompt, 5000), fingerprint, task_id, time.time()))
        if approve:
            self.approve_scene_ref(ref_id)
        return ref_id

    def approve_scene_ref(self, ref_id):
        """Chọn ảnh làm ảnh cảnh chính (ảnh cũ thành ứng viên). Dấu vân tay tính lại theo Master hiện tại của cảnh:
        người dùng duyệt nghĩa là chấp nhận ảnh này cho bộ Master đang có."""
        check_id(ref_id, "Ảnh cảnh")
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            ref = db.execute("SELECT * FROM scene_refs WHERE id=?", (ref_id,)).fetchone()
            if not ref:
                raise ValueError("Không tìm thấy ảnh cảnh.")
            scene = db.execute("SELECT * FROM scenes WHERE id=?", (ref["scene_id"],)).fetchone()
            missing = [c["code"] for c in self.scene_characters(db, scene["id"]) if not c["approved_asset_id"]]
            if missing:
                raise ValueError("Duyệt Master cho " + ", ".join(missing) + " trước khi duyệt ảnh cảnh có nhân vật đó.")
            db.execute("UPDATE scene_refs SET status='candidate' WHERE scene_id=? AND status='approved'", (scene["id"],))
            db.execute("UPDATE scene_refs SET status='approved',fingerprint=? WHERE id=?",
                       (self.scene_fingerprint(db, scene), ref_id))
            if ref["task_id"]:
                db.execute("UPDATE reference_tasks SET status='approved',updated=? WHERE id=?", (time.time(), ref["task_id"]))
        self.map_apply()
        return True

    def set_scene_ref_prompt(self, scene_id, prompt):
        check_id(scene_id, "Cảnh")
        with self.store.connect() as db:
            value = text(prompt, 5000)
            if db.execute("UPDATE scenes SET ref_prompt=?,ref_prompt_manual=?,updated=? WHERE id=?",
                          (value, int(bool(value)), time.time(), scene_id)).rowcount != 1:
                raise ValueError("Không tìm thấy cảnh.")
        self.map_apply()

    # ================= Kế hoạch & hàng đợi tạo ảnh =================
    def run(self, db, project_id):
        row = db.execute("SELECT * FROM reference_runs WHERE project_id=?", (project_id,)).fetchone()
        return dict(row) if row else {"project_id": project_id, "state": "idle", "auto_approve": 0, "max_tasks": 200,
                                      "created_tasks": 0, "aspect": "16:9"}

    def chosen_accounts(self, db=None):
        """Tài khoản Muse người dùng chọn để tạo ảnh tham chiếu (rỗng = mọi tài khoản đang bật). Bỏ id không còn tồn tại."""
        ids = self.store.setting("reference_accounts", [])
        if not isinstance(ids, list):
            return []
        ids = [i for i in ids if isinstance(i, str) and re.fullmatch(r"[a-f0-9]{32}", i)]
        if ids and db is not None:
            known = {r[0] for r in db.execute(f"SELECT id FROM accounts WHERE id IN ({','.join('?' * len(ids))})", ids)}
            ids = [i for i in ids if i in known]
        return ids

    def set_accounts(self, ids):
        if not isinstance(ids, list) or any(not isinstance(i, str) or not re.fullmatch(r"[a-f0-9]{32}", i) for i in ids):
            raise ValueError("Danh sách tài khoản không hợp lệ.")
        ids = list(dict.fromkeys(ids))
        with self.store.connect() as db:
            known = {r[0] for r in db.execute("SELECT id FROM accounts")}
        if any(i not in known for i in ids):
            raise ValueError("Có tài khoản không còn trong danh sách. Làm mới rồi chọn lại.")
        self.store.save_setting("reference_accounts", ids)
        return ids

    @staticmethod
    def check_options(options):
        """(max_tasks, aspect, auto_approve) từ tùy chọn người dùng; sai thì ValueError."""
        options = options if isinstance(options, dict) else {}
        max_tasks = options.get("max_tasks", 200)
        if not isinstance(max_tasks, int) or isinstance(max_tasks, bool) or not 1 <= max_tasks <= 2000:
            raise ValueError("Giới hạn số ảnh mỗi lượt phải từ 1 đến 2.000.")
        aspect = options.get("aspect") or "16:9"
        if aspect not in ASPECTS:
            raise ValueError("Tỉ lệ ảnh không hợp lệ.")
        return max_tasks, aspect, 1 if options.get("auto_approve") is True else 0

    def start(self, project_id, options=None):
        """Bật Reference Studio cho dự án và bắt đầu nhận tác vụ tạo ảnh (chỉ tạo ảnh; không chạy video)."""
        check_id(project_id, "Dự án")
        max_tasks, aspect, auto = self.check_options(options)
        now = time.time()
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM projects WHERE id=?", (project_id,)).fetchone():
                raise ValueError("Không tìm thấy dự án.")
            db.execute("UPDATE projects SET refs_enabled=1,updated=? WHERE id=?", (now, project_id))
            db.execute("""INSERT INTO reference_runs(project_id,state,auto_approve,max_tasks,created_tasks,aspect,created,updated)
                          VALUES(?, 'running', ?, ?, 0, ?, ?, ?) ON CONFLICT(project_id) DO UPDATE SET state='running',
                          auto_approve=excluded.auto_approve,max_tasks=excluded.max_tasks,created_tasks=0,
                          aspect=excluded.aspect,updated=excluded.updated""", (project_id, auto, max_tasks, aspect, now, now))
        planned = self.plan(project_id)
        self.map_apply(project_id)
        return planned

    # ---------- hàng chờ nhiều dự án: chạy lần lượt từng dự án ----------
    def start_queue(self, project_ids, options=None):
        """Xếp các dự án đã chọn vào hàng chờ theo đúng thứ tự: dự án đầu chạy ngay, dự án sau chờ lượt; dự án đang chạy hết
        ảnh cần tạo thì tự sang dự án kế tiếp (ảnh chờ duyệt của dự án trước vẫn tiếp tục khi bạn duyệt)."""
        if not isinstance(project_ids, list) or not project_ids:
            raise ValueError("Chọn ít nhất một dự án.")
        ids = list(dict.fromkeys(project_ids))
        for pid in ids:
            check_id(pid, "Dự án")
        max_tasks, aspect, auto = self.check_options(options)
        now = time.time()
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            known = {r[0] for r in db.execute(f"SELECT id FROM projects WHERE id IN ({','.join('?' * len(ids))})", ids)}
            if len(known) != len(ids):
                raise ValueError("Có dự án không còn tồn tại. Làm mới rồi chọn lại.")
            last = db.execute("SELECT max(queue_pos) FROM reference_runs WHERE queue_pos IS NOT NULL").fetchone()[0] or 0
            for i, pid in enumerate(ids):
                db.execute("UPDATE projects SET refs_enabled=1,updated=? WHERE id=?", (now, pid))
                db.execute("""INSERT INTO reference_runs(project_id,state,auto_approve,max_tasks,created_tasks,aspect,created,updated,
                              queue_pos,queue_active) VALUES(?, 'queued', ?, ?, 0, ?, ?, ?, ?, 0) ON CONFLICT(project_id) DO UPDATE
                              SET state='queued',auto_approve=excluded.auto_approve,max_tasks=excluded.max_tasks,created_tasks=0,
                              aspect=excluded.aspect,updated=excluded.updated,queue_pos=excluded.queue_pos,queue_active=0""",
                           (pid, auto, max_tasks, aspect, now, now, max(last, now) + i + 1))
        self.advance_queue()
        return self.queue()

    def cancel_queue(self):
        """Bỏ các dự án đang chờ lượt (dự án đang chạy vẫn chạy tiếp; tạm dừng riêng ở dự án đó nếu muốn)."""
        with self.store.connect() as db:
            n = db.execute("""UPDATE reference_runs SET state='paused',queue_pos=NULL,queue_active=0,updated=?
                              WHERE state='queued'""", (time.time(),)).rowcount
        return n

    def advance_queue(self):
        """Dự án đang tới lượt đã hết ảnh chờ / đang tạo → xong lượt; chưa có dự án tới lượt → mở dự án chờ đầu tiên."""
        with self.store.connect() as db:
            head = db.execute("SELECT * FROM reference_runs WHERE queue_active=1 ORDER BY queue_pos LIMIT 1").fetchone()
        if head:
            if head["state"] != "running":
                return  # dự án đang tới lượt bị tạm dừng: cả hàng chờ dừng theo
            try:
                self.plan(head["project_id"])
            except ValueError:
                pass
            with self.store.connect() as db:
                active = db.execute("""SELECT count(*) FROM reference_tasks WHERE project_id=? AND status IN ('waiting','running')""",
                                    (head["project_id"],)).fetchone()[0]
                if active:
                    return
                db.execute("UPDATE reference_runs SET queue_active=0,updated=? WHERE project_id=?", (time.time(), head["project_id"]))
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            nxt = db.execute("SELECT project_id FROM reference_runs WHERE state='queued' ORDER BY queue_pos LIMIT 1").fetchone()
            if not nxt:
                return
            db.execute("UPDATE reference_runs SET state='running',queue_active=1,updated=? WHERE project_id=?",
                       (time.time(), nxt["project_id"]))
        self.plan(nxt["project_id"])
        self.map_apply(nxt["project_id"])

    def queue(self):
        """Các dự án trong hàng chờ, theo thứ tự, kèm trạng thái dễ hiểu và số ảnh."""
        with self.store.connect() as db:
            rows = db.execute("""SELECT r.*, p.name FROM reference_runs r JOIN projects p ON p.id=r.project_id
                                 WHERE r.queue_pos IS NOT NULL ORDER BY r.queue_pos""").fetchall()
            out, waiting_no = [], 0
            for r in rows:
                counts = {k: 0 for k in TASK_STATUSES}
                for c in db.execute("SELECT status,count(*) n FROM reference_tasks WHERE project_id=? GROUP BY status",
                                    (r["project_id"],)):
                    counts[c["status"]] = c["n"]
                busy = counts["waiting"] + counts["running"]
                if r["state"] == "queued":
                    waiting_no += 1
                    status, text = "queued", f"Chờ lượt #{waiting_no}"
                elif r["state"] == "paused":
                    status, text = "paused", "Tạm dừng"
                elif r["queue_active"]:
                    status, text = "running", f"Đang tạo ảnh · còn {busy} ảnh"
                elif counts["candidate"] or counts["uncertain"] or counts["error"]:
                    status, text = "review", "Xong lượt · " + " · ".join(x for x in (
                        f"{counts['candidate']} ảnh chờ duyệt" if counts["candidate"] else "",
                        f"{counts['error'] + counts['uncertain']} ảnh cần xem" if counts["error"] or counts["uncertain"] else "") if x)
                else:
                    status, text = "done", "Xong"
                done = counts["approved"] + counts["candidate"]
                total = done + busy + counts["error"] + counts["uncertain"]
                out.append({"project_id": r["project_id"], "name": r["name"], "status": status, "text": text,
                            "done": done, "total": total, "counts": counts})
        return out

    def set_state(self, project_id, state):
        check_id(project_id, "Dự án")
        if state not in ("running", "paused"):
            raise ValueError("Trạng thái không hợp lệ.")
        with self.store.connect() as db:
            if db.execute("UPDATE reference_runs SET state=?,updated=? WHERE project_id=?",
                          (state, time.time(), project_id)).rowcount != 1:
                raise ValueError("Dự án chưa bắt đầu tạo ảnh tham chiếu.")
            if state == "paused":
                db.execute("UPDATE reference_tasks SET solo=0 WHERE project_id=? AND status='waiting'", (project_id,))
        if state == "running":
            self.plan(project_id)

    def set_enabled(self, project_id, enabled):
        check_id(project_id, "Dự án")
        with self.store.connect() as db:
            if db.execute("UPDATE projects SET refs_enabled=?,updated=? WHERE id=?",
                          (int(bool(enabled)), time.time(), project_id)).rowcount != 1:
                raise ValueError("Không tìm thấy dự án.")
            if not enabled:
                db.execute("""UPDATE jobs SET ref_state='',ref_note='' WHERE status='waiting'
                              AND scene_id IN (SELECT id FROM scenes WHERE project_id=?)""", (project_id,))
        if enabled:
            self.map_apply(project_id)

    def plan(self, project_id):
        """Tạo tác vụ còn thiếu: Master cho nhân vật chưa có ảnh duyệt; ảnh cảnh cho cảnh chưa có ảnh còn hiệu lực VÀ đã đủ
        Master. Không tạo trùng (request_key theo nội dung), không vượt giới hạn số ảnh của lượt. Trả về thống kê."""
        check_id(project_id, "Dự án")
        now = time.time()
        added = {"character": 0, "scene": 0}
        waiting_masters = 0
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            run = self.run(db, project_id)
            room = max(0, run["max_tasks"] - run["created_tasks"])
            active = {(r["kind"], r["target_id"]) for r in db.execute(
                """SELECT kind,target_id FROM reference_tasks WHERE project_id=?
                   AND status IN ('waiting','running','candidate','uncertain','error')""", (project_id,))}

            def add(kind, target, prompt, inputs, fingerprint):
                nonlocal room
                if room <= 0 or (kind, target) in active:
                    return
                key = digest(project_id, kind, target, fingerprint)
                if db.execute("SELECT 1 FROM reference_tasks WHERE request_key=?", (key,)).fetchone():
                    return  # đã có tác vụ cho đúng nội dung này (kể cả đã xong / đã hủy): không tạo lại
                db.execute("""INSERT INTO reference_tasks(id,project_id,kind,target_id,prompt,inputs,fingerprint,request_key,
                              created,updated) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                           (new_id(), project_id, kind, target, prompt, json.dumps(inputs), fingerprint, key, now, now))
                active.add((kind, target))
                added[kind] += 1
                room -= 1

            for char in db.execute("SELECT * FROM characters WHERE project_id=? ORDER BY created,rowid", (project_id,)).fetchall():
                if char["approved_asset_id"] or char["locked"]:
                    continue
                prompt = character_prompt(char)
                add("character", char["id"], prompt, [], digest(prompt))
            scene_rows = [] if self.mode(db, project_id) == "characters" else db.execute(
                "SELECT * FROM scenes WHERE project_id=? AND removed=0 ORDER BY ordinal,rowid", (project_id,)).fetchall()
            for scene in scene_rows:
                characters = self.scene_characters(db, scene["id"])
                fingerprint = self.scene_fingerprint(db, scene, characters)
                ref = self.approved_ref(db, scene["id"])
                if ref and ref["fingerprint"] == fingerprint and self.token_ok(ref["image_token"]):
                    continue
                if any(not self.token_ok(c["master_token"]) for c in characters):
                    waiting_masters += 1  # chờ Master đã duyệt; không tạo ảnh cảnh chứa nhân vật chưa có Master
                    continue
                # Tác vụ ảnh cảnh cũ (khác dấu vân tay) chưa gửi: hủy để tạo bản mới đúng Master hiện tại.
                db.execute("""UPDATE reference_tasks SET status='stale',phase='Master / prompt ảnh đã đổi',updated=?
                              WHERE project_id=? AND kind='scene' AND target_id=? AND status='waiting' AND fingerprint!=?""",
                           (now, project_id, scene["id"], fingerprint))
                if not db.execute("""SELECT 1 FROM reference_tasks WHERE kind='scene' AND target_id=?
                                     AND status IN ('waiting','running','candidate','uncertain','error')""", (scene["id"],)).fetchone():
                    active.discard(("scene", scene["id"]))
                add("scene", scene["id"], scene_prompt(scene, characters), [c["master_token"] for c in characters], fingerprint)
            db.execute("UPDATE reference_runs SET created_tasks=created_tasks+?,updated=? WHERE project_id=?",
                       (added["character"] + added["scene"], now, project_id))
        return {"characters": added["character"], "scenes": added["scene"], "waiting_masters": waiting_masters}

    def estimate(self, project_id):
        """Số ảnh dự kiến cần tạo (chưa tính tác vụ đang có)."""
        check_id(project_id, "Dự án")
        with self.store.connect() as db:
            masters = db.execute("SELECT count(*) FROM characters WHERE project_id=? AND approved_asset_id IS NULL",
                                 (project_id,)).fetchone()[0]
            scenes = 0
            rows = [] if self.mode(db, project_id) == "characters" else db.execute(
                "SELECT * FROM scenes WHERE project_id=? AND removed=0", (project_id,)).fetchall()
            for scene in rows:
                ref = self.approved_ref(db, scene["id"])
                if not (ref and ref["fingerprint"] == self.scene_fingerprint(db, scene) and self.token_ok(ref["image_token"])):
                    scenes += 1
        return {"masters": masters, "scenes": scenes, "total": masters + scenes}

    # ---------- bộ chạy (Store.claim_reference / Engine.work_reference) ----------
    def engine(self):
        """Công cụ tạo ảnh đang chọn cho Reference Studio: muse (mặc định) hoặc veo."""
        value = self.store.setting("reference_engine", "muse")
        return value if value in ENGINES else "muse"

    def set_engine(self, value):
        if value not in ENGINES:
            raise ValueError("Công cụ tạo ảnh không hợp lệ.")
        self.store.save_setting("reference_engine", value)
        return value

    # ---------- nút DỪNG chung (mọi dự án) ----------
    def stopped(self):
        return self.store.setting("reference_stopped", False) is True

    def stop_all(self):
        """Dừng tạo ảnh ở MỌI dự án: không nhận tác vụ mới (ảnh đã gửi Muse / Flow thì chờ xong, không gửi lại).
        Trạng thái từng dự án và hàng chờ giữ nguyên để bấm Tiếp tục là chạy lại đúng chỗ."""
        self.store.save_setting("reference_stopped", True)
        with self.store.connect() as db:
            running = db.execute("SELECT count(*) FROM reference_tasks WHERE status='running'").fetchone()[0]
        return {"stopped": True, "running": running}

    def stop_after_launch(self):
        """Mở app: đang có dự án chạy / chờ lượt thì bật DỪNG — không tự tạo ảnh tiếp (tốn lượt) khi vừa mở lại máy / app.
        Người dùng bấm «Tiếp tục tạo ảnh» khi muốn chạy tiếp đúng chỗ cũ."""
        with self.store.connect() as db:
            active = db.execute("SELECT 1 FROM reference_runs WHERE state IN ('running','queued') LIMIT 1").fetchone()
            active = active or self._solo_waiting(db)
        if active and not self.stopped():
            self.store.save_setting("reference_stopped", True)
            return True
        return False

    def resume_all(self):
        self.store.save_setting("reference_stopped", False)
        self._planned = self._queued = 0
        return {"stopped": False}

    def _housekeeping(self):
        """Chuyển lượt hàng chờ nhiều dự án + lập kế hoạch dự án đang chạy (mỗi việc tối đa 5 giây / lần vì bộ chạy hỏi
        mỗi giây). Trả về False khi không có dự án nào đang chạy hoặc người dùng đã bấm Dừng tạo ảnh."""
        if self.stopped():
            return False
        if time.monotonic() - getattr(self, "_queued", 0) >= 5:
            self._queued = time.monotonic()
            try:
                self.advance_queue()
            except ValueError:
                pass
        with self.store.connect() as db:
            if not db.execute("SELECT 1 FROM reference_runs WHERE state='running'").fetchone() and not self._solo_waiting(db):
                return False
        if time.monotonic() - getattr(self, "_planned", 0) >= 5:
            self._planned = time.monotonic()
            for row in self._running_projects():
                try:
                    self.plan(row)
                except ValueError:
                    pass
        return True

    @staticmethod
    def _solo_waiting(db):
        return bool(db.execute("SELECT 1 FROM reference_tasks WHERE status='waiting' AND solo=1 LIMIT 1").fetchone())

    def has_waiting(self):
        """Còn tác vụ ảnh chờ của dự án đang chạy, hoặc ảnh người dùng yêu cầu riêng."""
        if not self._housekeeping():
            return False
        with self.store.connect() as db:
            return bool(db.execute("""SELECT 1 FROM reference_tasks t LEFT JOIN reference_runs r ON r.project_id=t.project_id
                                      WHERE t.status='waiting' AND (r.state='running' OR t.solo=1) LIMIT 1""").fetchone())

    def claim(self, limit=1, engine=None):
        """Nhận MỘT tác vụ ảnh đang chờ của dự án đang chạy + một tài khoản Muse rảnh (đánh dấu bận trong cùng giao dịch).
        engine="veo": tạo bằng Veo 3 (Google), không cần tài khoản Muse — trả về (task, None).
        Tác vụ ảnh cảnh: kiểm tra lại Master đầu vào còn đúng; đổi rồi thì hủy tác vụ (lập lại kế hoạch)."""
        engine = engine or self.engine()
        if not self._housekeeping():
            return None
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            busy = db.execute("SELECT count(*) FROM reference_tasks WHERE status='running'").fetchone()[0]
            if busy >= max(1, limit):
                return None
            tasks = db.execute("""SELECT t.* FROM reference_tasks t LEFT JOIN reference_runs r ON r.project_id=t.project_id
                                  WHERE t.status='waiting' AND (r.state='running' OR t.solo=1)
                                  ORDER BY CASE t.kind WHEN 'character' THEN 0 ELSE 1 END, t.created, t.rowid LIMIT 20""").fetchall()
            for task in tasks:
                if task["kind"] == "scene":
                    scene = db.execute("SELECT * FROM scenes WHERE id=?", (task["target_id"],)).fetchone()
                    if not scene or scene["removed"] or self.scene_fingerprint(db, scene) != task["fingerprint"]:
                        db.execute("UPDATE reference_tasks SET status='stale',phase='Cảnh / Master đã đổi',updated=? WHERE id=?",
                                   (time.time(), task["id"]))
                        continue
                    inputs = loads(task["inputs"], [])
                    if any(not self.token_ok(t) for t in inputs):
                        db.execute("UPDATE reference_tasks SET status='error',error=?,updated=? WHERE id=?",
                                   ("Ảnh Master đầu vào đã mất khỏi thư viện. Chưa gửi Muse.", time.time(), task["id"]))
                        continue
                if engine in ("veo", "muse-api"):  # Veo 3 (Google) / Muse API: không cần tài khoản Muse
                    now = time.time()
                    db.execute("""UPDATE reference_tasks SET status='running',phase=?,progress=5,attempts=attempts+1,
                                  account_id=NULL,engine=?,error='',updated=? WHERE id=? AND status='waiting'""",
                               ("Chuẩn bị Veo 3" if engine == "veo" else "Chuẩn bị Muse API", engine, now, task["id"]))
                    task = dict(task)
                    task["engine"] = engine
                    task["input_files"] = [str(self.store.image_file(t)[0]) for t in loads(task["inputs"], [])]
                    task["aspect"] = self.run(db, task["project_id"])["aspect"]
                    return task, None
                chosen = self.chosen_accounts(db)
                account = db.execute(f"""SELECT * FROM accounts WHERE enabled=1 AND video_blocked=0 AND state IN ('new','ready')
                                         {"AND id IN (%s)" % ",".join("?" * len(chosen)) if chosen else ""}
                                         ORDER BY last_used, rowid LIMIT 1""", chosen).fetchone()
                if not account:
                    return None
                now = time.time()
                db.execute("""UPDATE reference_tasks SET status='running',phase='Mở Muse',progress=5,attempts=attempts+1,
                              account_id=?,engine='muse',error='',updated=? WHERE id=? AND status='waiting'""",
                           (account["id"], now, task["id"]))
                db.execute("UPDATE accounts SET state='busy',detail='Đang tạo ảnh tham chiếu',last_used=? WHERE id=?",
                           (now, account["id"]))
                task = dict(task)
                task["input_files"] = [str(self.store.image_file(t)[0]) for t in loads(task["inputs"], [])]
                task["aspect"] = self.run(db, task["project_id"])["aspect"]
                return task, dict(account)
        return None

    def _running_projects(self):
        with self.store.connect() as db:
            return [r["project_id"] for r in db.execute("SELECT project_id FROM reference_runs WHERE state='running'")]

    def phase(self, task_id, phase, progress=None, url=None):
        with self.store.connect() as db:
            db.execute("""UPDATE reference_tasks SET phase=?,progress=MAX(progress,?),
                          source_url=CASE WHEN ? IS NULL THEN source_url ELSE ? END,updated=? WHERE id=?""",
                       (text(phase, 300), progress or 0, url, url, time.time(), task_id))

    def submitting(self, task_id, where="Muse"):
        """Ghi TRƯỚC khi bấm gửi (Muse / Veo 3): từ đây tác vụ không được tự gửi lại."""
        with self.store.connect() as db:
            db.execute("UPDATE reference_tasks SET submitted=1,phase=?,progress=40,updated=? WHERE id=?",
                       (f"Đã gửi {where}, chờ ảnh", time.time(), task_id))

    def unsubmit(self, task_id):
        """Bấm gửi nhưng trang báo rõ là CHƯA gửi (vd nút Tạo bị vô hiệu): được phép chạy lại tự động."""
        with self.store.connect() as db:
            db.execute("UPDATE reference_tasks SET submitted=0,updated=? WHERE id=? AND status='running'", (time.time(), task_id))

    def complete(self, task_id, data, filename="muse-image.png"):
        """Ảnh tải về từ Muse: kiểm tra là ảnh thật, lưu vào Thư viện, tạo ứng viên (Master hoặc ảnh cảnh). Tự duyệt nếu
        dự án bật tự duyệt. Trả về token."""
        check_id(task_id, "Tác vụ")
        from .media import image_info
        info = image_info(data) if isinstance(data, bytes) else None
        if not info or min(info[2] or 0, info[3] or 0) < 128:
            raise ValueError("Ảnh tải về không hợp lệ (hoặc quá nhỏ).")
        with self.store.connect() as db:
            task = db.execute("SELECT * FROM reference_tasks WHERE id=?", (task_id,)).fetchone()
            if not task or task["status"] not in ("running", "uncertain"):
                raise ValueError("Tác vụ ảnh không còn chờ kết quả.")
            auto = self.run(db, task["project_id"])["auto_approve"]
        if task["kind"] == "character":  # ảnh Master tự đặt tên theo nhân vật: «BAO_ME - Báo mẹ.png»
            with self.store.connect() as db:
                char = db.execute("SELECT code,name FROM characters WHERE id=?", (task["target_id"],)).fetchone()
            if char:
                filename = master_filename(char["code"], char["name"], filename)
        item, _ = self.store.media.add_image(data, filename, source="generated", category="reference")
        token = item["id"]
        registry = self.store.characters
        qc = self.qc.settings()["enabled"]
        # Bật Agent QC: không duyệt ngay; QC đạt mới tự duyệt (dự án bật tự duyệt). QC lỗi → giữ làm ứng viên.
        approve_now = auto and not qc
        origin = task["engine"] if task["engine"] in ("muse", "flow", "google") else "muse"
        if task["kind"] == "character":
            ref = registry.add_asset(task["target_id"], token, origin, task["prompt"])
            status = "candidate"
            if approve_now:
                try:
                    registry.approve_asset(ref)
                    status = "approved"
                except ValueError:
                    pass
        else:
            ref = self.add_scene_ref(task["target_id"], token, origin, task["prompt"], task_id=task_id)
            status = "candidate"
            if approve_now:
                try:
                    self.approve_scene_ref(ref)
                    status = "approved"
                except ValueError:
                    pass
        if qc:
            self.qc.enqueue(task["project_id"], task["kind"], task["target_id"], token, ref, auto_approve=bool(auto))
        with self.store.connect() as db:
            db.execute("""UPDATE reference_tasks SET status=CASE WHEN status='approved' THEN 'approved' ELSE ? END,
                          phase=?,progress=100,result_token=?,error='',updated=? WHERE id=?""",
                       (status, "Đã duyệt" if status == "approved" else ("Chờ Agent QC" if qc else "Chờ duyệt"), token,
                        time.time(), task_id))
        if status == "approved":
            self.map_apply()
        return token

    def fail(self, task_id, message, unsent=False, uncertain=False):
        """Lỗi tác vụ. Chưa gửi lên Muse: về hàng chờ (unsent = không tính lượt; lỗi khác tối đa 3 lượt rồi thành lỗi).
        Đã gửi mà không rõ kết quả: uncertain (không tự gửi lại). Còn lại: error."""
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            task = db.execute("SELECT submitted,attempts,status FROM reference_tasks WHERE id=?", (task_id,)).fetchone()
            if not task:
                return
            now = time.time()
            if not task["submitted"] and task["status"] == "running" and (unsent or task["attempts"] < 3):
                db.execute("""UPDATE reference_tasks SET status='waiting',phase=?,progress=0,
                              attempts=CASE WHEN ? THEN MAX(attempts-1,0) ELSE attempts END,account_id=NULL,error=?,updated=?
                              WHERE id=?""", ("Chưa gửi: " + text(message, 250), int(bool(unsent)), text(message, 1000), now, task_id))
                return
            status = "uncertain" if (uncertain and task["submitted"]) else "error"
            db.execute("UPDATE reference_tasks SET status=?,phase=?,error=?,updated=? WHERE id=?",
                       (status, "Chưa rõ kết quả — xem cuộc trò chuyện Muse" if status == "uncertain" else "Lỗi",
                        text(message, 1000), now, task_id))

    def claim_fetch(self, task_id):
        """Nhận lại tác vụ chưa rõ kết quả để mở cuộc trò chuyện cũ lấy ảnh (cùng tài khoản đã gửi; không gửi lại)."""
        check_id(task_id, "Tác vụ")
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            task = db.execute("SELECT * FROM reference_tasks WHERE id=?", (task_id,)).fetchone()
            if not task or task["status"] not in ("uncertain", "error") or not task["submitted"]:
                raise ValueError("Chỉ lấy lại ảnh cho tác vụ đã gửi Muse mà chưa có kết quả.")
            if not task["source_url"]:
                raise ValueError("Tác vụ chưa lưu địa chỉ cuộc trò chuyện Muse. Mở Muse để tìm ảnh rồi nhập tay.")
            account = db.execute("SELECT * FROM accounts WHERE id=? AND state IN ('new','ready')", (task["account_id"],)).fetchone()
            if not account:
                raise ValueError("Tài khoản Muse đã gửi tác vụ này đang bận hoặc không còn. Thử lại sau.")
            now = time.time()
            db.execute("UPDATE reference_tasks SET status='running',phase='Mở lại cuộc trò chuyện để lấy ảnh',updated=? WHERE id=?",
                       (now, task_id))
            db.execute("UPDATE accounts SET state='busy',detail='Đang lấy ảnh tham chiếu',last_used=? WHERE id=?",
                       (now, account["id"]))
            task = dict(task)
            task["aspect"] = self.run(db, task["project_id"])["aspect"]
            return task, dict(account)

    def release_account(self, account_id, state="ready", detail=""):
        with self.store.connect() as db:
            db.execute("UPDATE accounts SET state=?,detail=? WHERE id=? AND state='busy'", (state, detail, account_id))

    def recover(self):
        """Khởi động lại: chưa gửi → chờ lại; đã gửi → uncertain (không tự gửi lại)."""
        now = time.time()
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""UPDATE reference_tasks SET status='waiting',phase='Bị gián đoạn trước khi gửi; chờ chạy lại',
                          account_id=NULL,updated=? WHERE status='running' AND submitted=0""", (now,))
            db.execute("""UPDATE reference_tasks SET status='uncertain',phase='Tool tắt sau khi đã gửi Muse',
                          error='Tool bị tắt sau khi đã gửi prompt ảnh lên Muse. Mở cuộc trò chuyện để lấy ảnh; không tự gửi lại.',
                          updated=? WHERE status='running' AND submitted=1""", (now,))
        self.qc.recover()

    def retry(self, task_id, confirmed=False):
        """Chạy lại tác vụ lỗi / chưa rõ. Đã gửi Muse (có thể đã tốn lượt) thì bắt buộc confirmed=True."""
        check_id(task_id, "Tác vụ")
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            task = db.execute("SELECT * FROM reference_tasks WHERE id=?", (task_id,)).fetchone()
            if not task:
                raise ValueError("Không tìm thấy tác vụ.")
            if task["status"] not in ("error", "uncertain", "cancelled"):
                raise ValueError("Chỉ chạy lại tác vụ lỗi, chưa rõ kết quả hoặc đã hủy.")
            if task["submitted"] and not confirmed:
                from .characters import NeedsConfirm
                where = {"veo": "Veo 3 (Google)", "muse-api": "Muse API"}.get(task["engine"], "Muse")
                raise NeedsConfirm(f"Tác vụ này đã gửi lên {where} (có thể đã tạo ảnh và tốn lượt). Kiểm tra "
                                   f"{'dự án Google Flow' if task['engine'] == 'veo' else 'cuộc trò chuyện Muse'} trước. Vẫn tạo lại?")
            db.execute("""UPDATE reference_tasks SET status='waiting',submitted=0,phase='Chờ chạy lại',progress=0,error='',
                          account_id=NULL,solo=?,updated=? WHERE id=?""",
                       (int(self.run(db, task["project_id"])["state"] != "running"), time.time(), task_id))

    def cancel(self, task_id):
        check_id(task_id, "Tác vụ")
        with self.store.connect() as db:
            if db.execute("UPDATE reference_tasks SET status='cancelled',phase='Đã hủy',updated=? WHERE id=? AND status='waiting'",
                          (time.time(), task_id)).rowcount != 1:
                raise ValueError("Chỉ hủy được tác vụ đang chờ (chưa gửi Muse).")

    def generate_one(self, kind, target_id, confirmed=False, fix=""):
        """Tạo lại riêng một Master / ảnh cảnh (nút Tạo lại). Tạo yêu cầu mới, cần xác nhận vì tốn lượt Muse."""
        check_id(target_id, "Mục")
        if kind not in ("character", "scene"):
            raise ValueError("Loại ảnh không hợp lệ.")
        if not confirmed:
            from .characters import NeedsConfirm
            raise NeedsConfirm("Tạo thêm một ảnh qua Muse (tốn một lượt tạo ảnh). Tiếp tục?")
        now = time.time()
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if kind == "character":
                row = db.execute("SELECT * FROM characters WHERE id=?", (target_id,)).fetchone()
                if not row:
                    raise ValueError("Không tìm thấy nhân vật.")
                if row["locked"]:
                    raise ValueError("Nhân vật đã khóa. Mở khóa trước khi tạo phiên bản khác.")
                project, prompt, inputs, fingerprint = row["project_id"], character_prompt(row), [], digest(character_prompt(row))
            else:
                row = db.execute("SELECT * FROM scenes WHERE id=?", (target_id,)).fetchone()
                if not row:
                    raise ValueError("Không tìm thấy cảnh.")
                characters = self.scene_characters(db, row["id"])
                missing = [c["code"] for c in characters if not self.token_ok(c["master_token"])]
                if missing:
                    raise ValueError("Chưa có Master đã duyệt cho " + ", ".join(missing) + ". Tạo / duyệt Master trước.")
                project, prompt = row["project_id"], scene_prompt(row, characters)
                inputs, fingerprint = [c["master_token"] for c in characters], self.scene_fingerprint(db, row, characters)
            if db.execute("""SELECT 1 FROM reference_tasks WHERE kind=? AND target_id=? AND status IN ('waiting','running')""",
                          (kind, target_id)).fetchone():
                raise ValueError("Mục này đang có tác vụ tạo ảnh chờ / đang chạy.")
            fix = " ".join(str(fix or "").split())[:800]
            if fix:  # "Tạo lại theo gợi ý QC": thêm MỘT câu sửa lỗi ngắn của Agent QC vào prompt
                prompt += " Fix from last attempt: " + fix[:300]
            db.execute("""INSERT INTO reference_tasks(id,project_id,kind,target_id,prompt,inputs,fingerprint,request_key,created,updated,solo)
                          VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                       (new_id(), project, kind, target_id, prompt, json.dumps(inputs), fingerprint,
                        digest(project, kind, target_id, fingerprint, new_id()), now, now,
                        # Chỉ tạo đúng ảnh này: không bật cả dự án (sẽ tự tạo mọi ảnh còn thiếu, tốn nhiều lượt).
                        int(self.run(db, project)["state"] != "running")))

    # ================= Tổng quan cho giao diện =================
    def overview(self, project_id):
        project = self.store.characters.project(project_id)
        with self.store.connect() as db:
            proj = db.execute("SELECT refs_enabled,folder_key,refs_mode FROM projects WHERE id=?", (project_id,)).fetchone()
            run = self.run(db, project_id)
            tasks = [dict(r) for r in db.execute(
                """SELECT id,kind,target_id,status,phase,progress,attempts,submitted,error,result_token,source_url,engine,created,updated
                   FROM reference_tasks WHERE project_id=? ORDER BY created DESC LIMIT 300""", (project_id,))]
            refs = {}
            for r in db.execute("""SELECT r.* FROM scene_refs r JOIN scenes s ON s.id=r.scene_id WHERE s.project_id=?
                                   ORDER BY r.created""", (project_id,)):
                refs.setdefault(r["scene_id"], []).append(dict(r))
            rows = {r["id"]: dict(r) for r in db.execute("SELECT * FROM scenes WHERE project_id=?", (project_id,))}
            fingerprints = {sid: self.scene_fingerprint(db, rows[sid]) for sid in rows}
        latest = {}
        for task in reversed(tasks):
            latest[(task["kind"], task["target_id"])] = task
        scenes = []
        for scene in project["scenes"]:
            extra = rows.get(scene["id"], {})
            if extra.get("removed"):
                continue
            items = refs.get(scene["id"], [])
            approved = next((r for r in reversed(items) if r["status"] == "approved"), None)
            fresh = bool(approved and approved["fingerprint"] == fingerprints[scene["id"]] and self.token_ok(approved["image_token"]))
            task = latest.get(("scene", scene["id"]))
            if fresh:
                state = "approved"
            elif approved:
                state = "stale"
            elif task and task["status"] in ("waiting", "running", "uncertain", "error"):
                state = {"running": "generating"}.get(task["status"], task["status"])
            elif any(r["status"] == "candidate" for r in items):
                state = "candidate"
            else:
                state = "missing"
            scenes.append({**scene, "code": extra.get("code") or f"SCENE_{scene['ordinal'] + 1:03d}",
                           "title": extra.get("title", ""), "duration": extra.get("duration"),
                           "ref_prompt": extra.get("ref_prompt", ""), "refs": items, "approved_ref": approved,
                           "ref_state": state, "task": task, "fingerprint": fingerprints[scene["id"]]})
        characters = []
        for char in project["characters"]:
            task = latest.get(("character", char["id"]))
            approved = next((a for a in char["assets"] if a["id"] == char.get("approved_asset_id")), None)
            char.update(task=task, master_token=approved["image_token"] if approved and self.token_ok(approved["image_token"]) else None,
                        scenes_count=sum(char["id"] in s["character_ids"] for s in scenes), prompt=character_prompt(char))
            characters.append(char)
        preview = self.map_preview(project_id)
        jobs = [j for row in preview for j in row["jobs"]]
        waiting = [j for j in jobs if j["status"] == "waiting"]
        tokens = {a["image_token"] for c in characters for a in c["assets"]} | {r["image_token"] for s in scenes for r in s["refs"]}
        with self.store.connect() as db:
            qc = self.qc.latest(db, tokens)
        return {"qc": qc, "qc_settings": self.qc.settings(),
                "project": {k: project[k] for k in ("id", "name", "created", "updated")},
                "refs_enabled": bool(proj["refs_enabled"]), "refs_mode": proj["refs_mode"] if proj["refs_mode"] in REFS_MODES
                else "characters", "run": run, "characters": characters, "scenes": scenes,
                "tasks": tasks, "mapping": preview, "estimate": self.estimate(project_id),
                "kpi": {"scenes": len(scenes),
                        "masters_ready": sum(1 for c in characters if c["master_token"]),
                        "characters": len(characters),
                        "scene_refs_ready": sum(1 for s in scenes if s["ref_state"] == "approved"),
                        "prompts": len(jobs), "prompts_ready": sum(1 for j in waiting if j["ready"]),
                        "prompts_blocked": sum(1 for j in waiting if not j["ready"]),
                        "tasks_active": sum(1 for t in tasks if t["status"] in ("waiting", "running")),
                        "tasks_attention": sum(1 for t in tasks if t["status"] in ("error", "uncertain"))}}

    def referenced_tokens(self, db):
        return {row["image_token"] for row in db.execute("SELECT image_token FROM scene_refs")}
