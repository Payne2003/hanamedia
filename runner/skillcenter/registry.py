"""Sổ kỹ năng (Skill Registry).

Mô hình:
- Bản ĐANG DÙNG của một kỹ năng là thư mục <HanaMedia>/workflows/<workflow>/skills/<tên>/ (đúng chỗ cũ, workflow cũ chạy như
  trước). Trạng thái của nó: Published (được đồng bộ cho Claude Code / Codex) hoặc Disabled (không đồng bộ).
- Mọi thay đổi mới (nhập từ zip / thư mục, sửa tay, đề xuất từ lỗi video) là một BẢN ỨNG VIÊN trong
  <HanaMedia>/skillcenter/staging/<mã ứng viên>/<tên>/ đi qua Draft → Testing → Approved → Published. Bản đang dùng không bị
  đụng tới cho đến khi Super Admin phát hành một ứng viên đã qua kiểm thử.
- Mỗi lần phát hành / rollback: chụp lại bản đang dùng vào skillcenter/versions/<workflow>/<tên>/<phiên bản>/.
Dữ liệu sổ: skillcenter/registry.sqlite3 (đi theo thư mục HanaMedia).
"""
import difflib
import hashlib
import json
import re
import shutil
import sqlite3
from contextlib import contextmanager
import threading
import time
import uuid
from pathlib import Path

from . import manifest as mf
from .security import find_secrets, redact

CANDIDATE_STATES = ("Draft", "Testing", "Approved", "Published", "Rejected")
TEXT_TYPES = {".md", ".txt", ".json", ".yaml", ".yml", ".csv", ".py", ".js", ".sh", ".ps1", ".html", ".css", ".xml", ".toml"}
IGNORE = shutil.ignore_patterns(".git", "__pycache__", "*.pyc", "node_modules", ".DS_Store")
# Chỉ dẫn không được phép xuất hiện trong kỹ năng (đề bài: không vượt CAPTCHA, giới hạn nền tảng, xác minh tài khoản).
POLICY = [
    (re.compile(r"(?i)(bypass|solve|vượt|giải)\s+(the\s+)?captcha"), "Không được hướng dẫn vượt / giải CAPTCHA."),
    (re.compile(r"(?i)(đọc|lấy|read|fetch)\s+(mã\s+)?(otp|one[- ]time)"), "Không được hướng dẫn tự đọc mã OTP / xác minh."),
    (re.compile(r"(?i)(evade|bypass|né|lách)\s+(rate[- ]?limit|giới hạn)"), "Không được hướng dẫn lách giới hạn nền tảng."),
    (re.compile(r"(?i)(tự\s+gửi\s+lại|auto[- ]?resubmit)\s+(video|tác vụ)"), "Không được tự gửi lại tác vụ tạo video tốn phí."),
]


NEGATION = re.compile(r"(?i)(không|chẳng|cấm|tuyệt đối không|never|do not|don't|must not|no)\W+(\w+\W+){0,3}$")


def policy_hit(pattern, text):
    """Có chỉ dẫn vi phạm chính sách không. Câu cấm ("KHÔNG vượt CAPTCHA", "never bypass captcha") không tính."""
    for match in pattern.finditer(text):
        before = text[max(0, match.start() - 40):match.start()]
        if not NEGATION.search(before):
            return True
    return False


class RegistryError(ValueError):
    pass


def tree_hash(folder):
    """sha256 của cả thư mục (đường dẫn tương đối + nội dung), bỏ skill.json (metadata quản lý, không phải nội dung kỹ năng)."""
    folder = Path(folder)
    digest = hashlib.sha256()
    if not folder.is_dir():
        return ""
    for file in sorted(p for p in folder.rglob("*") if p.is_file()):
        rel = file.relative_to(folder).as_posix()
        if rel == mf.MANIFEST or any(part in (".git", "__pycache__") for part in file.parts):
            continue
        digest.update(rel.encode() + b"\0")
        try:
            digest.update(file.read_bytes())
        except OSError:
            digest.update(b"<unreadable>")
        digest.update(b"\0")
    return digest.hexdigest()


def text_files(folder):
    out = {}
    for file in sorted(Path(folder).rglob("*")):
        if file.is_file() and file.suffix.lower() in TEXT_TYPES and file.name != mf.MANIFEST:
            try:
                out[file.relative_to(folder).as_posix()] = file.read_text(encoding="utf-8", errors="replace")
            except OSError:
                pass
    return out


