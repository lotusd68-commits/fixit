import hmac
import secrets
import threading
import time
from collections import defaultdict, deque
from functools import wraps
from flask import abort, current_app, flash, redirect, request, session, url_for


class RateLimiter:
    """Thread-safe in-memory sliding window rate limiter."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._events: dict[str, deque[float]] = defaultdict(deque)

    def is_allowed(self, key: str, max_requests: int, window_seconds: int) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            bucket = self._events[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= max_requests:
                retry_after = max(1, int(window_seconds - (now - bucket[0])))
                return False, retry_after
            bucket.append(now)
            return True, 0

    def record_only(self, key: str, window_seconds: int) -> int:
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            bucket = self._events[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            bucket.append(now)
            return len(bucket)

    def check_count(self, key: str, max_requests: int, window_seconds: int) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            bucket = self._events[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= max_requests:
                retry_after = max(1, int(window_seconds - (now - bucket[0])))
                return False, retry_after
            return True, 0

    def reset(self, key: str) -> None:
        with self._lock:
            self._events.pop(key, None)

    def clear_all(self) -> None:
        with self._lock:
            self._events.clear()


rate_limiter = RateLimiter()


def get_client_ip() -> str:
    # On Vercel edge proxy, remote_addr is 127.0.0.1 for all visitors; read edge-verified IP header
    if current_app.config.get("IS_VERCEL"):
        real_ip = (request.headers.get("X-Real-IP") or "").strip()
        if real_ip:
            return real_ip
        xff = (request.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
        if xff:
            return xff
    return (request.remote_addr or "unknown").strip()


def get_csrf_token() -> str:
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def validate_csrf() -> None:
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        session_token = session.get("_csrf_token", "")
        form_token = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token") or ""
        if not session_token or not form_token or not hmac.compare_digest(session_token, form_token):
            abort(403, description="CSRF token ไม่ถูกต้องหรือหมดอายุ กรุณารีเฟรชหน้าแล้วลองใหม่อีกครั้ง")


def apply_security_headers(response):
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com; "
        "img-src 'self' data:; "
        "connect-src 'self'; "
        "form-action 'self'; "
        "frame-ancestors 'none'; "
        "base-uri 'self'",
    )
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")

    # Prevent browser caching of authenticated or login pages
    if request.path.startswith("/admin") or request.path == "/login":
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
    return response


def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get("user_id"):
            flash("กรุณาเข้าสู่ระบบก่อนใช้งานหน้านี้", "error")
            return redirect(url_for("public.login", next=request.full_path.rstrip("?")))
        return f(*args, **kwargs)
    return decorated


def staff_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get("user_id"):
            flash("กรุณาเข้าสู่ระบบก่อนใช้งานหน้านี้", "error")
            return redirect(url_for("public.login", next=request.full_path.rstrip("?")))
        if session.get("user_role") not in ("admin", "technician"):
            flash("หน้านี้สำหรับผู้ดูแลระบบ (Admin) เท่านั้น", "error")
            return redirect(url_for("admin.dashboard"))
        return f(*args, **kwargs)
    return decorated


def admin_role_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get("user_id"):
            flash("กรุณาเข้าสู่ระบบก่อนใช้งานหน้านี้", "error")
            return redirect(url_for("public.login"))
        if session.get("user_role") != "admin":
            flash("เฉพาะผู้ดูแลระบบ (Admin) เท่านั้นที่สามารถดำเนินการนี้ได้", "error")
            return redirect(url_for("admin.dashboard"))
        return f(*args, **kwargs)
    return decorated


def is_safe_redirect_url(target: str | None) -> bool:
    if not target:
        return False
    return target.startswith("/") and not target.startswith("//") and "\\" not in target


def validate_password_strength(password: str) -> tuple[bool, str]:
    if len(password) < 8:
        return False, "รหัสผ่านต้องมีความยาวอย่างน้อย 8 ตัวอักษร"
    if not any(ch.isalpha() for ch in password) or not any(ch.isdigit() for ch in password):
        return False, "รหัสผ่านต้องมีทั้งตัวอักษรและตัวเลขผสมกัน"
    return True, ""


def sanitize_csv_cell(value) -> str:
    """Prevent CSV formula injection in Excel / Google Sheets."""
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def mask_contact(contact: str) -> str:
    """Mask phone or email for public ticket tracking."""
    c = (contact or "").strip()
    if not c:
        return "-"
    if "@" in c:
        local, _, domain = c.partition("@")
        masked_local = (local[:2] + "***") if len(local) > 2 else "***"
        return f"{masked_local}@{domain}"
    if len(c) >= 6:
        return c[:3] + "****" + c[-2:]
    return "***"
