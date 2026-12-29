import math
import sqlite3
from datetime import date
from config import ASSET_CATEGORIES, ASSET_STATUSES
from database import get_db, log_activity, now_iso


def list_assets(
    search: str = "",
    department: str = "",
    status: str = "",
    category: str = "",
    page: int = 1,
    per_page: int = 20,
) -> dict:
    db = get_db()
    clauses = []
    params: list = []

    if search.strip():
        like = f"%{search.strip()}%"
        clauses.append(
            "(a.asset_code LIKE ? OR a.name LIKE ? OR a.brand_model LIKE ? "
            "OR a.serial_number LIKE ? OR a.department LIKE ? OR a.location LIKE ?)"
        )
        params.extend([like] * 6)
    if department.strip():
        clauses.append("a.department = ?")
        params.append(department.strip())
    if status in ASSET_STATUSES:
        clauses.append("a.status = ?")
        params.append(status)
    if category in ASSET_CATEGORIES:
        clauses.append("a.category = ?")
        params.append(category)

    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    total = db.execute(f"SELECT COUNT(*) AS cnt FROM assets a {where_sql}", params).fetchone()["cnt"]

    page = max(1, page)
    pages = max(1, math.ceil(total / per_page))
    if page > pages:
        page = pages
    offset = (page - 1) * per_page

    rows = db.execute(
        f"""
        SELECT a.*,
               (SELECT COUNT(*) FROM tickets t WHERE t.asset_code = a.asset_code COLLATE NOCASE) AS repair_count,
               (SELECT COALESCE(SUM(t.repair_cost), 0) FROM tickets t WHERE t.asset_code = a.asset_code COLLATE NOCASE) AS repair_cost_total,
               (SELECT COUNT(*) FROM pm_schedules p WHERE p.asset_code = a.asset_code COLLATE NOCASE) AS pm_count,
               (SELECT COALESCE(SUM(p.cost), 0) FROM pm_schedules p WHERE p.asset_code = a.asset_code COLLATE NOCASE) AS pm_cost_total
        FROM assets a
        {where_sql}
        ORDER BY a.updated_at DESC, a.asset_code ASC
        LIMIT ? OFFSET ?
        """,
        [*params, per_page, offset],
    ).fetchall()

    departments = [
        r["department"]
        for r in db.execute(
            "SELECT DISTINCT department FROM assets WHERE TRIM(department) != '' ORDER BY department ASC"
        ).fetchall()
    ]

    return {
        "rows": [dict(r) for r in rows],
        "total": total,
        "page": page,
        "pages": pages,
        "per_page": per_page,
        "departments": departments,
    }


def list_all_asset_options() -> list[dict]:
    db = get_db()
    rows = db.execute(
        "SELECT asset_code, name, department, location FROM assets ORDER BY asset_code ASC"
    ).fetchall()
    return [dict(r) for r in rows]


def get_asset_detail(asset_id: int) -> dict | None:
    db = get_db()
    asset = db.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
    if not asset:
        return None
    asset_dict = dict(asset)
    code = asset_dict["asset_code"]

    repairs = [
        dict(r)
        for r in db.execute(
            "SELECT * FROM tickets WHERE asset_code = ? COLLATE NOCASE ORDER BY date_reported DESC, id DESC",
            (code,),
        ).fetchall()
    ]
    today_str = date.today().isoformat()
    pms = []
    for r in db.execute(
        "SELECT * FROM pm_schedules WHERE asset_code = ? COLLATE NOCASE ORDER BY scheduled_date DESC, id DESC",
        (code,),
    ).fetchall():
        item = dict(r)
        if item["status"] == "ตรวจเช็คแล้ว":
            item["display_status"] = "ตรวจเช็คแล้ว"
        elif item["scheduled_date"] < today_str:
            item["display_status"] = "เกินกำหนด"
        else:
            item["display_status"] = "ยังไม่ถึงกำหนด"
        pms.append(item)

    cost_entries = []
    total_repair_cost = 0.0
    total_pm_cost = 0.0
    for t in repairs:
        c = float(t["repair_cost"] or 0)
        total_repair_cost += c
        if c > 0:
            cost_entries.append(
                {
                    "date": t["completed_at"] or t["updated_at"] or t["date_reported"],
                    "source": "งานซ่อม",
                    "ref": t["ticket_no"],
                    "description": t["note"] or t["problem"],
                    "technician": t["technician"] or "-",
                    "amount": c,
                }
            )
    for p in pms:
        c = float(p["cost"] or 0)
        total_pm_cost += c
        if c > 0:
            cost_entries.append(
                {
                    "date": p["completed_at"] or p["scheduled_date"],
                    "source": "บำรุงรักษา PM",
                    "ref": f"PM-{p['id']}",
                    "description": p["checklist_note"] or p["title"],
                    "technician": p["technician"] or "-",
                    "amount": c,
                }
            )
    cost_entries.sort(key=lambda x: x["date"], reverse=True)

    warranty_state = "ไม่ระบุ"
    if asset_dict["warranty_expiry"]:
        warranty_state = "อยู่ในประกัน" if asset_dict["warranty_expiry"] >= today_str else "หมดประกันแล้ว"

    return {
        "asset": asset_dict,
        "warranty_state": warranty_state,
        "repairs": repairs,
        "pms": pms,
        "cost_entries": cost_entries,
        "total_repair_cost": round(total_repair_cost, 2),
        "total_pm_cost": round(total_pm_cost, 2),
        "grand_total_cost": round(total_repair_cost + total_pm_cost, 2),
    }