def diff(old_folder, new_folder, limit=60000):
    """Unified diff giữa hai thư mục kỹ năng (chỉ file văn bản)."""
    old = text_files(old_folder) if old_folder and Path(old_folder).is_dir() else {}
    new = text_files(new_folder) if new_folder and Path(new_folder).is_dir() else {}
    chunks = []
    for rel in sorted(set(old) | set(new)):
        if old.get(rel) == new.get(rel):
            continue
        chunks.extend(difflib.unified_diff((old.get(rel) or "").splitlines(True), (new.get(rel) or "").splitlines(True),
                                           f"a/{rel}", f"b/{rel}"))
    text = "".join(chunks)
    return text if len(text) <= limit else text[:limit] + "\n… (cắt bớt)\n"


def run_checks(folder, live_manifest=None):
    """Kiểm thử GIẢ LẬP (tĩnh, không gọi AI): định dạng, thông tin xác thực, chính sách, test khai báo trong skill.json và
    test của bản đang dùng (hồi quy). Trả về {"ok", "kind": "simulated", "checks": [...]}."""
    folder = Path(folder)
    checks = []

    def add(name, ok, detail=""):
        checks.append({"name": name, "ok": bool(ok), "detail": str(detail)[:600]})

    problems = mf.validate_skill(folder)
    add("Định dạng SKILL.md + skill.json", not problems, "; ".join(problems))
    files = text_files(folder)
    secrets = [s for text in files.values() for s in find_secrets(text)]
    add("Không chứa thông tin xác thực", not secrets, ", ".join(secrets))
    violations = sorted({message for text in files.values() for pattern, message in POLICY if policy_hit(pattern, text)})
    add("Chính sách nền tảng", not violations, " ".join(violations))
    data, _ = mf.read(folder)
    body = "\n".join(files.values())
    tests = [("", t) for t in data.get("tests") or []]
    if live_manifest:
        own = {t["name"] for t in data.get("tests") or []}
        tests += [("Hồi quy · ", t) for t in live_manifest.get("tests") or [] if t["name"] not in own]
    for prefix, test in tests:
        missing = [s for s in test["must_contain"] if s not in body]
        forbidden = [s for s in test["must_not_contain"] if s in body]
        heads = [h for h in test["sections"] if not re.search(r"^#+\s*" + re.escape(h), body, re.M)]
        detail = "; ".join(filter(None, [
            ("thiếu: " + " | ".join(missing)) if missing else "", ("không được có: " + " | ".join(forbidden)) if forbidden else "",
            ("thiếu mục: " + " | ".join(heads)) if heads else ""]))
        add(prefix + test["name"], not (missing or forbidden or heads), detail)
    return {"ok": all(c["ok"] for c in checks), "kind": "simulated", "checks": checks}


