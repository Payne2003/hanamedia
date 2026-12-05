"""CSDL của máy chủ bán proxy (SQLite, WAL). Tiền là số nguyên VND. Có schema_version; nâng cấp trong một transaction."""
import sqlite3
import threading
from pathlib import Path

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS products (
    sku TEXT PRIMARY KEY, name TEXT NOT NULL, country TEXT NOT NULL, country_name TEXT NOT NULL, protocol TEXT NOT NULL,
    kind TEXT NOT NULL, duration_days INTEGER NOT NULL, price_vnd INTEGER NOT NULL CHECK (price_vnd >= 0),
    description TEXT NOT NULL DEFAULT '', renew_policy TEXT NOT NULL DEFAULT '', visible INTEGER NOT NULL DEFAULT 1,
    featured INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS stock_items (
    id TEXT PRIMARY KEY, sku TEXT NOT NULL REFERENCES products(sku), endpoint TEXT NOT NULL, secret_enc TEXT NOT NULL DEFAULT '',
    fingerprint TEXT NOT NULL UNIQUE, status TEXT NOT NULL CHECK (status IN ('available','reserved','allocated','disabled','expired')),
    reserved_order TEXT, created REAL NOT NULL, updated REAL NOT NULL);
CREATE INDEX IF NOT EXISTS stock_sku_status ON stock_items(sku, status);
CREATE TABLE IF NOT EXISTS customers (id TEXT PRIMARY KEY, name TEXT NOT NULL DEFAULT '', created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS orders (
    id TEXT PRIMARY KEY, customer_id TEXT NOT NULL, idem_key TEXT NOT NULL, status TEXT NOT NULL, total_vnd INTEGER NOT NULL,
    currency TEXT NOT NULL DEFAULT 'VND', reserve_until REAL NOT NULL, renew_of TEXT, note TEXT NOT NULL DEFAULT '',
    created REAL NOT NULL, updated REAL NOT NULL, UNIQUE (customer_id, idem_key));
CREATE TABLE IF NOT EXISTS order_items (
    order_id TEXT NOT NULL REFERENCES orders(id), sku TEXT NOT NULL, name TEXT NOT NULL, quantity INTEGER NOT NULL,
    unit_price_vnd INTEGER NOT NULL, duration_days INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS order_events (order_id TEXT NOT NULL, at REAL NOT NULL, status TEXT NOT NULL, note TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS payments (
    id TEXT PRIMARY KEY, order_id TEXT NOT NULL, provider TEXT NOT NULL, reference TEXT NOT NULL UNIQUE,
    amount_vnd INTEGER NOT NULL, currency TEXT NOT NULL, status TEXT NOT NULL, checkout_url TEXT NOT NULL DEFAULT '',
    expires REAL NOT NULL, created REAL NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS payment_events (event_id TEXT PRIMARY KEY, provider TEXT NOT NULL, reference TEXT NOT NULL,
    kind TEXT NOT NULL, outcome TEXT NOT NULL, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS entitlements (
    id TEXT PRIMARY KEY, order_id TEXT NOT NULL, customer_id TEXT NOT NULL, stock_item_id TEXT NOT NULL UNIQUE,
    sku TEXT NOT NULL, starts REAL NOT NULL, expires REAL NOT NULL, status TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS audit_events (id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, actor TEXT NOT NULL,
    action TEXT NOT NULL, target TEXT NOT NULL DEFAULT '', detail TEXT NOT NULL DEFAULT '');
"""


class Database:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.write_lock = threading.RLock()  # một luồng ghi tại một thời điểm (cùng BEGIN IMMEDIATE chống bán trùng)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            version = 0
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'").fetchone():
                row = db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
                version = int(row[0]) if row else 0
            if version > SCHEMA_VERSION:
                raise RuntimeError("CSDL do bản máy chủ mới hơn tạo; không ghi đè.")
            if version < SCHEMA_VERSION:
                db.execute("BEGIN IMMEDIATE")
                for statement in [s for s in SCHEMA.split(";") if s.strip()]:
                    db.execute(statement)
                db.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('schema_version',?)", (str(SCHEMA_VERSION),))
                db.execute("COMMIT")

    def connect(self):
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None, check_same_thread=False)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=30000")
        return _Closing(db)


class _Closing:
    """with db.connect() as db: … — đóng kết nối khi xong (sqlite3 tự nó chỉ commit, không đóng)."""
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        return self.db

    def __exit__(self, kind, value, tb):
        if self.db.in_transaction:
            self.db.execute("ROLLBACK" if kind else "COMMIT")
        self.db.close()
