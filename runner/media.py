"""Thư viện Video & Ảnh (Media Library).

Dùng chung hệ "token" ảnh đã có: media_id của một ảnh CHÍNH LÀ token 32 ký tự mà jobs.images, character_assets và
logic tải ảnh lên Muse đang dùng, nên ảnh trong thư viện gắn thẳng vào prompt/cảnh mà không phải chép hay đổi đường dẫn.

- File nằm trong thư mục dữ liệu của app (runner/paths.data_root): data/media/{uploads,generated,imported}/images/.
  Ảnh cũ ở data/input-images/ giữ nguyên chỗ; bảng image_library cũ được chép sang bảng media (không xóa).
- SQLite chỉ lưu thông tin (không lưu ảnh dạng BLOB). SHA-256 chống tải trùng nội dung.
- Ghi file qua file tạm rồi đổi tên sau khi ghi DB trong cùng giao dịch: lỗi giữa chừng không để lại file/bản ghi hỏng.
- Video do tool tạo (jobs.output) được thêm vào thư viện tại chỗ (không chép, không đổi tên) kèm Job/Scene.
- Xóa an toàn: không xóa ảnh mà tác vụ đang chạy dùng; ảnh còn được prompt/nhân vật dùng thì chỉ ẩn khỏi thư viện
  và giữ file để không tạo đường dẫn hỏng.
"""
import hashlib
import json
import os
import re
import struct
import time
import uuid
from pathlib import Path

MEDIA_ID = re.compile(r"[a-f0-9]{32}")
CATEGORIES = ("character", "product", "reference", "other")
SOURCES = ("uploaded", "generated", "imported")
IMAGE_EXTENSIONS = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
DEFAULT_LIMITS = {"max_file_mb": 20, "max_batch": 50, "max_items": 10000, "max_side": 16384, "min_side": 16}

SCHEMA = """
CREATE TABLE IF NOT EXISTS media (
    media_id TEXT PRIMARY KEY CHECK (length(media_id) = 32),
    media_type TEXT NOT NULL CHECK (media_type IN ('image', 'video')),
    source_type TEXT NOT NULL CHECK (source_type IN ('uploaded', 'generated', 'imported')),
    display_name TEXT NOT NULL,
    original_filename TEXT NOT NULL DEFAULT '',
    storage_root TEXT NOT NULL DEFAULT '',
    relative_path TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    file_size INTEGER NOT NULL DEFAULT 0,
    width INTEGER,
    height INTEGER,
    sha256 TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'reference' CHECK (category IN ('character', 'product', 'reference', 'other')),
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    linked_character_id TEXT,
    linked_job_id TEXT,
    linked_scene_id TEXT,
    hidden INTEGER NOT NULL DEFAULT 0);
CREATE UNIQUE INDEX IF NOT EXISTS media_location ON media(storage_root, relative_path);
CREATE UNIQUE INDEX IF NOT EXISTS media_image_sha ON media(sha256) WHERE media_type = 'image' AND sha256 != '';
CREATE INDEX IF NOT EXISTS media_listing ON media(hidden, media_type, created_at);
CREATE INDEX IF NOT EXISTS media_job ON media(linked_job_id);
CREATE INDEX IF NOT EXISTS media_character ON media(linked_character_id);
"""


class MediaError(ValueError):
    pass


class MediaInUse(MediaError):
    """Ảnh đang được prompt/nhân vật dùng: cần người dùng xác nhận (ảnh chỉ bị ẩn, file được giữ)."""
    def __init__(self, message, dependencies):
        super().__init__(message)
        self.dependencies = dependencies