class Registry:
    def __init__(self, home_getter):
        self.home_getter = home_getter
        self.lock = threading.RLock()

    # ---- đường dẫn ----
    @property
    def home(self):
        return Path(self.home_getter())

    @property
    def base(self):
        return self.home / "skillcenter"

    @property
    def workflows_root(self):
        return self.home / "workflows"

    def live_folder(self, skill_id):
        workflow, name = self.split(skill_id)
        return self.workflows_root / workflow / "skills" / name

    @staticmethod
    def split(skill_id):
        match = re.fullmatch(r"([a-z0-9-]{1,40})/([a-z0-9][a-z0-9-]{0,63})", str(skill_id or ""))
        if not match:
            raise RegistryError("Mã kỹ năng không hợp lệ.")
        return match.group(1), match.group(2)

    def _open(self):
        self.base.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.base / "registry.sqlite3", timeout=10)
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE IF NOT EXISTS skills (id TEXT PRIMARY KEY, workflow TEXT, name TEXT, version TEXT, state TEXT,
                category TEXT, sha TEXT, errors TEXT, updated REAL);
            CREATE TABLE IF NOT EXISTS versions (id INTEGER PRIMARY KEY AUTOINCREMENT, skill_id TEXT, version TEXT, sha TEXT,
                path TEXT, note TEXT, by TEXT, created REAL);
            CREATE TABLE IF NOT EXISTS candidates (id TEXT PRIMARY KEY, skill_id TEXT, source TEXT, state TEXT,
                base_version TEXT, base_sha TEXT, sha TEXT, approved_sha TEXT, note TEXT, info TEXT, created REAL, updated REAL);
            CREATE TABLE IF NOT EXISTS tests (id INTEGER PRIMARY KEY AUTOINCREMENT, skill_id TEXT, candidate_id TEXT, sha TEXT,
                kind TEXT, ok INTEGER, result TEXT, created REAL);
            CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL, actor TEXT, action TEXT,
                target TEXT, detail TEXT);
        """)
        from ..db_schema import ensure_version
        ensure_version(db, "skill_registry", 1, "Skill Center registry schema")
        return db

    @contextmanager
    def connect(self):
        """Kết nối có giao dịch, luôn đóng sau khi dùng (with self.connect() as db)."""
        from ..db_schema import sqlite_transaction

        with sqlite_transaction(self._open) as db:
            yield db

    def audit(self, actor, action, target, detail=""):
        with self.lock, self.connect() as db:
            db.execute("INSERT INTO audit(at,actor,action,target,detail) VALUES(?,?,?,?,?)",
                       (time.time(), str(actor)[:40], str(action)[:40], str(target)[:200], redact(detail)[:2000]))

    def audit_log(self, limit=200):
        with self.connect() as db:
            return [dict(r) for r in db.execute("SELECT * FROM audit ORDER BY id DESC LIMIT ?", (int(limit),))]

    # ---- quét + migration ----
    def scan(self, actor="system"):
        """Đưa mọi kỹ năng trong workflows/*/skills/ vào sổ. Kỹ năng cũ chưa có skill.json: tạo skill.json mặc định
        (Published, 1.0.0) và chụp phiên bản đầu. Trả về danh sách kỹ năng."""
        found = []
        with self.lock:
            for skill_md in sorted(self.workflows_root.glob("*/skills/*/SKILL.md")) if self.workflows_root.is_dir() else []:
                folder = skill_md.parent
                workflow = folder.parent.parent.name
                if not re.fullmatch(r"[a-z0-9-]{1,40}", workflow) or not mf.NAME.match(folder.name):
                    continue
                created = False
                if not (folder / mf.MANIFEST).is_file():
                    mf.write(folder, mf.default(workflow, folder.name, skill_md.read_text(encoding="utf-8", errors="replace"),
                                                category=self.guess_category(folder.name)))
                    created = True
                data, errors = mf.read(folder, workflow)
                errors = errors + [e for e in mf.validate_skill(folder) if e not in errors]
                sha = tree_hash(folder)
                with self.connect() as db:
                    db.execute("INSERT INTO skills(id,workflow,name,version,state,category,sha,errors,updated) VALUES(?,?,?,?,?,?,?,?,?) "
                               "ON CONFLICT(id) DO UPDATE SET version=excluded.version, state=excluded.state, category=excluded.category,"
                               " sha=excluded.sha, errors=excluded.errors, updated=excluded.updated",
                               (data["id"], workflow, folder.name, data["version"], data["state"], data["category"], sha,
                                json.dumps(errors, ensure_ascii=False), time.time()))
                    has_version = db.execute("SELECT 1 FROM versions WHERE skill_id=? LIMIT 1", (data["id"],)).fetchone()
                if created or not has_version:
                    self.snapshot(data["id"], data["version"], "Bản đầu (đưa vào Skill Registry)", actor)
                found.append(data["id"])
            with self.connect() as db:
                known = [r["id"] for r in db.execute("SELECT id FROM skills")]
                gone = [k for k in known if k not in found and not self.live_folder(k).is_dir()]
                for key in gone:
                    db.execute("DELETE FROM skills WHERE id=?", (key,))
        return self.skills()

    @staticmethod
    def guess_category(name):
        rules = (("analy", "analysis"), ("phan-tich", "analysis"), ("prompt", "prompt"), ("asset", "character"),
                 ("character", "character"), ("nhan-vat", "character"), ("render", "rendering"), ("quality", "qc"),
                 ("review", "qc"), ("kiem", "qc"), ("thoai", "narration"), ("voice", "narration"), ("edit", "editing"),
                 ("script", "content"), ("kich-ban", "content"), ("outline", "content"), ("suon", "content"),
                 ("style", "content"), ("workflow", "system"))
        for key, category in rules:
            if key in name:
                return category
        return "other"

    def skills(self):
        with self.connect() as db:
            rows = [dict(r) for r in db.execute("SELECT * FROM skills ORDER BY workflow, name")]
            pending = {r["skill_id"]: r["n"] for r in db.execute(
                "SELECT skill_id, count(*) n FROM candidates WHERE state IN ('Draft','Testing','Approved') GROUP BY skill_id")}
        for row in rows:
            row["errors"] = json.loads(row["errors"] or "[]")
            row["candidates"] = pending.get(row["id"], 0)
            data, _ = mf.read(self.live_folder(row["id"]), row["workflow"])
            row["description"] = data["description"]
            row["engines"] = data["engines"]
            row["status"] = data["status"]
        return rows

    def manifest(self, skill_id):
        folder = self.live_folder(skill_id)
        if not (folder / "SKILL.md").is_file():
            raise RegistryError("Không tìm thấy kỹ năng.")
        data, errors = mf.read(folder)
        return {"manifest": data, "errors": errors, "skill_md": (folder / "SKILL.md").read_text(encoding="utf-8", errors="replace"),
                "versions": self.versions(skill_id), "candidates": self.candidates(skill_id)}

    def set_live_state(self, skill_id, state, actor):
        """Bật / tắt bản đang dùng (Published ↔ Disabled). Disabled: lần đồng bộ sau gỡ bản sao do tool tạo."""
        if state not in ("Published", "Disabled"):
            raise RegistryError("Bản đang dùng chỉ có thể Published hoặc Disabled.")
        with self.lock:
            folder = self.live_folder(skill_id)
            data, errors = mf.read(folder)
            if errors:
                raise RegistryError("; ".join(errors))
            data["state"] = state
            mf.write(folder, data)
            self.audit(actor, "state", skill_id, state)
            self.scan(actor)
            return data

    # ---- phiên bản ----
    def snapshot(self, skill_id, version, note, actor):
        workflow, name = self.split(skill_id)
        source = self.live_folder(skill_id)
        if not source.is_dir():
            return None
        target = self.base / "versions" / workflow / name / f"{version}-{int(time.time() * 1000)}-{uuid.uuid4().hex[:6]}"
        shutil.copytree(source, target, ignore=IGNORE)
        with self.lock, self.connect() as db:
            db.execute("INSERT INTO versions(skill_id,version,sha,path,note,by,created) VALUES(?,?,?,?,?,?,?)",
                       (skill_id, version, tree_hash(source), str(target.relative_to(self.base)), str(note)[:600],
                        str(actor)[:40], time.time()))
        return target

    def versions(self, skill_id):
        with self.connect() as db:
            return [dict(r) for r in db.execute("SELECT * FROM versions WHERE skill_id=? ORDER BY id DESC", (skill_id,))]

    def version_diff(self, skill_id, version_id):
        """Chỉ đọc: unified diff từ một phiên bản đã chụp tới bản đang dùng (không đổi gì)."""
        with self.connect() as db:
            row = db.execute("SELECT * FROM versions WHERE id=? AND skill_id=?", (int(version_id), skill_id)).fetchone()
        if not row:
            raise RegistryError("Không tìm thấy phiên bản.")
        source = self.base / row["path"]
        if not (source / "SKILL.md").is_file():
            raise RegistryError("Bản chụp phiên bản đã mất.")
        return {"skill_id": skill_id, "version": row["version"], "diff": diff(source, self.live_folder(skill_id))}

    def rollback(self, skill_id, version_id, actor):
        """Khôi phục một phiên bản đã chụp. Bản hiện tại được chụp lại trước; phiên bản mới = tăng patch."""
        with self.connect() as db:
            row = db.execute("SELECT * FROM versions WHERE id=? AND skill_id=?", (int(version_id), skill_id)).fetchone()
        if not row:
            raise RegistryError("Không tìm thấy phiên bản.")
        source = self.base / row["path"]
        if not (source / "SKILL.md").is_file():
            raise RegistryError("Bản chụp phiên bản đã mất.")
        live = self.live_folder(skill_id)
        current, _ = mf.read(live)
        self.snapshot(skill_id, current["version"], "Chụp trước khi rollback", actor)
        restored, _ = mf.read(source)
        new_version = mf.bump(current["version"])
        self._replace_live(live, source)
        restored.update(version=new_version, state="Published")
        restored["changelog"] = current.get("changelog", []) + [{
            "version": new_version, "date": time.strftime("%Y-%m-%d %H:%M"), "by": actor,
            "note": f"Rollback về bản {row['version']}"}]
        mf.write(live, restored)
        self._changelog_md(skill_id, new_version, f"Rollback về bản {row['version']}", actor)
        self.audit(actor, "rollback", skill_id, f"{current['version']} → {row['version']} (= {new_version})")
        self.scan(actor)
        return restored

    def _replace_live(self, live, source):
        temp = live.with_name(f".{live.name}.new")
        shutil.rmtree(temp, ignore_errors=True)
        shutil.copytree(source, temp, ignore=IGNORE)
        old = live.with_name(f".{live.name}.old")
        shutil.rmtree(old, ignore_errors=True)
        if live.exists():
            live.rename(old)
        temp.rename(live)
        shutil.rmtree(old, ignore_errors=True)

    def _changelog_md(self, skill_id, version, note, actor):
        workflow, name = self.split(skill_id)
        path = self.workflows_root / workflow / "CHANGELOG.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(f"\n## {time.strftime('%Y-%m-%d %H:%M')} · {name} {version} · Skill Center ({actor})\n{redact(note)}\n")

    # ---- bản ứng viên ----
    def candidate_folder(self, candidate_id):
        if not re.fullmatch(r"[a-f0-9]{12}", str(candidate_id or "")):
            raise RegistryError("Mã bản ứng viên không hợp lệ.")
        with self.connect() as db:
            row = db.execute("SELECT skill_id FROM candidates WHERE id=?", (candidate_id,)).fetchone()
        if not row:
            raise RegistryError("Không tìm thấy bản ứng viên.")
        return self.base / "staging" / candidate_id / self.split(row["skill_id"])[1]

    def create_candidate(self, skill_id, source_folder, source, note, actor, info=None):
        """Chép một thư mục kỹ năng vào khu chờ (Draft). Bản đang dùng không bị đụng."""
        workflow, name = self.split(skill_id)
        if not (self.workflows_root / workflow / "workflow.json").is_file():
            raise RegistryError("Không tìm thấy workflow.")
        candidate_id = uuid.uuid4().hex[:12]
        target = self.base / "staging" / candidate_id / name
        shutil.copytree(source_folder, target, ignore=IGNORE)
        live = self.live_folder(skill_id)
        live_data = mf.read(live)[0] if (live / "SKILL.md").is_file() else None
        data, _ = mf.read(target, workflow)
        data.pop("migrated", None)
        data["id"] = skill_id
        data["state"] = "Draft"
        if live_data:  # giữ phiên bản / changelog / test của bản đang dùng làm nền
            data["version"] = live_data["version"]
            data["changelog"] = live_data.get("changelog", [])
            own = {t["name"] for t in data.get("tests") or []}
            data["tests"] = (data.get("tests") or []) + [t for t in live_data.get("tests") or [] if t["name"] not in own]
        mf.write(target, data)
        now = time.time()
        with self.lock, self.connect() as db:
            db.execute("INSERT INTO candidates(id,skill_id,source,state,base_version,base_sha,sha,approved_sha,note,info,created,updated)"
                       " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                       (candidate_id, skill_id, str(source)[:40], "Draft", live_data["version"] if live_data else "",
                        tree_hash(live) if live_data else "", tree_hash(target), "", redact(note)[:2000],
                        json.dumps(info or {}, ensure_ascii=False), now, now))
        self.audit(actor, "candidate", skill_id, f"{candidate_id} · {source} · {note}")
        return self.candidate(candidate_id)

    def candidate(self, candidate_id):
        folder = self.candidate_folder(candidate_id)
        with self.connect() as db:
            row = dict(db.execute("SELECT * FROM candidates WHERE id=?", (candidate_id,)).fetchone())
            tests = [dict(r) for r in db.execute("SELECT * FROM tests WHERE candidate_id=? ORDER BY id DESC LIMIT 10", (candidate_id,))]
        for test in tests:
            test["result"] = json.loads(test["result"] or "{}")
        row["info"] = json.loads(row["info"] or "{}")
        row["tests"] = tests
        row["current_sha"] = tree_hash(folder)
        row["changed_since_test"] = bool(tests) and tests[0]["sha"] != row["current_sha"]
        row["manifest"] = mf.read(folder)[0]
        row["skill_md"] = (folder / "SKILL.md").read_text(encoding="utf-8", errors="replace") if (folder / "SKILL.md").is_file() else ""
        row["diff"] = diff(self.live_folder(row["skill_id"]), folder)
        return row

    def candidates(self, skill_id=None, states=None):
        query, args = "SELECT id, skill_id, source, state, base_version, note, created, updated FROM candidates", []
        where = []
        if skill_id:
            where.append("skill_id=?")
            args.append(skill_id)
        if states:
            where.append(f"state IN ({','.join('?' * len(states))})")
            args += list(states)
        if where:
            query += " WHERE " + " AND ".join(where)
        with self.connect() as db:
            return [dict(r) for r in db.execute(query + " ORDER BY updated DESC LIMIT 200", args)]

    def _state(self, candidate_id, state, actor, extra=None):
        with self.lock, self.connect() as db:
            sets, args = ["state=?", "updated=?"], [state, time.time()]
            for key, value in (extra or {}).items():
                sets.append(f"{key}=?")
                args.append(value)
            db.execute(f"UPDATE candidates SET {', '.join(sets)} WHERE id=?", args + [candidate_id])
        self.audit(actor, state.lower(), candidate_id)

    def save_candidate_file(self, candidate_id, rel, text, actor):
        """Sửa một file văn bản của bản nháp (chỉ khi Draft / Testing). Sửa xong → về Draft, phải kiểm thử lại."""
        row = self.candidate(candidate_id)
        if row["state"] not in ("Draft", "Testing"):
            raise RegistryError("Chỉ sửa được bản ở trạng thái Draft / Testing.")
        folder = self.candidate_folder(candidate_id)
        target = (folder / str(rel)).resolve()
        if not target.is_relative_to(folder.resolve()) or target.suffix.lower() not in TEXT_TYPES:
            raise RegistryError("Đường dẫn file không hợp lệ.")
        text = str(text or "")
        if len(text.encode("utf-8")) > mf.MAX_SKILL_MD:
            raise RegistryError("Nội dung quá lớn.")
        if target.name == mf.MANIFEST:
            try:
                data, errors = mf.clean(json.loads(text), *self.split(row["skill_id"]))
            except ValueError:
                raise RegistryError("skill.json không phải JSON hợp lệ.") from None
            if errors:
                raise RegistryError("; ".join(errors))
            data["state"] = "Draft"
            mf.write(folder, data)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8", newline="\n")
        self._state(candidate_id, "Draft", actor, {"sha": tree_hash(folder), "approved_sha": ""})
        return self.candidate(candidate_id)

    def test_candidate(self, candidate_id, actor, engine_result=None):
        """Kiểm thử bản ứng viên. engine_result (nếu có) là kết quả chạy thật bằng Claude Code / Codex, ghi riêng loại 'engine'."""
        row = self.candidate(candidate_id)
        if row["state"] not in ("Draft", "Testing", "Approved"):
            raise RegistryError("Bản này không còn kiểm thử được.")
        folder = self.candidate_folder(candidate_id)
        live = self.live_folder(row["skill_id"])
        live_manifest = mf.read(live)[0] if (live / "SKILL.md").is_file() else None
        result = run_checks(folder, live_manifest)
        sha = tree_hash(folder)
        with self.lock, self.connect() as db:
            db.execute("INSERT INTO tests(skill_id,candidate_id,sha,kind,ok,result,created) VALUES(?,?,?,?,?,?,?)",
                       (row["skill_id"], candidate_id, sha, result["kind"], int(result["ok"]),
                        json.dumps(result, ensure_ascii=False), time.time()))
            if engine_result is not None:
                db.execute("INSERT INTO tests(skill_id,candidate_id,sha,kind,ok,result,created) VALUES(?,?,?,?,?,?,?)",
                           (row["skill_id"], candidate_id, sha, "engine", int(bool(engine_result.get("ok"))),
                            json.dumps(engine_result, ensure_ascii=False), time.time()))
        self._state(candidate_id, "Testing", actor, {"sha": sha, "approved_sha": ""})
        self.audit(actor, "test", candidate_id, "đạt" if result["ok"] else "không đạt")
        return self.candidate(candidate_id)

    def approve(self, candidate_id, actor):
        row = self.candidate(candidate_id)
        if row["state"] != "Testing":
            raise RegistryError("Phải kiểm thử trước khi duyệt.")
        latest = next((t for t in row["tests"] if t["kind"] == "simulated"), None)
        if not latest or latest["sha"] != row["current_sha"]:
            raise RegistryError("Bản đã thay đổi sau lần kiểm thử gần nhất: kiểm thử lại.")
        if not latest["ok"]:
            raise RegistryError("Kiểm thử chưa đạt: không duyệt được.")
        engine = next((t for t in row["tests"] if t["kind"] == "engine" and t["sha"] == row["current_sha"]), None)
        if engine and not engine["ok"]:
            raise RegistryError("Lần chạy thử bằng AI Engine không đạt: không duyệt được.")
        self._state(candidate_id, "Approved", actor, {"approved_sha": row["current_sha"]})
        return self.candidate(candidate_id)

    def reject(self, candidate_id, actor, note=""):
        row = self.candidate(candidate_id)
        if row["state"] in ("Published", "Rejected"):
            raise RegistryError("Bản này đã đóng.")
        self._state(candidate_id, "Rejected", actor, {"note": (row["note"] + "\nTừ chối: " + redact(note))[:2000]})
        return self.candidate(candidate_id)

    def publish(self, candidate_id, actor, note=""):
        """Phát hành bản đã duyệt: chụp bản đang dùng → thay bằng ứng viên → tăng phiên bản → ghi changelog."""
        with self.lock:
            row = self.candidate(candidate_id)
            if row["state"] != "Approved":
                raise RegistryError("Chỉ phát hành bản đã duyệt (Approved).")
            if row["current_sha"] != row["approved_sha"]:
                raise RegistryError("Bản đã thay đổi sau khi duyệt: kiểm thử và duyệt lại.")
            folder = self.candidate_folder(candidate_id)
            live = self.live_folder(row["skill_id"])
            if row["base_sha"] and live.is_dir() and tree_hash(live) != row["base_sha"]:
                raise RegistryError("Bản đang dùng đã thay đổi sau khi tạo ứng viên này (có người / AI sửa): tạo ứng viên mới từ bản hiện tại.")
            data, _ = mf.read(folder)
            if live.is_dir():
                current, _ = mf.read(live)
                if row["base_version"] and current.get("version") != row["base_version"]:
                    raise RegistryError("Manifest bản đang dùng đã thay đổi phiên bản sau khi tạo ứng viên này: tạo ứng viên mới để tránh ghi đè.")
                self.snapshot(row["skill_id"], current["version"], "Chụp trước khi phát hành", actor)
                version = mf.bump(current["version"], "minor" if row["source"] in ("import", "edit") else "patch")
                # Giữ nguyên lịch sử changelog của bản đang dùng để không mất nhật ký phiên bản cũ
                data["changelog"] = list(current.get("changelog") or [])
            else:
                version = data.get("version") or "1.0.0"
            message = note or row["note"] or "Phát hành bản ứng viên"
            self._replace_live(live, folder)
            data.update(version=version, state="Published")
            data["changelog"] = (data.get("changelog") or []) + [{"version": version, "date": time.strftime("%Y-%m-%d %H:%M"),
                                                                  "note": redact(message)[:600], "by": actor}]
            mf.write(live, data)
            self._changelog_md(row["skill_id"], version, message, actor)
            self._state(candidate_id, "Published", actor)
            self.snapshot(row["skill_id"], version, message, actor)
            self.audit(actor, "publish", row["skill_id"], f"{version} · {message}")
            self.scan(actor)
            return {"skill_id": row["skill_id"], "version": version}

    def tests(self, limit=100):
        with self.connect() as db:
            rows = [dict(r) for r in db.execute("SELECT * FROM tests ORDER BY id DESC LIMIT ?", (int(limit),))]
        for row in rows:
            row["result"] = json.loads(row["result"] or "{}")
        return rows
