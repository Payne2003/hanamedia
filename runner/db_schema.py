"""SQLite schema versioning, migration tracking, and non-destructive integrity checks.

Applies formal version tracking (`schema_versions` table) to HanaMedia SQLite databases
(`studio.sqlite3`, `registry.sqlite3`, `workflow.sqlite3`) without dropping or resetting
existing user tables.
"""
from contextlib import contextmanager
import time


@contextmanager
def sqlite_transaction(opener):
    """Mở kết nối SQLite qua opener(), bọc trong transaction và luôn đóng ở finally."""
    db = opener()
    try:
        with db:
            yield db
    finally:
        db.close()


def check_not_newer(db, component, target_version):
    """Kiểm tra phiên bản schema ở chế độ chỉ đọc trước khi chạy bất kỳ DDL nào."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_versions'").fetchone():
        return 0
    row = db.execute("SELECT version FROM schema_versions WHERE component=?", (component,)).fetchone()
    current = int(row[0]) if row else 0
    if current > int(target_version):
        raise RuntimeError(
            f"CSDL '{component}' có phiên bản {current} mới hơn bản ứng dụng hỗ trợ ({target_version}). "
            "Không mở để tránh hỏng dữ liệu; hãy cập nhật ứng dụng."
        )
    return current


def ensure_version(db, component, target_version, note=""):
    """Create `schema_versions` if absent, verify no incompatible downgrade, and record `target_version`."""
    check_not_newer(db, component, target_version)
    db.execute("""
        CREATE TABLE IF NOT EXISTS schema_versions (
            component TEXT PRIMARY KEY,
            version INTEGER NOT NULL,
            updated REAL NOT NULL,
            note TEXT NOT NULL DEFAULT ''
        )
    """)
    row = db.execute("SELECT version FROM schema_versions WHERE component=?", (component,)).fetchone()
    current = int(row[0]) if row else 0
    if current > int(target_version):
        raise RuntimeError(
            f"CSDL '{component}' có phiên bản {current} mới hơn bản ứng dụng hỗ trợ ({target_version}). "
            "Không mở để tránh hỏng dữ liệu; hãy cập nhật ứng dụng."
        )
    if current < int(target_version):
        db.execute(
            "INSERT OR REPLACE INTO schema_versions(component, version, updated, note) VALUES(?, ?, ?, ?)",
            (component, int(target_version), time.time(), str(note or "")[:300]),
        )
    return int(target_version)


def schema_versions(db):
    """Return {component: version} for all tracked components in `db`."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_versions'").fetchone():
        return {}
    return {r[0]: int(r[1]) for r in db.execute("SELECT component, version FROM schema_versions")}


def integrity_check(db, full=False):
    """Run SQLite quick_check (or integrity_check) and foreign_key_check safely without mutating data."""
    pragma = "PRAGMA integrity_check" if full else "PRAGMA quick_check"
    checks = [r[0] for r in db.execute(pragma).fetchall()]
    fk_errors = [tuple(r) for r in db.execute("PRAGMA foreign_key_check").fetchall()]
    return {
        "ok": checks == ["ok"] and not fk_errors,
        "checks": checks,
        "foreign_key_errors": fk_errors,
        "schema_versions": schema_versions(db),
    }


def _verify_dir_copied(src, dst):
    """Đảm bảo mọi tệp trong `src` đã có đầy đủ kích thước khớp tại `dst` trước khi xóa `src`."""
    for item in src.rglob("*"):
        if item.is_symlink() or item.is_dir():
            continue
        rel = item.relative_to(src)
        copied = dst / rel
        if not copied.is_file() or copied.stat().st_size != item.stat().st_size:
            return False
    return True


def _write_json_atomic(path, payload):
    import json
    import os
    import tempfile

    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    tmp = path.parent / tmp_name if not os.path.isabs(tmp_name) else type(path)(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(payload, ensure_ascii=False, indent=2))
            fh.flush()
        os.replace(tmp, path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def migrate_remove_legacy_features(data_dir, store, key_vault=None):
    """Sao lưu dữ liệu AI Video Editor & Proxy Store cũ rồi dọn cấu hình runtime (idempotent, không ảnh hưởng dữ liệu chính)."""
    import shutil
    import uuid
    from pathlib import Path

    if store.setting("content_studio_v5_migrated"):
        return {"migrated": False, "already_done": True}

    root = Path(data_dir)
    backup_dir = root / "backups" / "pre_content_studio_v5"
    manifest = {"timestamp": time.time(), "backed_up": []}

    legacy_editor_dir = root / "editor"
    if legacy_editor_dir.exists() and legacy_editor_dir.is_dir():
        backup_dir.mkdir(parents=True, exist_ok=True)
        dest = backup_dir / "editor"
        if dest.exists() and not _verify_dir_copied(legacy_editor_dir, dest):
            dest = backup_dir / f"editor_{int(time.time())}_{uuid.uuid4().hex[:6]}"
        if not dest.exists():
            shutil.copytree(legacy_editor_dir, dest)
        if not _verify_dir_copied(legacy_editor_dir, dest):
            raise OSError(f"Không xác minh được bản sao lưu dữ liệu Editor tại {dest}; giữ nguyên dữ liệu gốc.")
        manifest["backed_up"].append({"type": "directory", "source": str(legacy_editor_dir), "backup": str(dest)})
        shutil.rmtree(legacy_editor_dir)

    deprecated_settings = {}
    for key in ("proxy_store_url", "editor_workspace_preset", "editor_last_project"):
        val = store.setting(key)
        if val is not None:
            deprecated_settings[key] = val

    if deprecated_settings:
        settings_backup = backup_dir / "deprecated_settings.json"
        if settings_backup.is_file():
            settings_backup = backup_dir / f"deprecated_settings_{int(time.time())}_{uuid.uuid4().hex[:6]}.json"
        _write_json_atomic(settings_backup, deprecated_settings)
        with store.connect() as db:
            for key in deprecated_settings:
                db.execute("DELETE FROM settings WHERE key=?", (key,))
        manifest["backed_up"].append({"type": "settings", "keys": list(deprecated_settings.keys()), "backup": str(settings_backup)})

    if key_vault is not None:
        try:
            legacy_ps = key_vault.get("_proxy_store") if hasattr(key_vault, "get") else None
            if legacy_ps is not None:
                # Chỉ ghi metadata không chứa secret raw khi sao lưu
                _write_json_atomic(
                    backup_dir / "proxy_store_vault_keys.json",
                    {"removed_key": "_proxy_store", "timestamp": time.time()},
                )
                if hasattr(key_vault, "delete"):
                    key_vault.delete("_proxy_store")
                manifest["backed_up"].append({"type": "key_vault", "key": "_proxy_store"})
        except Exception:  # noqa: BLE001 — không cản khởi động nếu vault chưa khởi tạo
            pass

    if manifest["backed_up"]:
        _write_json_atomic(backup_dir / "manifest.json", manifest)

    store.save_setting("content_studio_v5_migrated", True)
    return {"migrated": True, "backup_dir": str(backup_dir) if manifest["backed_up"] else "", "items": manifest["backed_up"]}

