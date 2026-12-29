from __future__ import annotations
import hashlib
import os
import secrets
from datetime import timedelta
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

STATUSES = [
    "แจ้งซ่อม",
    "รอตรวจสอบ",
    "ดำเนินการ",
    "ส่งซ่อม / เคลม",
    "รอผู้แจ้งดำเนินการ",
    "รอส่งมอบ",
    "สำเร็จ",
    "ยกเลิก",
]

OPEN_STATUSES = [
    "แจ้งซ่อม",
    "รอตรวจสอบ",
    "ดำเนินการ",
    "ส่งซ่อม / เคลม",
    "รอผู้แจ้งดำเนินการ",
    "รอส่งมอบ",
]

PRIORITIES = ["ปกติ", "เร่งด่วน", "เร่งด่วนมาก"]

ASSET_STATUSES = ["ใช้งานปกติ", "กำลังส่งซ่อม", "ปลดระวาง"]

ASSET_CATEGORIES = [
    "คอมพิวเตอร์ตั้งโต๊ะ",
    "โน้ตบุ๊ก",
    "เครื่องพิมพ์ / สแกนเนอร์",
    "อุปกรณ์เครือข่าย",
    "เซิร์ฟเวอร์ / UPS",
    "จอภาพ / โปรเจกเตอร์",
    "อื่นๆ",
]

PM_FREQUENCIES = [
    "ครั้งเดียว",
    "รายเดือน",
    "รายไตรมาส",
    "ทุก 6 เดือน",
    "รายปี",
]

USER_ROLES = ["admin", "technician"]


def _as_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _resolve_secret_key() -> str:
    env_key = os.getenv("FLASK_SECRET_KEY", "").strip()
    if len(env_key) >= 32:
        return env_key
    if env_key:
        # Deterministically stretch short env keys so serverless instances share the same signing key
        return hashlib.sha256(f"it-repair-v2:{env_key}".encode("utf-8")).hexdigest()
    # Fallback to an ephemeral strong key rather than a hardcoded weak string
    return secrets.token_hex(32)


IS_VERCEL = bool(
    os.getenv("VERCEL")
    or os.getenv("VERCEL_ENV")
    or os.getenv("VERCEL_REGION")
    or os.getenv("AWS_LAMBDA_FUNCTION_NAME")
)


def _default_data_dir() -> Path:
    if IS_VERCEL:
        return Path("/tmp")
    candidate = BASE_DIR / "data"
    try:
        candidate.mkdir(parents=True, exist_ok=True)
        if os.access(candidate, os.W_OK):
            return candidate
    except OSError:
        pass
    return Path("/tmp")


class Config:
    IS_VERCEL = IS_VERCEL
    SECRET_KEY = _resolve_secret_key()
    DEBUG = _as_bool(os.getenv("FLASK_DEBUG"), default=False)
    TESTING = False

    # Database (use writable /tmp on Vercel read-only serverless filesystem)
    DATA_DIR = _default_data_dir()
    DATABASE_PATH = Path(os.getenv("DATABASE_PATH") or str(DATA_DIR / "it_repair.db"))

    # Session hardening
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _as_bool(os.getenv("SESSION_COOKIE_SECURE"), default=IS_VERCEL)
    PERMANENT_SESSION_LIFETIME = timedelta(hours=int(os.getenv("SESSION_HOURS") or "8"))
    MAX_CONTENT_LENGTH = 2 * 1024 * 1024  # 2 MB max request body

    # Initial bootstrap admin(s) (used when seeding SQLite / Vercel cold start)
    ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin").strip() or "admin"
    ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "").strip()
    ADMIN_DISPLAY_NAME = os.getenv("ADMIN_DISPLAY_NAME", "ผู้ดูแลระบบ").strip() or "ผู้ดูแลระบบ"
    # Optional extra admins: "admin2:Pass1234!:แอดมิน 2,admin3:Pass5678!:แอดมิน 3"
    ADMIN_ACCOUNTS = os.getenv("ADMIN_ACCOUNTS", "").strip()

    # Optional Google Sheets Apps Script sync (auto-enabled when credentials are set unless explicitly false)
    APPS_SCRIPT_URL = os.getenv("APPS_SCRIPT_URL", "").strip()
    API_SECRET = os.getenv("API_SECRET", "").strip()
    ENABLE_SHEETS_SYNC = _as_bool(
        os.getenv("ENABLE_SHEETS_SYNC"),
        default=bool(APPS_SCRIPT_URL and API_SECRET),
    )

    # Pagination
    TICKETS_PER_PAGE = 15
    ASSETS_PER_PAGE = 20
    LOGS_PER_PAGE = 30
