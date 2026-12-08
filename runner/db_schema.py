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
