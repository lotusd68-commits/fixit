from __future__ import annotations
import logging
import os
import secrets
import sqlite3
import tempfile
from datetime import datetime
from pathlib import Path
from flask import current_app, g
from werkzeug.security import generate_password_hash

logger = logging.getLogger(__name__)

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    display_name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'technician' CHECK (role IN ('admin', 'technician')),
    is_active INTEGER NOT NULL DEFAULT 1,
    must_change_password INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    last_login_at TEXT
);

CREATE TABLE IF NOT EXISTS assets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    asset_code TEXT NOT NULL UNIQUE COLLATE NOCASE,
    name TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'อื่นๆ',
    brand_model TEXT NOT NULL DEFAULT '',
    serial_number TEXT NOT NULL DEFAULT '',
    department TEXT NOT NULL DEFAULT '',
    location TEXT NOT NULL DEFAULT '',
    purchase_date TEXT NOT NULL DEFAULT '',
    warranty_expiry TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'ใช้งานปกติ',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tickets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_no TEXT NOT NULL UNIQUE,
    requester_name TEXT NOT NULL,
    contact TEXT NOT NULL DEFAULT '',
    department TEXT NOT NULL DEFAULT '',
    device TEXT NOT NULL,
    asset_code TEXT NOT NULL DEFAULT '',
    location TEXT NOT NULL DEFAULT '',
    problem TEXT NOT NULL,
    priority TEXT NOT NULL DEFAULT 'ปกติ',
    status TEXT NOT NULL DEFAULT 'แจ้งซ่อม',
    technician TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    repair_cost REAL NOT NULL DEFAULT 0.0,
    date_reported TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT NOT NULL DEFAULT '',
    synced_to_sheet INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS pm_schedules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    asset_code TEXT NOT NULL DEFAULT '',
    device_name TEXT NOT NULL DEFAULT '',
    technician TEXT NOT NULL DEFAULT '',
    scheduled_date TEXT NOT NULL,
    frequency TEXT NOT NULL DEFAULT 'ครั้งเดียว',
    status TEXT NOT NULL DEFAULT 'ยังไม่ถึงกำหนด' CHECK (status IN ('ยังไม่ถึงกำหนด', 'ตรวจเช็คแล้ว')),
    checklist_note TEXT NOT NULL DEFAULT '',
    completed_at TEXT NOT NULL DEFAULT '',
    cost REAL NOT NULL DEFAULT 0.0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS activity_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    target_type TEXT NOT NULL,
    target_id TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '',
    ip_address TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tickets_status ON tickets(status);
