"""Skill Installer: kiểm tra môi trường, nhập kỹ năng an toàn, đồng bộ có bảo vệ, xác minh.

Đồng bộ có bảo vệ:
  Mỗi bản sao tool chép ra (<HanaMedia>/.claude/skills/<tên>, <HanaMedia>/.agents/skills/<tên>, ~/.codex/skills/<tên>) được
  ghi lại sha256 trong skillcenter/sync.json. Lần sau, nếu bản sao khác sha đã ghi (người dùng / engine đã sửa tay) thì
  KHÔNG ghi đè: đánh dấu "xung đột", chờ Super Admin chọn: dùng bản nguồn (sao lưu bản sửa tay trước), giữ bản sửa tay
  (ngừng đồng bộ kỹ năng đó vào chỗ đó), hoặc đưa bản sửa tay thành bản ứng viên để kiểm thử + phát hành.
  Bản sao có sẵn từ trước khi có sync.json mà khác bản nguồn cũng được coi là xung đột (không đoán được ai sửa).
"""
import json
import os
import shutil
import stat
import subprocess
import tempfile
import threading
import time
import uuid
import zipfile
from pathlib import Path, PurePosixPath

from . import manifest as mf
from .registry import IGNORE, TEXT_TYPES, tree_hash

MAX_FILES = 300
MAX_TOTAL = 25_000_000
MAX_FILE = 8_000_000
MAX_RATIO = 100
MAX_SKILLS = 20
ALLOWED = TEXT_TYPES | {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".pdf"}


class InstallError(ValueError):
    pass


# ---- môi trường ----
def _version(args, run=subprocess.run):
    try:
        result = run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
                     stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    text = (result.stdout or result.stderr or "").strip().splitlines()
    return text[0][:80] if text else "?"


def environment(which=shutil.which, run=subprocess.run, check_login=True):
    """Kiểm tra Python, Node, Git, FFmpeg, Claude Code, Codex (+ đăng nhập). Không cài gì."""
    from .. import agent_cli
    checks = []

    def add(key, name, found, version="", required=True, fix="", note=""):
        checks.append({"key": key, "name": name, "ok": bool(found), "version": version or "", "required": required,
                       "install": fix, "note": note})

    python = agent_cli.find_python(which)
    add("python", "Python", python, _version([python, "--version"], run) if python else "", True, "python",
        "Agent chạy script phân tích bằng Python.")
    node = which("node")
    add("node", "Node.js", node, _version([node, "--version"], run) if node else "", False, "node",
        "Cần để cài Codex và Gemini CLI bằng npm.")
    git = which("git")
    add("git", "Git", git, _version([git, "--version"], run) if git else "", False, "git", "Codex dùng git để theo dõi thay đổi.")
    try:
        from .. import video_tools
        ffmpeg = video_tools.ffmpeg()
    except Exception:
        ffmpeg = which("ffmpeg")
    add("ffmpeg", "FFmpeg", ffmpeg, _version([ffmpeg, "-version"], run) if ffmpeg else "", True, "",
        "Đi kèm app (imageio-ffmpeg); thiếu thì cài lại requirements.")
    engines = agent_cli.status(which, run, check_login)["engines"]
    for key, name in (("claude", "Claude Code"), ("codex", "Codex"), ("gemini", "Gemini CLI")):
        info = engines[key]
        login = info["login"]
        add(key, name, info["found"], _version([info["path"], "--version"], run) if info["found"] else "", False, key,
            "Chưa đăng nhập: bấm Đăng nhập." if login is False else "Đã đăng nhập." if login else
            "Bấm Đăng nhập hoặc dùng GEMINI_API_KEY." if (key == "gemini" and info["found"]) else
            "Không kiểm tra được đăng nhập." if info["found"] else "Chưa cài.")
        checks[-1]["login"] = login
    return {"checks": checks, "ready": all(c["ok"] for c in checks if c["required"])
            and any(c["ok"] for c in checks if c["key"] in ("claude", "codex", "gemini"))}


# ---- nhập an toàn ----
def _check_member(info):
    raw = str(info.filename or "")
    if "\x00" in raw:
        raise InstallError(f"Đường dẫn không an toàn trong zip: {raw!r}")
    name = raw.replace("\\", "/")
    path = PurePosixPath(name)
    if not name or name.startswith("/") or (len(name) > 1 and name[1] == ":") or ".." in path.parts:
        raise InstallError(f"Đường dẫn không an toàn trong zip: {name}")
    mode = info.external_attr >> 16
    if stat.S_ISLNK(mode):
        raise InstallError(f"Zip chứa liên kết (symlink): {name}")
    if info.is_dir():
        return None
    if info.file_size > MAX_FILE:
        raise InstallError(f"File quá lớn trong zip: {name}")
    if info.compress_size and info.file_size / max(info.compress_size, 1) > MAX_RATIO:
        raise InstallError(f"Tỉ lệ nén bất thường (nghi zip bomb): {name}")
    return name


