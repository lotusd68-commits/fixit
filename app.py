import hmac
import os
from collections import Counter
from datetime import datetime, timedelta
from functools import wraps

import requests
from dotenv import load_dotenv
from flask import Flask, render_template, request, flash, redirect, url_for, session

load_dotenv()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

app = Flask(
    __name__,
    template_folder=os.path.join(BASE_DIR, "templates"),
    static_folder=os.path.join(BASE_DIR, "static"),
)
app.secret_key = os.getenv("FLASK_SECRET_KEY", "เปลี่ยนค่านี้ก่อนใช้งานจริง")

APPS_SCRIPT_URL = os.getenv("APPS_SCRIPT_URL")
API_SECRET = os.getenv("API_SECRET")
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "").strip()
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")

PRIORITIES = {
    "ปกติ": "Normal",
    "เร่งด่วน": "Urgent",
    "เร่งด่วนมาก": "Critical",
}

STATUS_OPTIONS = ["แจ้งซ่อม", "กำลังซ่อม", "รออะไหล่", "ซ่อมเสร็จ", "ปิดงาน", "ยกเลิก"]


def current_user():
    return session.get("user")


def is_admin_role(role_value):
    return str(role_value or "").strip().lower() in ("admin", "ผู้ดูแล", "ผู้ดูแลระบบ", "แอดมิน")


def match_env_admin(username, password):
    if not ADMIN_USERNAME or not ADMIN_PASSWORD:
        return False
    return (
        username.lower() == ADMIN_USERNAME.lower()
        and hmac.compare_digest(password, ADMIN_PASSWORD)
    )


def safe_next_url(candidate, default_url):
    if candidate and candidate.startswith("/") and not candidate.startswith("//"):
        return candidate
    return default_url


def login_required(view):
    """ต้องล็อกอิน (user ธรรมดาและ admin เข้าได้)"""
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not current_user():
            flash("กรุณาเข้าสู่ระบบก่อนแจ้งซ่อม", "error")
            return redirect(url_for("login", next=request.path))
        return view(*args, **kwargs)
    return wrapper


def admin_required(view):
    """เฉพาะ admin"""
    @wraps(view)
    def wrapper(*args, **kwargs):
        user = current_user()
        if not user:
            flash("กรุณาเข้าสู่ระบบผู้ดูแลระบบก่อน", "error")
            return redirect(url_for("admin_login", next=request.path))
        if user.get("role") != "admin":
            flash("หน้านี้สำหรับผู้ดูแลระบบเท่านั้น", "error")
            return redirect(url_for("dashboard"))
        return view(*args, **kwargs)
    return wrapper


@app.context_processor
def inject_user():
    return {"user": current_user()}