CREATE INDEX IF NOT EXISTS idx_tickets_priority ON tickets(priority);
CREATE INDEX IF NOT EXISTS idx_tickets_asset_code ON tickets(asset_code);
CREATE INDEX IF NOT EXISTS idx_tickets_date_reported ON tickets(date_reported DESC);
CREATE INDEX IF NOT EXISTS idx_tickets_technician ON tickets(technician);
CREATE INDEX IF NOT EXISTS idx_assets_department ON assets(department);
CREATE INDEX IF NOT EXISTS idx_assets_status ON assets(status);
CREATE INDEX IF NOT EXISTS idx_pm_scheduled_date ON pm_schedules(scheduled_date);
CREATE INDEX IF NOT EXISTS idx_pm_asset_code ON pm_schedules(asset_code);
CREATE INDEX IF NOT EXISTS idx_logs_created_at ON activity_logs(created_at DESC);
"""


def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


_verified_writable_dirs: set[str] = set()


def _resolve_writable_db_path(app) -> Path:
    db_path = Path(app.config["DATABASE_PATH"])
    parent_key = str(db_path.parent)
    if parent_key in _verified_writable_dirs:
        return db_path
    try:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=db_path.parent, prefix=".db_probe_", delete=True):
            pass
        _verified_writable_dirs.add(parent_key)
        return db_path
    except OSError:
        fallback = Path(tempfile.gettempdir()) / "it_repair.db"
        app.config["DATABASE_PATH"] = fallback
        logger.warning("Database directory %s is not writable; falling back to %s", db_path.parent, fallback)
        return fallback


def _parse_extra_admins(raw: str) -> list[tuple[str, str, str]]:
    accounts: list[tuple[str, str, str]] = []
    for entry in (raw or "").split(","):
        item = entry.strip()
        if not item or ":" not in item:
            continue
        parts = item.split(":")
        uname = parts[0].strip()
        pw = parts[1].strip() if len(parts) >= 2 else ""
        display = parts[2].strip() if len(parts) >= 3 and parts[2].strip() else uname
        if uname and pw:
            accounts.append((uname, pw, display))
    return accounts


def _ensure_schema_and_seed(conn: sqlite3.Connection, app) -> None:
    has_users = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'users'"
    ).fetchone()
    if not has_users:
        conn.executescript(SCHEMA_SQL)

    row = conn.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()
    if row["cnt"] == 0:
        username = app.config.get("ADMIN_USERNAME", "admin")
        display_name = app.config.get("ADMIN_DISPLAY_NAME", "ผู้ดูแลระบบ")
        raw_password = app.config.get("ADMIN_PASSWORD", "")
        must_change = 0
        if not raw_password:
            raw_password = secrets.token_urlsafe(12)
            must_change = 1
            logger.warning(
                "Bootstrap admin account created. username='%s' temporary_password='%s' "
                "(set ADMIN_PASSWORD in .env or Vercel Environment Variables)",
                username,
                raw_password,
            )
        conn.execute(
            """
            INSERT INTO users (username, display_name, password_hash, role, is_active, must_change_password, created_at)
            VALUES (?, ?, ?, 'admin', 1, ?, ?)
            """,
            (username, display_name, generate_password_hash(raw_password), must_change, now_iso()),
        )
        conn.commit()

    # Seed any additional admins configured via ADMIN_ACCOUNTS env var (without overwriting existing users)
    extra_admins = _parse_extra_admins(app.config.get("ADMIN_ACCOUNTS", ""))
    if extra_admins:
        changed = False
        ts = now_iso()
        for uname, pw, display in extra_admins:
            exists = conn.execute(
                "SELECT 1 FROM users WHERE username = ? COLLATE NOCASE", (uname,)
            ).fetchone()
            if not exists:
                conn.execute(
                    """
                    INSERT INTO users (username, display_name, password_hash, role, is_active, must_change_password, created_at)
                    VALUES (?, ?, ?, 'admin', 1, 0, ?)
                    """,
                    (uname, display, generate_password_hash(pw), ts),
                )
                changed = True
        if changed:
            conn.commit()


def _open_connection(app) -> sqlite3.Connection:
    db_path = _resolve_writable_db_path(app)
    try:
        conn = sqlite3.connect(str(db_path), timeout=15)
    except sqlite3.OperationalError:
        fallback = Path(tempfile.gettempdir()) / "it_repair.db"
        app.config["DATABASE_PATH"] = fallback
        conn = sqlite3.connect(str(fallback), timeout=15)

    conn.row_factory = sqlite3.Row
    if not app.config.get("IS_VERCEL"):
        try:
            conn.execute("PRAGMA journal_mode = WAL;")
        except sqlite3.OperationalError:
            pass
    conn.execute("PRAGMA foreign_keys = ON;")
    _ensure_schema_and_seed(conn, app)
    return conn


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = _open_connection(current_app)
    return g.db


def close_db(_exc=None) -> None:
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db(app) -> None:
    conn = _open_connection(app)
    conn.close()


def log_activity(
    actor: str,
    action: str,
    target_type: str,
    target_id: str = "",
    detail: str = "",
    ip_address: str = "",
    db: sqlite3.Connection | None = None,
) -> None:
    conn = db or get_db()
    conn.execute(
        """
        INSERT INTO activity_logs (actor, action, target_type, target_id, detail, ip_address, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (actor, action, target_type, str(target_id), detail, ip_address, now_iso()),
    )