def safe_extract(zip_path, dest):
    """Giải nén có kiểm tra: không thoát thư mục đích, không symlink, giới hạn số file / dung lượng thực / tỉ lệ nén."""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    root = dest.resolve()
    try:
        archive = zipfile.ZipFile(zip_path)
    except (zipfile.BadZipFile, OSError) as error:
        raise InstallError(f"Không mở được file zip: {error}") from None
    total_written = 0
    with archive:
        members = archive.infolist()
        if len(members) > MAX_FILES:
            raise InstallError(f"Zip có quá nhiều file ({len(members)} > {MAX_FILES}).")
        if sum(m.file_size for m in members) > MAX_TOTAL:
            raise InstallError("Zip giải nén ra quá lớn.")
        for info in members:
            name = _check_member(info)
            if name is None:
                continue
            target = (dest / name).resolve()
            if not target.is_relative_to(root):
                raise InstallError(f"Đường dẫn không an toàn trong zip: {name}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as src, open(target, "wb") as out:
                written = 0
                while True:
                    chunk = src.read(65536)
                    if not chunk:
                        break
                    written += len(chunk)
                    total_written += len(chunk)
                    if written > MAX_FILE:
                        raise InstallError(f"File quá lớn trong zip: {name}")
                    if total_written > MAX_TOTAL:
                        raise InstallError("Zip giải nén ra quá lớn.")
                    if info.compress_size > 0 and written > 65536 and written / info.compress_size > MAX_RATIO:
                        raise InstallError(f"Tỉ lệ nén bất thường (nghi zip bomb): {name}")
                    out.write(chunk)
    return dest


def check_folder(folder):
    """Kiểm tra một thư mục kỹ năng trước khi nhận: không symlink, đúng loại file, không quá lớn. Trả về danh sách lỗi."""
    folder = Path(folder)
    errors, total, count = [], 0, 0
    for path in folder.rglob("*"):
        rel = path.relative_to(folder).as_posix()
        if any(part in (".git", "__pycache__", "node_modules") for part in path.relative_to(folder).parts):
            continue
        if path.is_symlink():
            errors.append(f"Có liên kết (symlink): {rel}")
            continue
        if path.is_dir():
            continue
        count += 1
        size = path.stat().st_size
        total += size
        if path.suffix.lower() not in ALLOWED and path.name != mf.MANIFEST:
            errors.append(f"Loại file không được nhận: {rel}")
        if size > MAX_FILE:
            errors.append(f"File quá lớn: {rel}")
    if count > MAX_FILES or total > MAX_TOTAL:
        errors.append("Thư mục kỹ năng quá lớn.")
    return errors + mf.validate_skill(folder)


def collect(source):
    """Đường dẫn → (thư mục tạm cần xóa | None, danh sách thư mục kỹ năng). Hỗ trợ thư mục có SKILL.md, thư mục chứa nhiều
    kỹ năng con, hoặc file .zip."""
    source = Path(str(source or "").strip().strip('"')).expanduser()
    if not source.exists():
        raise InstallError("Không thấy thư mục / file kỹ năng.")
    temp = None
    if source.is_file():
        if source.suffix.lower() != ".zip":
            raise InstallError("Chỉ nhận thư mục hoặc file .zip.")
        temp = Path(tempfile.mkdtemp(prefix="hana-skill-"))
        try:
            safe_extract(source, temp / "x")
        except Exception:
            shutil.rmtree(temp, ignore_errors=True)
            raise
        source = temp / "x"
    if source.is_symlink():
        raise InstallError("Không nhận liên kết (symlink).")
    found = [source] if (source / "SKILL.md").is_file() else sorted(p.parent for p in source.rglob("SKILL.md"))
    found = [p for p in found if ".git" not in p.parts and not p.is_symlink()]
    if not found:
        if temp:
            shutil.rmtree(temp, ignore_errors=True)
        raise InstallError("Không có SKILL.md nào trong thư mục này.")
    if len(found) > MAX_SKILLS:
        if temp:
            shutil.rmtree(temp, ignore_errors=True)
        raise InstallError(f"Quá nhiều kỹ năng trong một lần nhập (tối đa {MAX_SKILLS}).")
    return temp, found


def skill_name(folder, source_name=""):
    from ..workflows import slugify
    name = folder.name if folder.name != "x" else source_name
    return slugify(name)


def import_to_staging(registry, workflow, source, actor):
    """Nhập kỹ năng vào khu chờ của Skill Center (Draft). Không đụng bản đang dùng. Trả về {imported, errors}."""
    temp, found = collect(source)
    imported, errors = [], []
    try:
        for folder in found:
            name = skill_name(folder, Path(str(source)).stem)
            problems = check_folder(folder)
            from .security import find_secrets
            from .registry import text_files
            secrets = [s for text in text_files(folder).values() for s in find_secrets(text)]
            if secrets:
                problems.append("Có chuỗi giống thông tin xác thực (API key / mật khẩu): " + ", ".join(secrets))
            problems = [p for p in problems if not p.startswith("Tên thư mục kỹ năng")]
            if problems:
                errors.append({"name": name, "errors": problems})
                continue
            candidate = registry.create_candidate(f"{workflow}/{name}", folder, "import", f"Nhập từ {Path(str(source)).name}", actor)
            imported.append({"name": name, "candidate": candidate["id"]})
    finally:
        if temp:
            shutil.rmtree(temp, ignore_errors=True)
    return {"imported": imported, "errors": errors}


# ---- đồng bộ có bảo vệ ----
_SYNC_LOCKS_GUARD = threading.Lock()
_SYNC_LOCKS: dict[str, threading.RLock] = {}


def _sync_lock(state_path) -> threading.RLock:
    key = str(Path(state_path).expanduser().resolve())
    with _SYNC_LOCKS_GUARD:
        lock = _SYNC_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _SYNC_LOCKS[key] = lock
        return lock


def _is_managed_target(dst: Path, base: Path) -> bool:
    try:
        resolved_base = Path(base).expanduser().resolve()
        resolved_dst = Path(dst).expanduser().resolve()
        return resolved_dst != resolved_base and resolved_dst.is_relative_to(resolved_base)
    except OSError:
        return False


class SyncState:
    def __init__(self, path):
        self.path = Path(path)
        try:
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.data = {}
        self.data.setdefault("records", {})
        self.data.setdefault("conflicts", {})

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=self.path.parent, prefix=f".{self.path.name}.", suffix=".tmp")
        temp = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(self.data, ensure_ascii=False, indent=1))
            os.replace(temp, self.path)
        except Exception:
            temp.unlink(missing_ok=True)
            raise

    @property
    def records(self):
        return self.data["records"]

    @property
    def conflicts(self):
        return self.data["conflicts"]