def image_info(data):
    """(đuôi file, mime, rộng, cao) theo NỘI DUNG file. Chỉ nhận JPEG, PNG, WebP; trả về None nếu không hợp lệ."""
    try:
        if data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR":
            width, height = struct.unpack(">II", data[16:24])
            return ".png", "image/png", width, height
        if data[:3] == b"\xff\xd8\xff":
            position = 2
            while position + 9 < len(data):
                if data[position] != 0xFF:
                    return None
                marker = data[position + 1]
                if marker == 0xFF:
                    position += 1
                    continue
                if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                    position += 2
                    continue
                length = struct.unpack(">H", data[position + 2:position + 4])[0]
                if length < 2:
                    return None
                if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                    height, width = struct.unpack(">HH", data[position + 5:position + 9])
                    return ".jpg", "image/jpeg", width, height
                position += 2 + length
            return None
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            chunk = data[12:16]
            if chunk == b"VP8 " and data[23:26] == b"\x9d\x01\x2a":
                width, height = struct.unpack("<HH", data[26:30])
                return ".webp", "image/webp", width & 0x3FFF, height & 0x3FFF
            if chunk == b"VP8L" and data[20] == 0x2F:
                b0, b1, b2, b3 = data[21:25]
                return ".webp", "image/webp", 1 + (b0 | (b1 & 0x3F) << 8), 1 + (b1 >> 6 | b2 << 2 | (b3 & 0x0F) << 10)
            if chunk == b"VP8X":
                width = 1 + int.from_bytes(data[24:27], "little")
                height = 1 + int.from_bytes(data[27:30], "little")
                return ".webp", "image/webp", width, height
    except (struct.error, IndexError, ValueError):
        return None
    return None


def clean_name(name, fallback="Ảnh"):
    """Tên hiển thị an toàn: bỏ thư mục, ký tự điều khiển và ký tự cấm của Windows; giữ tiếng Việt."""
    name = Path(str(name or "").replace("\\", "/")).name
    name = re.sub(r"[\x00-\x1f\x7f<>:\"/\\|?*]", "", name).strip(" .")
    return name[:160] or fallback