def _validate_asset_fields(form_data: dict) -> tuple[bool, dict | str]:
    asset_code = (form_data.get("asset_code") or "").strip()[:60]
    name = (form_data.get("name") or "").strip()[:150]
    category = (form_data.get("category") or "อื่นๆ").strip()
    if category not in ASSET_CATEGORIES:
        category = "อื่นๆ"
    status = (form_data.get("status") or "ใช้งานปกติ").strip()
    if status not in ASSET_STATUSES:
        status = "ใช้งานปกติ"

    if not asset_code or not name:
        return False, "กรุณากรอกรหัสอุปกรณ์และชื่ออุปกรณ์"

    return True, {
        "asset_code": asset_code,
        "name": name,
        "category": category,
        "brand_model": (form_data.get("brand_model") or "").strip()[:150],
        "serial_number": (form_data.get("serial_number") or "").strip()[:100],
        "department": (form_data.get("department") or "").strip()[:120],
        "location": (form_data.get("location") or "").strip()[:150],
        "purchase_date": (form_data.get("purchase_date") or "").strip()[:10],
        "warranty_expiry": (form_data.get("warranty_expiry") or "").strip()[:10],
        "status": status,
        "notes": (form_data.get("notes") or "").strip()[:1000],
    }


def create_asset(form_data: dict, actor: str, ip_address: str) -> tuple[bool, str]:
    ok, parsed = _validate_asset_fields(form_data)
    if not ok:
        return False, parsed  # type: ignore[return-value]

    db = get_db()
    ts = now_iso()
    try:
        db.execute(
            """
            INSERT INTO assets (
                asset_code, name, category, brand_model, serial_number, department,
                location, purchase_date, warranty_expiry, status, notes, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                parsed["asset_code"],
                parsed["name"],
                parsed["category"],
                parsed["brand_model"],
                parsed["serial_number"],
                parsed["department"],
                parsed["location"],
                parsed["purchase_date"],
                parsed["warranty_expiry"],
                parsed["status"],
                parsed["notes"],
                ts,
                ts,
            ),
        )
        log_activity(
            actor,
            "เพิ่มทะเบียนอุปกรณ์",
            "asset",
            parsed["asset_code"],
            f"{parsed['name']} ({parsed['department'] or '-'})",
            ip_address,
            db,
        )
        db.commit()
        return True, f"เพิ่มอุปกรณ์ '{parsed['asset_code']}' เรียบร้อยแล้ว"
    except sqlite3.IntegrityError:
        db.rollback()
        return False, f"รหัสอุปกรณ์ '{parsed['asset_code']}' มีอยู่ในระบบแล้ว"


def update_asset(asset_id: int, form_data: dict, actor: str, ip_address: str) -> tuple[bool, str]:
    ok, parsed = _validate_asset_fields(form_data)
    if not ok:
        return False, parsed  # type: ignore[return-value]

    db = get_db()
    existing = db.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
    if not existing:
        return False, "ไม่พบอุปกรณ์ที่ต้องการแก้ไข"

    ts = now_iso()
    try:
        db.execute(
            """
            UPDATE assets
            SET asset_code = ?, name = ?, category = ?, brand_model = ?, serial_number = ?,
                department = ?, location = ?, purchase_date = ?, warranty_expiry = ?,
                status = ?, notes = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                parsed["asset_code"],
                parsed["name"],
                parsed["category"],
                parsed["brand_model"],
                parsed["serial_number"],
                parsed["department"],
                parsed["location"],
                parsed["purchase_date"],
                parsed["warranty_expiry"],
                parsed["status"],
                parsed["notes"],
                ts,
                asset_id,
            ),
        )
        # Keep ticket & PM asset_code references synchronized if code changed
        if existing["asset_code"].lower() != parsed["asset_code"].lower():
            db.execute(
                "UPDATE tickets SET asset_code = ? WHERE asset_code = ? COLLATE NOCASE",
                (parsed["asset_code"], existing["asset_code"]),
            )
            db.execute(
                "UPDATE pm_schedules SET asset_code = ? WHERE asset_code = ? COLLATE NOCASE",
                (parsed["asset_code"], existing["asset_code"]),
            )

        log_activity(
            actor,
            "แก้ไขทะเบียนอุปกรณ์",
            "asset",
            parsed["asset_code"],
            f"ชื่อ: {parsed['name']} | สถานะ: {parsed['status']}",
            ip_address,
            db,
        )
        db.commit()
        return True, f"บันทึกข้อมูลอุปกรณ์ '{parsed['asset_code']}' เรียบร้อยแล้ว"
    except sqlite3.IntegrityError:
        db.rollback()
        return False, f"รหัสอุปกรณ์ '{parsed['asset_code']}' ซ้ำกับรายการอื่นในระบบ"


def delete_asset(asset_id: int, actor: str, ip_address: str) -> tuple[bool, str]:
    db = get_db()
    existing = db.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
    if not existing:
        return False, "ไม่พบอุปกรณ์ที่ต้องการลบ"
    db.execute("DELETE FROM assets WHERE id = ?", (asset_id,))
    log_activity(actor, "ลบทะเบียนอุปกรณ์", "asset", existing["asset_code"], existing["name"], ip_address, db)
    db.commit()
    return True, f"ลบอุปกรณ์ '{existing['asset_code']}' เรียบร้อยแล้ว"
