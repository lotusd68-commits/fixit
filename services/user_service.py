from werkzeug.security import check_password_hash, generate_password_hash
from config import USER_ROLES
from database import get_db, log_activity, now_iso
from security import validate_password_strength

_DUMMY_HASH = generate_password_hash("dummy-timing-guard-password")


def local_username_exists(username: str) -> bool:
    clean_user = (username or "").strip()
    if not clean_user:
        return False
    db = get_db()
    row = db.execute("SELECT 1 FROM users WHERE username = ? COLLATE NOCASE", (clean_user,)).fetchone()
    return row is not None


def authenticate_user(username: str, password: str):
    db = get_db()
    clean_user = (username or "").strip()
    user = db.execute(
        "SELECT * FROM users WHERE username = ? COLLATE NOCASE",
        (clean_user,),
    ).fetchone()

    if not user:
        check_password_hash(_DUMMY_HASH, password or "")
        return None
    if not user["is_active"]:
        check_password_hash(_DUMMY_HASH, password or "")
        return None
    if not check_password_hash(user["password_hash"], password or ""):
        return None

    db.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (now_iso(), user["id"]))
    db.commit()
    return dict(user)


def get_user_by_id(user_id: int):
    db = get_db()
    row = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    return dict(row) if row else None


def list_users():
    db = get_db()
    rows = db.execute(
        "SELECT id, username, display_name, role, is_active, must_change_password, created_at, last_login_at "
        "FROM users ORDER BY role ASC, username ASC"
    ).fetchall()
    return [dict(r) for r in rows]


def list_technician_names() -> list[str]:
    db = get_db()
    user_rows = db.execute(
        "SELECT display_name FROM users WHERE is_active = 1 ORDER BY display_name ASC"
    ).fetchall()
    ticket_rows = db.execute(
        "SELECT DISTINCT technician FROM tickets WHERE TRIM(technician) != '' ORDER BY technician ASC"
    ).fetchall()
    names = []
    seen = set()
    for r in user_rows:
        n = r["display_name"].strip()
        if n and n not in seen:
            seen.add(n)
            names.append(n)
    for r in ticket_rows:
        n = r["technician"].strip()
        if n and n not in seen:
            seen.add(n)
            names.append(n)
    return names


def create_user(username: str, display_name: str, password: str, role: str, actor: str, ip_address: str):
    clean_username = (username or "").strip()
    clean_display = (display_name or "").strip() or clean_username
    clean_role = role if role in USER_ROLES else "technician"

    if len(clean_username) < 3 or len(clean_username) > 40 or not clean_username.replace("_", "").replace("-", "").replace(".", "").isalnum():
        return False, "ชื่อผู้ใช้ต้องยาว 3-40 ตัวอักษร และใช้เฉพาะตัวอักษร ตัวเลข . _ -"

    ok, msg = validate_password_strength(password or "")
    if not ok:
        return False, msg

    db = get_db()
    existing = db.execute("SELECT id FROM users WHERE username = ? COLLATE NOCASE", (clean_username,)).fetchone()
    if existing:
        return False, "ชื่อผู้ใช้นี้มีอยู่ในระบบแล้ว"

    db.execute(
        """
        INSERT INTO users (username, display_name, password_hash, role, is_active, must_change_password, created_at)
        VALUES (?, ?, ?, ?, 1, 0, ?)
        """,
        (clean_username, clean_display, generate_password_hash(password), clean_role, now_iso()),
    )
    log_activity(actor, "สร้างผู้ใช้", "user", clean_username, f"บทบาท: {clean_role}, ชื่อแสดง: {clean_display}", ip_address, db)
    db.commit()
    return True, f"สร้างบัญชีผู้ใช้ '{clean_username}' เรียบร้อยแล้ว"