def file_digest(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class MediaLibrary:
    def __init__(self, store):
        self.store = store
        self.data = Path(store.path).resolve().parent
        self.root = self.data / "media"
        with store.connect() as db:
            db.executescript(SCHEMA)
            self.migrate_legacy(db)
        self.remove_partial_files()

    # ---- thư mục và giới hạn -------------------------------------------------------------------------------------
    def folder(self, source):
        return self.root / source / "images"

    def image_dirs(self):
        return [self.folder(source) for source in SOURCES]

    def limits(self):
        configured = self.store.setting("media_limits", {}) or {}
        limits = dict(DEFAULT_LIMITS)
        for key, value in configured.items():
            if key in limits and type(value) is int and value > 0:
                limits[key] = value
        return limits

    def remove_partial_files(self):
        for folder in self.image_dirs():
            if folder.is_dir():
                for path in folder.glob(".*.part"):
                    path.unlink(missing_ok=True)

    # ---- dữ liệu cũ ---------------------------------------------------------------------------------------------
    def migrate_legacy(self, db):
        """Chép bảng image_library cũ (ảnh ở data/input-images) sang bảng media. Chạy lại không tạo bản ghi trùng."""
        known = {row[0] for row in db.execute("SELECT media_id FROM media")}
        for row in db.execute("SELECT token,name,created FROM image_library ORDER BY created").fetchall():
            if row["token"] in known:
                continue
            image = self.store.image_file(row["token"])
            if not image:
                continue
            self.insert_existing(db, row["token"], image[0], "imported", row["name"], row["created"])

    def insert_existing(self, db, media_id, path, source, name, created=None, category="reference",
                        character_id=None, job_id=None, scene_id=None):
        """Thêm bản ghi cho ảnh đã có trên đĩa (không chép file). Bỏ qua nếu trùng nội dung/đường dẫn."""
        path = Path(path).resolve()
        try:
            relative = path.relative_to(self.data).as_posix()
            data = path.read_bytes()
        except (ValueError, OSError):
            return False
        info = self.loose_info(data)
        if not info:
            return False
        now = created or time.time()
        cursor = db.execute(
            """INSERT OR IGNORE INTO media(media_id,media_type,source_type,display_name,original_filename,relative_path,
               mime_type,file_size,width,height,sha256,category,created_at,updated_at,linked_character_id,linked_job_id,
               linked_scene_id) VALUES(?,'image',?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (media_id, source, clean_name(name), clean_name(name, ""), relative, info[1], len(data), info[2], info[3],
             hashlib.sha256(data).hexdigest(), category, now, now, character_id, job_id, scene_id))
        return cursor.rowcount == 1

    def loose_info(self, data):
        """Ảnh có sẵn trong tool (dữ liệu cũ, ảnh Flow, ảnh nhân vật): nhận theo phần đầu file như trước đây,
        kích thước để trống nếu không đọc được. Ảnh người dùng tải lên mới dùng kiểm tra chặt (image_info)."""
        info = image_info(data)
        if info:
            return info
        extension, mime = self.store.image_type(data)
        return (extension, mime, None, None) if extension else None

    # ---- tải ảnh lên --------------------------------------------------------------------------------------------
    def add_image(self, data, filename, source="uploaded", category="reference", strict=True, **links):
        """Lưu một ảnh. strict=False chỉ dùng cho ảnh có sẵn trên máy do tool tạo (ví dụ ảnh Flow đã tải). Trả về (bản ghi, đã_có_sẵn). Ảnh trùng nội dung (SHA-256) trả về bản ghi cũ, không ghi file."""
        if source not in SOURCES:
            raise MediaError("Nguồn ảnh không hợp lệ.")
        if category not in CATEGORIES:
            raise MediaError("Phân loại ảnh không hợp lệ.")
        limits = self.limits()
        name = clean_name(filename)
        suffix = Path(name).suffix.lower()
        if strict and suffix and suffix not in IMAGE_EXTENSIONS:
            raise MediaError(f"{name}: chỉ nhận ảnh JPG, JPEG, PNG hoặc WEBP.")
        if not isinstance(data, bytes) or not data:
            raise MediaError(f"{name}: file trống.")
        if len(data) > limits["max_file_mb"] * 1024 * 1024:
            raise MediaError(f"{name}: vượt quá {limits['max_file_mb']} MB.")
        info = image_info(data) if strict else self.loose_info(data)
        if not info:
            raise MediaError(f"{name}: nội dung không phải ảnh JPG, PNG hoặc WEBP hợp lệ.")
        extension, mime, width, height = info
        if strict and not (limits["min_side"] <= width <= limits["max_side"] and limits["min_side"] <= height <= limits["max_side"]):
            raise MediaError(f"{name}: kích thước {width}×{height} px nằm ngoài giới hạn "
                             f"{limits['min_side']}–{limits['max_side']} px.")
        digest = hashlib.sha256(data).hexdigest()
        with self.store.connect() as db:
            existing = db.execute("SELECT * FROM media WHERE media_type='image' AND sha256=?", (digest,)).fetchone()
        if existing:
            if existing["hidden"]:
                with self.store.connect() as db:
                    db.execute("UPDATE media SET hidden=0,updated_at=? WHERE media_id=?", (time.time(), existing["media_id"]))
            return self.item(existing["media_id"]), True
        media_id = uuid.uuid4().hex
        folder = self.folder(source)
        folder.mkdir(parents=True, exist_ok=True)
        final = folder / (media_id + extension)
        partial = folder / f".{media_id}.part"
        moved = False
        try:
            with open(partial, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            now = time.time()
            with self.store.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                again = db.execute("SELECT media_id FROM media WHERE media_type='image' AND sha256=?", (digest,)).fetchone()
                if again:  # vừa có yêu cầu khác tải cùng ảnh
                    media_id, duplicate = again["media_id"], True
                else:
                    count = db.execute("SELECT count(*) FROM media WHERE hidden=0").fetchone()[0]
                    if count >= limits["max_items"]:
                        raise MediaError(f"Thư viện đã đủ {limits['max_items']} file. Xóa bớt rồi tải lên tiếp.")
                    db.execute(
                        """INSERT INTO media(media_id,media_type,source_type,display_name,original_filename,relative_path,
                           mime_type,file_size,width,height,sha256,category,created_at,updated_at,linked_character_id,
                           linked_job_id,linked_scene_id) VALUES(?,'image',?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (media_id, source, name, name, final.relative_to(self.data).as_posix(),
                         mime, len(data), width, height, digest, category, now, now, links.get("character_id"),
                         links.get("job_id"), links.get("scene_id")))
                    os.replace(partial, final)  # chỉ hiện file thật khi bản ghi đã chắc chắn được ghi
                    moved, duplicate = True, False
        except Exception:
            if moved:
                final.unlink(missing_ok=True)
            raise
        finally:
            partial.unlink(missing_ok=True)
        return self.item(media_id), duplicate

    # ---- đọc -----------------------------------------------------------------------------------------------------
    def path(self, row):
        """Đường dẫn thật của file, chỉ khi nằm trong thư mục gốc của bản ghi (chống path traversal)."""
        root = Path(row["storage_root"]).resolve() if row["storage_root"] else self.data
        try:
            path = (root / row["relative_path"]).resolve()
            path.relative_to(root)
        except (ValueError, OSError):
            return None
        return path if path.is_file() else None

    def row(self, media_id):
        if not isinstance(media_id, str) or not MEDIA_ID.fullmatch(media_id):
            raise MediaError("Media không hợp lệ.")
        with self.store.connect() as db:
            row = db.execute("SELECT * FROM media WHERE media_id=?", (media_id,)).fetchone()
        if not row:
            raise MediaError("Không tìm thấy media.")
        return row

    def file(self, media_id):
        """(đường dẫn, mime, bản ghi) hoặc nêu MediaError."""
        row = self.row(media_id)
        path = self.path(row)
        if not path:
            raise MediaError("File không còn trên máy (đã bị xóa hoặc di chuyển bên ngoài tool).")
        return path, row["mime_type"], row

    @staticmethod
    def _table_exists(db, name):
        return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())

    @staticmethod
    def _json_tokens(raw):
        try:
            data = json.loads(raw or "[]")
        except (TypeError, ValueError):
            return []
        return [t for t in data if isinstance(t, str) and MEDIA_ID.fullmatch(t)] if isinstance(data, list) else []

    def usage(self, db, media_ids):
        """{media_id: {"running": n, "jobs": [...], "characters": [...], "scenes": [...], "tasks": [...], "settings": [...]}}
        cho mọi ảnh đang được dùng bởi prompt, nhân vật, ảnh cảnh (scene_refs), tác vụ tham chiếu/QC hoặc thanh hỗ trợ."""
        wanted = set(media_ids)
        result = {}
        if not wanted:
            return result

        def slot(token):
            return result.setdefault(token, {"running": 0, "jobs": [], "characters": [], "scenes": [], "tasks": [], "settings": []})

        job_cols = {r["name"] for r in db.execute("PRAGMA table_info(jobs)")}
        sel_cols = "id,ordinal,status,images,scene_id" + (",ref_images" if "ref_images" in job_cols else "")
        for job in db.execute(f"SELECT {sel_cols} FROM jobs"):
            found = set(self._json_tokens(job["images"]))
            if "ref_images" in job_cols:
                found.update(self._json_tokens(job["ref_images"]))
            for token in found & wanted:
                entry = slot(token)
                entry["jobs"].append({"id": job["id"], "name": f"Prompt {job['ordinal'] + 1}", "status": job["status"],
                                      "scene_id": job["scene_id"]})
                if job["status"] == "running":
                    entry["running"] += 1

        marks = ",".join("?" * len(wanted))
        wanted_list = list(wanted)
        if self._table_exists(db, "character_assets") and self._table_exists(db, "characters"):
            for asset in db.execute(f"""SELECT a.image_token,c.id,c.name FROM character_assets a
                                        JOIN characters c ON c.id=a.character_id WHERE a.image_token IN ({marks})""",
                                    wanted_list):
                slot(asset["image_token"])["characters"].append({"id": asset["id"], "name": asset["name"]})

        if self._table_exists(db, "scene_refs") and self._table_exists(db, "scenes"):
            for ref in db.execute(f"""SELECT r.id,r.image_token,r.status,s.id AS scene_id,s.ordinal,s.code
                                      FROM scene_refs r LEFT JOIN scenes s ON s.id=r.scene_id
                                      WHERE r.image_token IN ({marks})""", wanted_list):
                label = ref["code"] or (f"Cảnh {ref['ordinal'] + 1}" if ref["ordinal"] is not None else ref["scene_id"])
                slot(ref["image_token"])["scenes"].append({"id": ref["id"], "scene_id": ref["scene_id"],
                                                          "name": label, "status": ref["status"]})

        if self._table_exists(db, "reference_tasks"):
            for task in db.execute("SELECT id,kind,target_id,status,inputs,result_token FROM reference_tasks"):
                task_tokens = set(self._json_tokens(task["inputs"]))
                if task["result_token"] and MEDIA_ID.fullmatch(str(task["result_token"])):
                    task_tokens.add(task["result_token"])
                for token in task_tokens & wanted:
                    entry = slot(token)
                    entry["tasks"].append({"id": task["id"], "kind": task["kind"], "target_id": task["target_id"],
                                           "status": task["status"]})
                    if task["status"] in ("waiting", "running"):
                        entry["running"] += 1

        if self._table_exists(db, "reference_qc"):
            for qc in db.execute(f"SELECT id,kind,target_id,image_token,status FROM reference_qc WHERE image_token IN ({marks})",
                                 wanted_list):
                entry = slot(qc["image_token"])
                entry["tasks"].append({"id": qc["id"], "kind": "qc:" + str(qc["kind"]), "target_id": qc["target_id"],
                                       "status": qc["status"]})
                if qc["status"] in ("pending", "running"):
                    entry["running"] += 1

        if self._table_exists(db, "settings"):
            support = db.execute("SELECT value FROM settings WHERE key='support_bar'").fetchone()
            if support:
                try:
                    qr = (json.loads(support[0]) or {}).get("qr")
                except (TypeError, ValueError):
                    qr = None
                if qr in wanted:
                    slot(qr)["settings"].append({"key": "support_bar", "name": "Ảnh QR thanh hỗ trợ"})
        return result

    def public(self, row, usage=None):
        usage = usage or {}
        return {
            "id": row["media_id"], "media_type": row["media_type"], "source_type": row["source_type"],
            "display_name": row["display_name"], "original_filename": row["original_filename"],
            "mime_type": row["mime_type"], "file_size": row["file_size"], "width": row["width"], "height": row["height"],
            "sha256": row["sha256"], "category": row["category"], "created_at": row["created_at"],
            "updated_at": row["updated_at"], "linked_character_id": row["linked_character_id"],
            "linked_job_id": row["linked_job_id"], "linked_scene_id": row["linked_scene_id"],
            "used_by_jobs": len(usage.get("jobs", [])), "used_by_characters": len(usage.get("characters", [])),
            "used_by_scenes": len(usage.get("scenes", [])), "used_by_tasks": len(usage.get("tasks", [])),
            "running": usage.get("running", 0), "available": self.path(row) is not None,
        }

    def item(self, media_id):
        row = self.row(media_id)
        with self.store.connect() as db:
            usage = self.usage(db, [media_id]).get(media_id, {})
        item = self.public(row, usage)
        item["jobs"] = usage.get("jobs", [])
        item["characters"] = usage.get("characters", [])
        item["scenes"] = usage.get("scenes", [])
        item["tasks"] = usage.get("tasks", [])
        item["settings"] = usage.get("settings", [])
        return item

    def list(self, media_type=None, category=None, query="", source=None, limit=2000):
        clauses, params = ["hidden=0"], []
        if media_type in ("image", "video"):
            clauses.append("media_type=?")
            params.append(media_type)
        if category in CATEGORIES:
            clauses.append("category=?")
            params.append(category)
        if source in SOURCES:
            clauses.append("source_type=?")
            params.append(source)
        query = str(query or "").strip()[:100]
        if query:
            clauses.append("(display_name LIKE ? ESCAPE '\\' OR original_filename LIKE ? ESCAPE '\\')")
            pattern = "%" + re.sub(r"([%_\\])", r"\\\1", query) + "%"
            params += [pattern, pattern]
        with self.store.connect() as db:
            rows = db.execute(f"SELECT * FROM media WHERE {' AND '.join(clauses)} ORDER BY created_at DESC,rowid DESC LIMIT ?",
                              params + [int(limit)]).fetchall()
            usage = self.usage(db, [row["media_id"] for row in rows if row["media_type"] == "image"])
            totals = {row[0]: row[1] for row in db.execute(
                "SELECT media_type,count(*) FROM media WHERE hidden=0 GROUP BY media_type")}
        return {"items": [self.public(row, usage.get(row["media_id"])) for row in rows],
                "totals": {"all": sum(totals.values()), "image": totals.get("image", 0), "video": totals.get("video", 0)},
                "limits": self.limits()}

    # ---- sửa -----------------------------------------------------------------------------------------------------
    def update(self, media_id, changes):
        if not isinstance(changes, dict):
            raise MediaError("Dữ liệu không hợp lệ.")
        fields = {}
        if "display_name" in changes:
            name = clean_name(changes["display_name"], "")
            if not name:
                raise MediaError("Tên hiển thị không được để trống.")
            fields["display_name"] = name
        if "category" in changes:
            if changes["category"] not in CATEGORIES:
                raise MediaError("Phân loại phải là Nhân vật, Sản phẩm, Tham chiếu hoặc Khác.")
            fields["category"] = changes["category"]
        if not fields:
            raise MediaError("Không có thay đổi nào.")
        self.row(media_id)
        with self.store.connect() as db:
            db.execute(f"UPDATE media SET {','.join(k + '=?' for k in fields)},updated_at=? WHERE media_id=? AND hidden=0",
                       list(fields.values()) + [time.time(), media_id])
        return self.item(media_id)

    # ---- xóa -----------------------------------------------------------------------------------------------------
    def referenced(self, db):
        """Mọi token ảnh hệ thống còn tham chiếu (jobs.images, jobs.ref_images, character_assets, scene_refs,
        reference_tasks, reference_qc, support_bar)."""
        tokens = set()
        job_cols = {r["name"] for r in db.execute("PRAGMA table_info(jobs)")}
        sel_cols = "images" + (",ref_images" if "ref_images" in job_cols else "")
        for row in db.execute(f"SELECT {sel_cols} FROM jobs"):
            tokens.update(self._json_tokens(row["images"]))
            if "ref_images" in job_cols:
                tokens.update(self._json_tokens(row["ref_images"]))
        tokens.update(self.store.characters.referenced_tokens(db))
        if self._table_exists(db, "scene_refs"):
            tokens.update(r["image_token"] for r in db.execute("SELECT image_token FROM scene_refs") if r["image_token"])
        if self._table_exists(db, "reference_tasks"):
            for r in db.execute("SELECT inputs,result_token FROM reference_tasks"):
                tokens.update(self._json_tokens(r["inputs"]))
                if r["result_token"]:
                    tokens.add(r["result_token"])
        if self._table_exists(db, "reference_qc"):
            tokens.update(r["image_token"] for r in db.execute("SELECT image_token FROM reference_qc") if r["image_token"])
        if self._table_exists(db, "settings"):
            support = db.execute("SELECT value FROM settings WHERE key='support_bar'").fetchone()
            if support:
                try:
                    qr = (json.loads(support[0]) or {}).get("qr")
                    if qr:
                        tokens.add(qr)
                except (TypeError, ValueError):
                    pass
        return tokens

    def delete(self, media_ids, confirmed=False):
        """Xóa khỏi thư viện. Từ chối ảnh đang được tác vụ chạy sử dụng. Ảnh còn được prompt / nhân vật / ảnh cảnh /
        Reference Studio dùng cần confirmed=True; khi đó chỉ ẩn (soft delete) và GIỮ nguyên file để tránh mất dữ liệu."""
        if (not isinstance(media_ids, list) or not 1 <= len(media_ids) <= 500 or
                any(not isinstance(item, str) or not MEDIA_ID.fullmatch(item) for item in media_ids)):
            raise MediaError("Chọn từ 1 đến 500 media hợp lệ để xóa.")
        media_ids = list(dict.fromkeys(media_ids))
        files = []
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            marks = ",".join("?" * len(media_ids))
            rows = db.execute(f"SELECT * FROM media WHERE media_id IN ({marks}) AND hidden=0", media_ids).fetchall()
            if len(rows) != len(media_ids):
                raise MediaError("Một số media đã bị xóa hoặc không tồn tại. Bấm Làm mới.")
            usage = self.usage(db, media_ids)
            running = [row["display_name"] for row in rows if usage.get(row["media_id"], {}).get("running")]
            if running:
                raise MediaError("Không xóa được ảnh đang được tác vụ chạy sử dụng: " + ", ".join(running[:5]) +
                                 ". Đợi tác vụ xong rồi thử lại.")
            dependent = {row["media_id"]: usage[row["media_id"]] for row in rows if row["media_id"] in usage}
            if dependent and not confirmed:
                raise MediaInUse(f"{len(dependent)} ảnh đang được prompt, nhân vật hoặc cảnh tham chiếu dùng. "
                                 "Ảnh sẽ chỉ bị ẩn khỏi thư viện, file được giữ nguyên để không mất dữ liệu.", dependent)
            all_referenced = self.referenced(db)
            removed = hidden = 0
            for row in rows:
                in_data = not row["storage_root"]
                still_used = row["media_id"] in dependent or row["media_id"] in all_referenced
                if row["media_type"] == "image" and in_data and not still_used:
                    db.execute("DELETE FROM media WHERE media_id=?", (row["media_id"],))
                    db.execute("DELETE FROM image_library WHERE token=?", (row["media_id"],))
                    path = self.path(row)
                    if path:
                        files.append(path)
                    removed += 1
                else:  # còn được dùng, hoặc là file kết quả ngoài thư mục dữ liệu: chỉ ẩn (soft delete), không xóa file
                    db.execute("UPDATE media SET hidden=1,updated_at=? WHERE media_id=?", (time.time(), row["media_id"]))
                    db.execute("DELETE FROM image_library WHERE token=?", (row["media_id"],))
                    hidden += 1
        for path in files:
            path.unlink(missing_ok=True)
        return {"deleted": removed, "hidden": hidden}

    def restore(self, media_ids):
        """Khôi phục các media đã ẩn (soft delete) nếu file vẫn còn trên đĩa."""
        if (not isinstance(media_ids, list) or not 1 <= len(media_ids) <= 500 or
                any(not isinstance(item, str) or not MEDIA_ID.fullmatch(item) for item in media_ids)):
            raise MediaError("Chọn từ 1 đến 500 media hợp lệ để khôi phục.")
        media_ids = list(dict.fromkeys(media_ids))
        restored = 0
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            marks = ",".join("?" * len(media_ids))
            rows = db.execute(f"SELECT * FROM media WHERE media_id IN ({marks}) AND hidden=1", media_ids).fetchall()
            now = time.time()
            for row in rows:
                if self.path(row) is not None:
                    db.execute("UPDATE media SET hidden=0,updated_at=? WHERE media_id=?", (now, row["media_id"]))
                    restored += 1
        return {"restored": restored}

    def integrity_check(self):
        """Kiểm tra tính toàn vẹn giữa bảng media, tham chiếu và file thực tế trên đĩa."""
        missing_files, dangling_refs = [], []
        with self.store.connect() as db:
            rows = db.execute("SELECT * FROM media WHERE hidden=0").fetchall()
            for row in rows:
                if self.path(row) is None:
                    missing_files.append({"id": row["media_id"], "name": row["display_name"], "path": row["relative_path"]})
            for token in sorted(self.referenced(db)):
                if MEDIA_ID.fullmatch(str(token)) and not self.store.image_file(token):
                    dangling_refs.append(token)
        return {"ok": not missing_files and not dangling_refs, "missing_files": missing_files, "dangling_refs": dangling_refs}

    def purge_hidden(self):
        """Khi khởi động: ảnh đã ẩn mà không còn bất kỳ bảng nào tham chiếu mới xóa hẳn bản ghi và file."""
        files = []
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            used = self.referenced(db)
            for row in db.execute("SELECT * FROM media WHERE hidden=1 AND media_type='image' AND storage_root=''").fetchall():
                if row["media_id"] in used:
                    continue
                db.execute("DELETE FROM media WHERE media_id=?", (row["media_id"],))
                db.execute("DELETE FROM image_library WHERE token=?", (row["media_id"],))
                path = self.path(row)
                if path:
                    files.append(path)
        for path in files:
            path.unlink(missing_ok=True)
        return len(files)

    # ---- đồng bộ kết quả do tool tạo -----------------------------------------------------------------------------
    def sync_generated(self):
        """Thêm video Muse đã tải và ảnh nhân vật (Character Master) vào thư viện. Không chép, không đổi tên file.
        Chạy lại nhiều lần không tạo bản ghi trùng (khóa duy nhất theo vị trí file và SHA-256 ảnh)."""
        added = 0
        with self.store.connect() as db:
            known = {tuple(row) for row in db.execute("SELECT linked_job_id,storage_root,relative_path FROM media "
                                                      "WHERE media_type='video' AND linked_job_id IS NOT NULL")}
            jobs = db.execute("""SELECT id,ordinal,output,scene_id,updated FROM jobs WHERE status='done'
                                 AND output IS NOT NULL AND output!=''""").fetchall()
            assets = db.execute("""SELECT a.image_token,a.origin,a.created,a.character_id,c.name FROM character_assets a
                                   JOIN characters c ON c.id=a.character_id
                                   WHERE a.image_token NOT IN (SELECT media_id FROM media)""").fetchall()
        for job in jobs:
            path = Path(job["output"])
            if (job["id"], str(path.parent), path.name) in known:
                continue  # so cả vị trí file: tác vụ chạy lại ra file mới "(2)" thì vẫn phải thêm vào thư viện
            if path.suffix.lower() != ".mp4" or not path.is_file():
                continue
            path = path.resolve()
            now = time.time()
            with self.store.connect() as db:
                cursor = db.execute(
                    """INSERT OR IGNORE INTO media(media_id,media_type,source_type,display_name,original_filename,storage_root,
                       relative_path,mime_type,file_size,sha256,category,created_at,updated_at,linked_job_id,linked_scene_id)
                       VALUES(?,'video','generated',?,?,?,?,'video/mp4',?,'','other',?,?,?,?)""",
                    (uuid.uuid4().hex, f"Prompt {job['ordinal'] + 1}", path.name, str(path.parent), path.name,
                     path.stat().st_size, job["updated"] or now, now, job["id"], job["scene_id"]))
                added += cursor.rowcount
        for asset in assets:
            image = self.store.image_file(asset["image_token"])
            if not image:
                continue
            with self.store.connect() as db:
                added += int(self.insert_existing(
                    db, asset["image_token"], image[0], "uploaded" if asset["origin"] == "upload" else "generated",
                    asset["name"], asset["created"], "character", character_id=asset["character_id"]))
        return added