@app.route("/login", methods=["GET", "POST"])
def login():
    next_url = safe_next_url(request.values.get("next"), url_for("home"))

    if request.method == "GET":
        return render_template("login.html", next_url=next_url)

    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")
    if not username or not password:
        flash("กรุณากรอกชื่อผู้ใช้และรหัสผ่าน", "error")
        return redirect(url_for("login", next=next_url))

    if match_env_admin(username, password):
        session.clear()
        session["user"] = {"username": ADMIN_USERNAME, "name": "ผู้ดูแลระบบ", "role": "admin"}
        return redirect(next_url)

    if not APPS_SCRIPT_URL or not API_SECRET:
        flash("ยังไม่ได้ตั้งค่าการเชื่อมต่อ กรุณาตรวจสอบไฟล์ .env", "error")
        return redirect(url_for("login", next=next_url))

    try:
        response = requests.post(
            APPS_SCRIPT_URL,
            json={"secret": API_SECRET, "action": "login", "username": username, "password": password},
            timeout=25,
        )
        response.raise_for_status()
        result = response.json()
    except (requests.RequestException, ValueError):
        flash("เชื่อมต่อระบบตรวจสอบผู้ใช้ไม่ได้ กรุณาลองอีกครั้ง", "error")
        return redirect(url_for("login", next=next_url))

    if not result.get("success") or not result.get("user"):
        message = result.get("message", "เข้าสู่ระบบไม่สำเร็จ")
        if "กรุณากรอกชื่อผู้แจ้ง" in message:
            message = "Apps Script ยังไม่รองรับการล็อกอิน (ต้องเพิ่มโค้ดและ Deploy เวอร์ชันใหม่)"
        flash(message, "error")
        return redirect(url_for("login", next=next_url))

    u = result["user"]
    role = "admin" if is_admin_role(u.get("role")) else "user"
    session.clear()
    session["user"] = {"username": u.get("username", username), "name": u.get("name") or username, "role": role}
    if result.get("isNewUser"):
        flash("สร้างบัญชีและเข้าสู่ระบบเรียบร้อย", "success")
    return redirect(next_url)


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    next_url = safe_next_url(request.values.get("next"), url_for("admin_panel"))

    if request.method == "GET":
        user = current_user()
        if user and user.get("role") == "admin":
            return redirect(next_url)
        return render_template("admin_login.html", next_url=next_url)

    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")
    if not username or not password:
        flash("กรุณากรอกชื่อผู้ใช้และรหัสผ่านแอดมิน", "error")
        return redirect(url_for("admin_login", next=next_url))

    if match_env_admin(username, password):
        session.clear()
        session["user"] = {"username": ADMIN_USERNAME, "name": "ผู้ดูแลระบบ", "role": "admin"}
        return redirect(next_url)

    if not APPS_SCRIPT_URL or not API_SECRET:
        flash("ชื่อผู้ใช้หรือรหัสผ่านแอดมินไม่ถูกต้อง", "error")
        return redirect(url_for("admin_login", next=next_url))

    try:
        response = requests.post(
            APPS_SCRIPT_URL,
            json={
                "secret": API_SECRET,
                "action": "login",
                "username": username,
                "password": password,
                "adminOnly": True,
            },
            timeout=25,
        )
        response.raise_for_status()
        result = response.json()
    except (requests.RequestException, ValueError):
        flash("เชื่อมต่อระบบตรวจสอบผู้ใช้ไม่ได้ กรุณาลองอีกครั้ง", "error")
        return redirect(url_for("admin_login", next=next_url))

    u = result.get("user") if result.get("success") else None
    if not u or not is_admin_role(u.get("role")):
        flash("ชื่อผู้ใช้หรือรหัสผ่านไม่ถูกต้อง หรือบัญชีนี้ไม่มีสิทธิ์ผู้ดูแลระบบ", "error")
        return redirect(url_for("admin_login", next=next_url))

    session.clear()
    session["user"] = {"username": u.get("username", username), "name": u.get("name") or username, "role": "admin"}
    return redirect(next_url)


@app.route("/logout")
def logout():
    was_admin = (current_user() or {}).get("role") == "admin"
    session.clear()
    flash("ออกจากระบบแล้ว", "success")
    return redirect(url_for("admin_login" if was_admin else "login"))


@app.route("/", methods=["GET", "POST"])
@login_required
def home():
    if request.method == "GET":
        return render_template("index.html")

    form = request.form
    required_fields = ["requesterName", "device", "problem"]

    if any(not form.get(field, "").strip() for field in required_fields):
        flash("กรุณากรอกชื่อผู้แจ้ง อุปกรณ์ และอาการเสีย", "error")
        return redirect(url_for("home"))

    if not APPS_SCRIPT_URL or not API_SECRET:
        flash("ยังไม่ได้ตั้งค่าการเชื่อมต่อ กรุณาตรวจสอบไฟล์ .env", "error")
        return redirect(url_for("home"))

    payload = {
        "secret": API_SECRET,
        "requesterName": form.get("requesterName", "").strip(),
        "contact": form.get("contact", "").strip(),
        "department": form.get("department", "").strip(),
        "device": form.get("device", "").strip(),
        "assetId": form.get("assetId", "").strip(),
        "location": form.get("location", "").strip(),
        "problem": form.get("problem", "").strip(),
        "priority": PRIORITIES.get(form.get("priority"), "Normal"),
    }

    try:
        response = requests.post(APPS_SCRIPT_URL, json=payload, timeout=25)
        response.raise_for_status()
        result = response.json()

        if result.get("success"):
            flash(f"ส่งคำขอเรียบร้อย เลขที่งาน: {result.get('ticketNo')}", "success")
        else:
            flash(f"บันทึกไม่สำเร็จ: {result.get('message', 'เกิดข้อผิดพลาด')}", "error")

    except requests.RequestException:
        flash("เชื่อมต่อระบบบันทึกข้อมูลไม่ได้ กรุณาลองอีกครั้ง", "error")
    except ValueError:
        flash("ระบบได้รับคำตอบที่อ่านไม่ได้ กรุณาตรวจสอบ Apps Script", "error")

    return redirect(url_for("home"))