def toggle_user_active(target_user_id: int, current_user_id: int, actor: str, ip_address: str):
    if target_user_id == current_user_id:
        return False, "ไม่สามารถปิดใช้งานบัญชีที่กำลังล็อกอินอยู่ได้"

    db = get_db()
    user = db.execute("SELECT * FROM users WHERE id = ?", (target_user_id,)).fetchone()
    if not user:
        return False, "ไม่พบผู้ใช้งานที่ระบุ"

    new_state = 0 if user["is_active"] else 1
    if new_state == 0 and user["role"] == "admin":
        active_admins = db.execute(
            "SELECT COUNT(*) AS cnt FROM users WHERE role = 'admin' AND is_active = 1"
        ).fetchone()["cnt"]
        if active_admins <= 1:
            return False, "ต้องมีผู้ดูแลระบบ (Admin) ที่เปิดใช้งานอยู่อย่างน้อย 1 บัญชี"

    db.execute("UPDATE users SET is_active = ? WHERE id = ?", (new_state, target_user_id))
    action = "เปิดใช้งานผู้ใช้" if new_state else "ระงับผู้ใช้"
    log_activity(actor, action, "user", user["username"], "", ip_address, db)
    db.commit()
    return True, f"{action} '{user['username']}' เรียบร้อยแล้ว"


def update_user_role(target_user_id: int, new_role: str, current_user_id: int, actor: str, ip_address: str):
    if new_role not in USER_ROLES:
        return False, "บทบาทผู้ใช้งานไม่ถูกต้อง"
    if target_user_id == current_user_id and new_role != "admin":
        return False, "ไม่สามารถลดสิทธิ์บัญชีของตัวเองได้"

    db = get_db()
    user = db.execute("SELECT * FROM users WHERE id = ?", (target_user_id,)).fetchone()
    if not user:
        return False, "ไม่พบผู้ใช้งานที่ระบุ"

    if user["role"] == "admin" and new_role != "admin":
        active_admins = db.execute(
            "SELECT COUNT(*) AS cnt FROM users WHERE role = 'admin' AND is_active = 1"
        ).fetchone()["cnt"]
        if active_admins <= 1:
            return False, "ต้องมีผู้ดูแลระบบ (Admin) อย่างน้อย 1 บัญชี"

    db.execute("UPDATE users SET role = ? WHERE id = ?", (new_role, target_user_id))
    log_activity(actor, "เปลี่ยนสิทธิ์ผู้ใช้", "user", user["username"], f"{user['role']} -> {new_role}", ip_address, db)
    db.commit()
    return True, f"อัปเดตบทบาทของ '{user['username']}' เป็น {new_role} แล้ว"


def change_own_password(user_id: int, current_password: str, new_password: str, confirm_password: str, ip_address: str):
    db = get_db()
    user = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if not user:
        return False, "ไม่พบผู้ใช้งาน"
    if not check_password_hash(user["password_hash"], current_password or ""):
        return False, "รหัสผ่านปัจจุบันไม่ถูกต้อง"
    if new_password != confirm_password:
        return False, "รหัสผ่านใหม่และการยืนยันไม่ตรงกัน"
    ok, msg = validate_password_strength(new_password or "")
    if not ok:
        return False, msg

    db.execute(
        "UPDATE users SET password_hash = ?, must_change_password = 0 WHERE id = ?",
        (generate_password_hash(new_password), user_id),
    )
    log_activity(user["username"], "เปลี่ยนรหัสผ่าน", "user", user["username"], "เปลี่ยนรหัสผ่านด้วยตนเอง", ip_address, db)
    db.commit()
    return True, "เปลี่ยนรหัสผ่านเรียบร้อยแล้ว"


def admin_reset_password(target_user_id: int, new_password: str, actor: str, ip_address: str):
    ok, msg = validate_password_strength(new_password or "")
    if not ok:
        return False, msg
    db = get_db()
    user = db.execute("SELECT * FROM users WHERE id = ?", (target_user_id,)).fetchone()
    if not user:
        return False, "ไม่พบผู้ใช้งานที่ระบุ"
    db.execute(
        "UPDATE users SET password_hash = ?, must_change_password = 1 WHERE id = ?",
        (generate_password_hash(new_password), target_user_id),
    )
    log_activity(actor, "รีเซ็ตรหัสผ่าน", "user", user["username"], "รีเซ็ตรหัสผ่านโดยผู้ดูแลระบบ", ip_address, db)
    db.commit()
    return True, f"รีเซ็ตรหัสผ่านของ '{user['username']}' เรียบร้อยแล้ว"
