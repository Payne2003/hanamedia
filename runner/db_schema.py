"""SQLite schema versioning, migration tracking, and non-destructive integrity checks.

Applies formal version tracking (`schema_versions` table) to HanaMedia SQLite databases
(`studio.sqlite3`, `registry.sqlite3`, `workflow.sqlite3`) without dropping or resetting
existing user tables.
"""
import time


def ensure_version(db, component, target_version, note=""):
    """Create `schema_versions` if absent, verify no incompatible downgrade, and record `target_version`."""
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


def ensure_script_studio_tables(db):
    """Tạo bảng cho AI Script Writing Studio và liên kết scene_id/project_id (idempotent)."""
    db.execute("""
        CREATE TABLE IF NOT EXISTS script_projects (
            project_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            preset_id TEXT NOT NULL DEFAULT 'cinematic_storytelling',
            config_json TEXT NOT NULL DEFAULT '{}',
            context_json TEXT NOT NULL DEFAULT '{}',
            outline_json TEXT NOT NULL DEFAULT '{}',
            chapters_json TEXT NOT NULL DEFAULT '[]',
            characters_json TEXT NOT NULL DEFAULT '[]',
            locations_json TEXT NOT NULL DEFAULT '[]',
            visual_style TEXT NOT NULL DEFAULT '',
            references_json TEXT NOT NULL DEFAULT '[]',
            quality_json TEXT NOT NULL DEFAULT '{}',
            status TEXT NOT NULL DEFAULT 'draft',
            created REAL NOT NULL,
            updated REAL NOT NULL
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS script_versions (
            version_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL REFERENCES script_projects(project_id) ON DELETE CASCADE,
            version_number INTEGER NOT NULL,
            label TEXT NOT NULL DEFAULT '',
            snapshot_json TEXT NOT NULL,
            created REAL NOT NULL
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS script_messages (
            message_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL REFERENCES script_projects(project_id) ON DELETE CASCADE,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            model TEXT NOT NULL DEFAULT '',
            skills_json TEXT NOT NULL DEFAULT '[]',
            attachments_json TEXT NOT NULL DEFAULT '[]',
            created REAL NOT NULL
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS script_scenes (
            scene_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL REFERENCES script_projects(project_id) ON DELETE CASCADE,
            chapter_index INTEGER NOT NULL DEFAULT 1,
            scene_index INTEGER NOT NULL DEFAULT 1,
            title TEXT NOT NULL DEFAULT '',
            narration TEXT NOT NULL DEFAULT '',
            visual_action TEXT NOT NULL DEFAULT '',
            camera_direction TEXT NOT NULL DEFAULT '',
            duration_seconds REAL NOT NULL DEFAULT 6.0,
            image_prompt TEXT NOT NULL DEFAULT '',
            video_prompt TEXT NOT NULL DEFAULT '',
            reference_token TEXT NOT NULL DEFAULT '',
            reference_image_path TEXT NOT NULL DEFAULT '',
            image_job_id TEXT NOT NULL DEFAULT '',
            video_job_id TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'draft',
            updated REAL NOT NULL
        )
    """)
    db.execute("CREATE INDEX IF NOT EXISTS idx_script_versions_proj ON script_versions(project_id, version_number DESC)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_script_messages_proj ON script_messages(project_id, created ASC)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_script_scenes_proj ON script_scenes(project_id, chapter_index ASC, scene_index ASC)")


def migrate_remove_legacy_features(data_dir, store, key_vault=None):
    """Sao lưu dữ liệu AI Video Editor & Proxy Store cũ rồi dọn cấu hình runtime (idempotent, không ảnh hưởng dữ liệu chính)."""
    import json
    import shutil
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
        if not dest.exists():
            shutil.copytree(legacy_editor_dir, dest)
        manifest["backed_up"].append({"type": "directory", "source": str(legacy_editor_dir), "backup": str(dest)})
        shutil.rmtree(legacy_editor_dir, ignore_errors=True)

    deprecated_settings = {}
    for key in ("proxy_store_url", "editor_workspace_preset", "editor_last_project"):
        val = store.setting(key)
        if val is not None:
            deprecated_settings[key] = val
            with store.connect() as db:
                db.execute("DELETE FROM settings WHERE key=?", (key,))

    if deprecated_settings:
        backup_dir.mkdir(parents=True, exist_ok=True)
        (backup_dir / "deprecated_settings.json").write_text(
            json.dumps(deprecated_settings, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        manifest["backed_up"].append({"type": "settings", "keys": list(deprecated_settings.keys())})

    if key_vault is not None:
        try:
            legacy_ps = key_vault.get("_proxy_store") if hasattr(key_vault, "get") else None
            if legacy_ps is not None:
                backup_dir.mkdir(parents=True, exist_ok=True)
                # Chỉ ghi metadata không chứa secret raw khi sao lưu
                (backup_dir / "proxy_store_vault_keys.json").write_text(
                    json.dumps({"removed_key": "_proxy_store", "timestamp": time.time()}, indent=2), encoding="utf-8"
                )
                if hasattr(key_vault, "delete"):
                    key_vault.delete("_proxy_store")
                manifest["backed_up"].append({"type": "key_vault", "key": "_proxy_store"})
        except Exception:  # noqa: BLE001 — không cản khởi động nếu vault chưa khởi tạo
            pass

    if manifest["backed_up"]:
        backup_dir.mkdir(parents=True, exist_ok=True)
        (backup_dir / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    store.save_setting("content_studio_v5_migrated", True)
    return {"migrated": True, "backup_dir": str(backup_dir) if manifest["backed_up"] else "", "items": manifest["backed_up"]}