def _copy(src, dst, allowed_base=None):
    dst = Path(dst)
    if allowed_base is not None and not _is_managed_target(dst, Path(allowed_base)):
        raise InstallError(f"Đường dẫn đích nằm ngoài vùng quản lý: {dst}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    stage_dir = Path(tempfile.mkdtemp(dir=dst.parent, prefix=f".{dst.name}.sync."))
    staged = stage_dir / "pkg"
    old_copy = None
    try:
        shutil.copytree(src, staged, ignore=IGNORE)
        if dst.exists() or dst.is_symlink():
            old_copy = dst.with_name(f".{dst.name}.old.{uuid.uuid4().hex[:8]}")
            shutil.move(str(dst), str(old_copy))
        try:
            shutil.move(str(staged), str(dst))
        except Exception:
            if old_copy is not None and old_copy.exists() and not dst.exists():
                shutil.move(str(old_copy), str(dst))
            raise
    finally:
        if old_copy is not None and old_copy.exists():
            shutil.rmtree(old_copy, ignore_errors=True)
        shutil.rmtree(stage_dir, ignore_errors=True)


def backup(dst, backups_root):
    target = (
        Path(backups_root)
        / f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
        / dst.parent.parent.name
        / dst.parent.name
        / dst.name
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(dst, target, ignore=IGNORE)
    return target


def sync_skills(skills, targets, state_path, backups_root, workflow=""):
    """skills: thư mục kỹ năng nguồn; targets: [(khóa, thư mục gốc)]. Trả về báo cáo từng kỹ năng / chỗ đích."""
    with _sync_lock(state_path):
        state = SyncState(state_path)
        report = []
        for src in skills:
            data, _ = mf.read(src, workflow)
            disabled = data.get("state") == "Disabled"
            src_sha = tree_hash(src)
            for key, base in targets:
                base_path = Path(base)
                dst = base_path / src.name
                record_key = str(dst)
                record = state.records.get(record_key) or {}
                item = {"skill": src.name, "workflow": workflow, "target": key, "path": record_key, "status": ""}
                try:
                    if not _is_managed_target(dst, base_path):
                        raise InstallError(f"Đường dẫn kỹ năng không hợp lệ: {dst}")
                    dst_sha = tree_hash(dst) if dst.is_dir() else ""
                    user_changed = bool(dst_sha) and dst_sha != record.get("sha") and dst_sha != src_sha
                    # Kiểm tra ghim (keep_mine) TRƯỚC khi kiểm tra disabled để không bao giờ xóa bản sửa tay đã ghim!
                    if record.get("pinned"):
                        item["status"] = "pinned"
                    elif disabled:
                        if dst_sha and not user_changed:
                            saved = backup(dst, backups_root)
                            shutil.rmtree(dst)
                            state.records.pop(record_key, None)
                            state.conflicts.pop(record_key, None)
                            item["status"] = "removed"
                            item["backup"] = str(saved)
                        else:
                            item["status"] = "disabled"
                    elif user_changed:
                        state.conflicts[record_key] = {"skill": src.name, "workflow": workflow, "target": key,
                                                       "source": str(src), "dest_sha": dst_sha, "source_sha": src_sha,
                                                       "known_sha": record.get("sha", ""), "at": time.time()}
                        item["status"] = "conflict"
                    else:
                        if dst_sha != src_sha:
                            if dst.is_dir() and backups_root:
                                item["backup"] = str(backup(dst, backups_root))
                            base_path.mkdir(parents=True, exist_ok=True)
                            _copy(src, dst, allowed_base=base_path)
                            item["status"] = "copied"
                        else:
                            item["status"] = "unchanged"
                        state.records[record_key] = {"sha": src_sha, "at": time.time(), "workflow": workflow}
                        state.conflicts.pop(record_key, None)
                except (OSError, InstallError) as error:
                    item["status"] = "error"
                    item["error"] = str(error)[:300]
                report.append(item)
        state.save()
        return report


def resolve(state_path, backups_root, path, action):
    """Xử lý một xung đột: use_source (sao lưu bản sửa tay rồi ghi bản nguồn) | keep_mine (giữ bản sửa tay, ngừng đồng
    bộ kỹ năng đó vào chỗ đó) | unpin (đồng bộ lại bình thường từ lần sau). Trả về thông tin xung đột đã xử lý."""
    with _sync_lock(state_path):
        state = SyncState(state_path)
        dst = Path(path)
        conflict = state.conflicts.get(str(dst))
        record = state.records.get(str(dst)) or {}
        if action == "unpin":
            if not record.get("pinned"):
                raise InstallError("Mục này không bị ghim.")
            record.pop("pinned", None)
            record["sha"] = tree_hash(dst) if dst.is_dir() else ""
            state.records[str(dst)] = record
            state.save()
            return {"path": str(dst), "action": action}
        if not conflict:
            raise InstallError("Không có xung đột ở chỗ này.")
        src = Path(conflict["source"])
        if action == "use_source":
            saved = backup(dst, backups_root) if dst.is_dir() else None
            _copy(src, dst)
            state.records[str(dst)] = {"sha": tree_hash(src), "at": time.time(), "workflow": conflict.get("workflow", "")}
            conflict["backup"] = str(saved) if saved else ""
        elif action == "keep_mine":
            state.records[str(dst)] = {"sha": tree_hash(dst), "at": time.time(), "pinned": True,
                                       "workflow": conflict.get("workflow", "")}
        else:
            raise InstallError("Thao tác không hợp lệ.")
        state.conflicts.pop(str(dst), None)
        state.save()
        return dict(conflict, action=action)


def verify(state_path, skills, targets):
    """Xác minh sau đồng bộ: bản sao có mặt, frontmatter hợp lệ, sha khớp bản nguồn. ĐÂY LÀ KIỂM TRA FILE, không chứng
    minh engine đã nạp kỹ năng (muốn chắc phải chạy thử bằng engine thật)."""
    state = SyncState(state_path)
    out = []
    for src in skills:
        for key, base in targets:
            dst = Path(base) / src.name
            record = state.records.get(str(dst)) or {}
            problems = []
            if not (dst / "SKILL.md").is_file():
                problems.append("chưa có bản sao")
            else:
                problems += mf.validate_skill(dst)
                if tree_hash(dst) != tree_hash(src) and not record.get("pinned"):
                    problems.append("khác bản nguồn")
            out.append({"skill": src.name, "target": key, "path": str(dst), "ok": not problems, "pinned": bool(record.get("pinned")),
                        "conflict": str(dst) in state.conflicts, "problems": problems})
    return out