def fetch_tickets():
    """ดึงรายการแจ้งซ่อมทั้งหมดจาก Apps Script (action=list)"""
    response = requests.get(
        APPS_SCRIPT_URL,
        params={"action": "list", "secret": API_SECRET},
        timeout=25,
    )
    response.raise_for_status()
    result = response.json()
    if not result.get("success"):
        raise RuntimeError(result.get("message", "ดึงข้อมูลไม่สำเร็จ"))
    return result.get("tickets", [])


def parse_date(value):
    """แปลงวันที่จากชีต (dd/MM/yyyy HH:mm หรือ ISO) เป็น datetime"""
    text = str(value or "").strip()
    for fmt in ("%d/%m/%Y %H:%M", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            pass
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return parsed.astimezone().replace(tzinfo=None) if parsed.tzinfo else parsed
    except ValueError:
        return datetime.min


def ticket_datetime(ticket):
    """เวลาแจ้งจริง (มีวินาที) จากเลขที่งาน IT-yyyyMMdd-HHmmss-xxx ถ้าอ่านไม่ได้ใช้ค่าจากชีต"""
    parts = str(ticket.get("ticketNo", "")).split("-")
    if len(parts) >= 3:
        try:
            return datetime.strptime(parts[1] + parts[2], "%Y%m%d%H%M%S")
        except ValueError:
            pass
    return parse_date(ticket.get("dateReported"))


def status_group(status):
    s = (status or "").strip().lower()
    if s in ("received", "แจ้งซ่อม", "รอรับเรื่อง", "") or ("รอ" in s and "อะไหล่" not in s):
        return "received"
    if s in ("completed", "closed") or any(k in s for k in ("เสร็จ", "ปิดงาน", "สำเร็จ")):
        return "done"
    if s == "cancelled" or "ยกเลิก" in s:
        return "cancelled"
    return "progress"


def count_by(items, key, limit=None):
    counter = Counter((item.get(key) or "ไม่ระบุ") for item in items)
    pairs = counter.most_common(limit)
    return {"labels": [p[0] for p in pairs], "values": [p[1] for p in pairs]}


@app.route("/dashboard")
def dashboard():
    if not APPS_SCRIPT_URL or not API_SECRET:
        return render_template("dashboard.html", error="ยังไม่ได้ตั้งค่าการเชื่อมต่อ กรุณาตรวจสอบไฟล์ .env")

    try:
        tickets = fetch_tickets()
    except (requests.RequestException, ValueError, RuntimeError) as exc:
        return render_template(
            "dashboard.html",
            error=f"ดึงข้อมูลไม่สำเร็จ: {exc} (ตรวจสอบว่าอัปเดต Code.gs และ Deploy เวอร์ชันใหม่แล้ว)",
        )

    total = len(tickets)
    groups = Counter(status_group(t.get("status")) for t in tickets)
    done = groups.get("done", 0)

    # แนวโน้มรายวัน 14 วันล่าสุด
    today = datetime.now().date()
    days = [today - timedelta(days=i) for i in range(13, -1, -1)]
    per_day = Counter(ticket_datetime(t).date() for t in tickets)
    data = {
        "kpi": {
            "total": total,
            "received": groups.get("received", 0),
            "progress": groups.get("progress", 0),
            "done": done,
            "urgent": sum(1 for t in tickets if t.get("priority") in ("Urgent", "Critical")),
            "rate": round(done * 100 / total) if total else 0,
        },
        "status": count_by(tickets, "status"),
        "priority": count_by(tickets, "priority"),
        "device": count_by(tickets, "device", 6),
        "department": count_by(tickets, "department", 6),
        "trend": {
            "labels": [d.strftime("%d/%m") for d in days],
            "values": [per_day.get(d, 0) for d in days],
        },
    }
    recent = sorted(tickets, key=ticket_datetime, reverse=True)[:10]
    for t in recent:
        t["reportedAt"] = ticket_datetime(t).strftime("%d/%m/%Y %H:%M:%S")
        t["statusGroup"] = status_group(t.get("status"))
    return render_template("dashboard.html", data=data, recent=recent, error=None)


@app.route("/admin")
@admin_required
def admin_panel():
    if not APPS_SCRIPT_URL or not API_SECRET:
        return render_template(
            "admin.html",
            tickets=[],
            kpi=None,
            statuses=STATUS_OPTIONS,
            error="ยังไม่ได้ตั้งค่าการเชื่อมต่อ กรุณาตรวจสอบไฟล์ .env",
        )

    try:
        tickets = fetch_tickets()
    except (requests.RequestException, ValueError, RuntimeError) as exc:
        return render_template(
            "admin.html",
            tickets=[],
            kpi=None,
            statuses=STATUS_OPTIONS,
            error=f"ดึงข้อมูลไม่สำเร็จ: {exc}",
        )

    sorted_tickets = sorted(tickets, key=ticket_datetime, reverse=True)
    for t in sorted_tickets:
        t["reportedAt"] = ticket_datetime(t).strftime("%d/%m/%Y %H:%M:%S")
        t["statusGroup"] = status_group(t.get("status"))

    groups = Counter(t["statusGroup"] for t in sorted_tickets)
    kpi = {
        "total": len(sorted_tickets),
        "received": groups.get("received", 0),
        "progress": groups.get("progress", 0),
        "done": groups.get("done", 0),
        "urgent": sum(1 for t in sorted_tickets if t.get("priority") in ("Urgent", "Critical")),
    }
    return render_template("admin.html", tickets=sorted_tickets, kpi=kpi, statuses=STATUS_OPTIONS, error=None)


@app.route("/admin/update", methods=["POST"])
@admin_required
def admin_update():
    ticket_no = request.form.get("ticketNo", "").strip()
    status = request.form.get("status", "").strip()
    technician = request.form.get("technician", "").strip()
    note = request.form.get("note", "").strip()

    if not ticket_no or not status:
        flash("ข้อมูลไม่ครบถ้วน กรุณาระบุเลขที่งานและสถานะ", "error")
        return redirect(url_for("admin_panel"))

    payload = {
        "secret": API_SECRET,
        "action": "update",
        "ticketNo": ticket_no,
        "status": status,
        "technician": technician or (current_user() or {}).get("name", "admin"),
        "note": note,
    }

    try:
        response = requests.post(APPS_SCRIPT_URL, json=payload, timeout=25)
        response.raise_for_status()
        result = response.json()
        if result.get("success"):
            flash(f"อัปเดตงาน {ticket_no} เป็น '{status}' เรียบร้อยแล้ว", "success")
        else:
            flash(f"อัปเดตไม่สำเร็จ: {result.get('message', 'เกิดข้อผิดพลาด')}", "error")
    except (requests.RequestException, ValueError):
        flash("เชื่อมต่อระบบบันทึกข้อมูลไม่ได้ กรุณาลองอีกครั้ง", "error")

    return redirect(url_for("admin_panel"))


if __name__ == "__main__":
    app.run(debug=True)
