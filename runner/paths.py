"""Thư mục của app.

- Chạy từ mã nguồn (CHAY_WINDOWS.cmd): giao diện và dữ liệu nằm cạnh app.py như trước (data/).
- Chạy bản cài đặt (HanaMedia.exe): giao diện nằm trong gói app; dữ liệu nằm ở %LOCALAPPDATA%\\HanaMedia\\data,
  tách khỏi thư mục cài đặt để cài bản mới đè lên không mất tài khoản, hàng đợi và các hồ sơ Chrome đã đăng nhập.
- Biến môi trường HANAMEDIA_DATA chỉ định thư mục dữ liệu khác (ví dụ để bản mã nguồn dùng chung dữ liệu với app).
"""
import os
import shutil
import sys
from pathlib import Path

APP_NAME = "HanaMedia"  # tên thư mục dữ liệu / bản cài: giữ nguyên để máy khách cập nhật không mất dữ liệu
DISPLAY_NAME = "Reelix"  # tên hiển thị của app (cửa sổ, menu, bộ cài)
SOURCE_ROOT = Path(__file__).resolve().parent.parent


def frozen():
    return bool(getattr(sys, "frozen", False))


def resource_root():
    """Thư mục tài nguyên (hanaqt/assets…); trong gói PyInstaller là sys._MEIPASS."""
    if frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return SOURCE_ROOT


import sqlite3
import tempfile


def data_root():
    configured = os.environ.get("HANAMEDIA_DATA")
    if configured:
        return Path(configured).expanduser().resolve()
    if frozen():
        if sys.platform == "darwin":  # macOS: ~/Library/Application Support/HanaMedia/data
            return Path.home() / "Library" / "Application Support" / APP_NAME / "data"
        if sys.platform.startswith("linux"):
            base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
            return Path(base) / APP_NAME / "data"
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / APP_NAME / "data"
    return SOURCE_ROOT / "data"


def old_data_candidates():
    """Nơi thường có dữ liệu của bản chạy bằng mã nguồn (CHAY_WINDOWS.cmd)."""
    candidates = []
    extra = os.environ.get("HANAMEDIA_IMPORT")
    if extra:
        candidates.append(Path(extra).expanduser())
    if sys.platform == "win32":
        for drive in ("D:", "C:", "E:"):
            for folder in ("Huy-Muse-Runner", "hanamedia", "HanaMedia"):
                candidates.append(Path(drive + "\\") / folder / "data")
    home = Path.home()
    for folder in ("Huy-Muse-Runner", "hanamedia", "HanaMedia"):
        for parent in (home, home / "Desktop", home / "Documents", home / "Downloads"):
            candidates.append(parent / folder / "data")
    return candidates


def has_data(folder):
    return (Path(folder) / "studio.sqlite3").is_file()


def _verify_sqlite(db_path):
    conn = sqlite3.connect(f"file:{Path(db_path).resolve()}?mode=ro", uri=True, timeout=5)
    try:
        row = conn.execute("PRAGMA integrity_check").fetchone()
        return bool(row and row[0] == "ok")
    finally:
        conn.close()


def import_old_data(target, candidates=None, lock_factory=None):
    """Lần đầu chạy bản cài đặt: chép toàn bộ dữ liệu cũ (tài khoản, hàng đợi, ảnh, hồ sơ Chrome đã đăng nhập)
    sang thư mục mới. Chỉ chép khi thư mục mới chưa có dữ liệu; không sửa hay xóa dữ liệu cũ.
    Bỏ qua thư mục cũ đang được bộ chạy khác dùng (không chép SQLite đang mở), xác thực integrity trước khi chốt.
    Trả về thư mục đã chép hoặc None."""
    target = Path(target)
    if has_data(target):
        return None
    candidate_list = list(candidates if candidates is not None else old_data_candidates())
    if not any(has_data(c) for c in candidate_list):
        return None
    if lock_factory is None:
        from .instance import InstanceLock as lock_factory
    target.mkdir(parents=True, exist_ok=True)
    target_lock_path = target / "runner.lock"
    had_target_lock = target_lock_path.exists()
    try:
        target_lock = lock_factory(target_lock_path)
    except OSError:
        return None
    try:
        if has_data(target):
            return None
        for source in candidate_list:
            staging = None
            src_lock = None
            try:
                source = Path(source).resolve()
                if source == target.resolve() or not has_data(source):
                    continue
                try:
                    src_lock = lock_factory(source / "runner.lock")
                except OSError:
                    continue  # bản cũ đang chạy: không chép cơ sở dữ liệu đang mở
                try:
                    staging = Path(tempfile.mkdtemp(dir=target.parent, prefix=".import-staging-"))
                    shutil.copytree(
                        source,
                        staging,
                        dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("runner.lock", "Singleton*", "*.tmp", "*.part"),
                    )
                finally:
                    if src_lock is not None:
                        src_lock.close()
                        src_lock = None
                staged_db = staging / "studio.sqlite3"
                if not staged_db.is_file():
                    continue
                consolidated_db = staging / "studio.consolidated.sqlite3"
                src_conn = sqlite3.connect(str(staged_db), timeout=10)
                dst_conn = sqlite3.connect(str(consolidated_db), timeout=10)
                try:
                    src_conn.backup(dst_conn)
                finally:
                    dst_conn.close()
                    src_conn.close()
                if not consolidated_db.is_file() or not _verify_sqlite(consolidated_db):
                    continue
                shutil.copytree(
                    staging,
                    target,
                    dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("studio.sqlite3", "studio.sqlite3-*", "studio.consolidated.sqlite3"),
                )
                os.replace(consolidated_db, target / "studio.sqlite3")
                (target / "imported-from.txt").write_text(str(source), encoding="utf-8")
                return source
            except (OSError, sqlite3.DatabaseError):
                continue
            finally:
                if src_lock is not None:
                    try:
                        src_lock.close()
                    except OSError:
                        pass
                if staging is not None:
                    shutil.rmtree(staging, ignore_errors=True)
    finally:
        try:
            target_lock.close()
        finally:
            if not had_target_lock:
                target_lock_path.unlink(missing_ok=True)
    return None


def load_dotenv(env_file=None) -> Path | None:
    """Nạp biến môi trường từ file .env cạnh mã nguồn / file .exe mà không ghi đè biến đã đặt sẵn."""
    candidates: list[Path] = []
    if env_file is not None:
        candidates.append(Path(env_file).expanduser())
    else:
        root_dir = resource_root()
        if frozen():
            candidates.append(Path(sys.executable).resolve().parent / ".env")
        candidates.append(root_dir / ".env")
        cwd_env = Path.cwd() / ".env"
        if cwd_env not in candidates:
            candidates.append(cwd_env)

    for path in candidates:
        try:
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8-sig")
        except OSError:
            continue
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            if "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            if not key or not key.replace("_", "").isalnum():
                continue
            val = val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            elif " #" in val:
                val = val.split(" #", 1)[0].rstrip()
            os.environ.setdefault(key, val)
        return path
    return None

