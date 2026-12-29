import math
import sqlite3
from datetime import datetime
from config import OPEN_STATUSES, PRIORITIES, STATUSES
from database import get_db, log_activity, now_iso


PRIORITY_ALIASES = {
    "normal": "ปกติ",
    "ปกติ": "ปกติ",
    "urgent": "เร่งด่วน",
    "เร่งด่วน": "เร่งด่วน",
    "critical": "เร่งด่วนมาก",
    "เร่งด่วนมาก": "เร่งด่วนมาก",
}

STATUS_ALIASES = {
    "received": "แจ้งซ่อม",
    "ซ่อมเสร็จ": "สำเร็จ",
    "completed": "สำเร็จ",
    "done": "สำเร็จ",
    "cancelled": "ยกเลิก",
}


def normalize_status(status: str | None) -> str:
    st = (status or "").strip()
    if not st:
        return "แจ้งซ่อม"
    mapped = STATUS_ALIASES.get(st.lower(), st)
    return mapped if mapped in STATUSES else "แจ้งซ่อม"


def normalize_priority(priority: str | None) -> str:
    pr = (priority or "").strip()
    if not pr:
        return "ปกติ"
    mapped = PRIORITY_ALIASES.get(pr.lower(), pr)
    return mapped if mapped in PRIORITIES else "ปกติ"


def parse_cost(raw_value) -> tuple[bool, float]:
    if raw_value is None or str(raw_value).strip() == "":
        return True, 0.0
    try:
        val = float(str(raw_value).replace(",", "").strip())
        if val < 0 or math.isnan(val) or math.isinf(val):
            return False, 0.0
        return True, round(val, 2)
    except ValueError:
        return False, 0.0


def _generate_ticket_no(db: sqlite3.Connection) -> str:
    prefix = datetime.now().strftime("IT-%Y%m-")
    row = db.execute(
        "SELECT ticket_no FROM tickets WHERE ticket_no LIKE ? ORDER BY ticket_no DESC LIMIT 1",
        (prefix + "%",),
    ).fetchone()
    next_seq = 1
    if row:
        tail = row["ticket_no"].split("-")[-1]
        if tail.isdigit():
            next_seq = int(tail) + 1
    return f"{prefix}{next_seq:04d}"


def _ensure_asset_exists(db: sqlite3.Connection, asset_code: str, device: str, department: str, location: str) -> None:
    code = (asset_code or "").strip()
    if not code:
        return
    existing = db.execute("SELECT id FROM assets WHERE asset_code = ? COLLATE NOCASE", (code,)).fetchone()
    if existing:
        return
    ts = now_iso()
    db.execute(
        """
        INSERT INTO assets (asset_code, name, category, department, location, status, created_at, updated_at)
        VALUES (?, ?, 'อื่นๆ', ?, ?, 'ใช้งานปกติ', ?, ?)
        """,
        (code, device or code, department or "", location or "", ts, ts),
    )


def create_ticket(form_data: dict, actor: str = "public", ip_address: str = "") -> tuple[bool, dict | str]:
    requester_name = (form_data.get("requesterName") or "").strip()[:120]
    contact = (form_data.get("contact") or "").strip()[:120]
    department = (form_data.get("department") or "").strip()[:120]
    device = (form_data.get("device") or "").strip()[:150]
    asset_code = (form_data.get("assetId") or "").strip()[:60]
    location = (form_data.get("location") or "").strip()[:150]
    problem = (form_data.get("problem") or "").strip()[:2000]
    priority = normalize_priority(form_data.get("priority"))

    if not requester_name or not device or not problem:
        return False, "กรุณากรอกชื่อผู้แจ้ง อุปกรณ์ และอาการเสียให้ครบถ้วน"

    db = get_db()
    ts = now_iso()

    # Retry on rare concurrent ticket_no collision
    for _ in range(5):
        ticket_no = _generate_ticket_no(db)
        try:
            db.execute(
                """
                INSERT INTO tickets (
                    ticket_no, requester_name, contact, department, device, asset_code,
                    location, problem, priority, status, technician, note, repair_cost,
                    date_reported, updated_at, completed_at, synced_to_sheet
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'แจ้งซ่อม', '', '', 0.0, ?, ?, '', 0)
                """,
                (
                    ticket_no,
                    requester_name,
                    contact,
                    department,
                    device,
                    asset_code,
                    location,
                    problem,
                    priority,
                    ts,
                    ts,
                ),
            )
            _ensure_asset_exists(db, asset_code, device, department, location)
            log_activity(
                actor if actor != "public" else requester_name,
                "แจ้งซ่อมใหม่",
                "ticket",
                ticket_no,
                f"อุปกรณ์: {device} | ความเร่งด่วน: {priority}",
                ip_address,
                db,
            )
            db.commit()
            row = db.execute("SELECT * FROM tickets WHERE ticket_no = ?", (ticket_no,)).fetchone()
            return True, dict(row)
        except sqlite3.IntegrityError:
            db.rollback()
            continue

    return False, "ไม่สามารถออกเลขที่งานได้ในขณะนี้ กรุณาลองใหม่อีกครั้ง"


def update_ticket(
    ticket_no: str,
    status: str,
    technician: str,
    note: str,
    raw_cost,
    actor: str,
    ip_address: str,
) -> tuple[bool, dict | str]:
    clean_no = (ticket_no or "").strip()
    if not clean_no:
        return False, "ไม่พบเลขที่งานซ่อม"

    if status not in STATUSES:
        return False, "สถานะงานซ่อมไม่ถูกต้อง"

    ok_cost, repair_cost = parse_cost(raw_cost)
    if not ok_cost:
        return False, "ค่าใช้จ่ายต้องเป็นตัวเลขที่ไม่ติดลบ"

    clean_tech = (technician or "").strip()[:100]
    clean_note = (note or "").strip()[:2000]

    db = get_db()
    existing = db.execute("SELECT * FROM tickets WHERE ticket_no = ?", (clean_no,)).fetchone()
    if not existing:
        return False, f"ไม่พบงานซ่อมเลขที่ {clean_no}"

    ts = now_iso()
    completed_at = existing["completed_at"]
    if status == "สำเร็จ" and not completed_at:
        completed_at = ts
    elif status != "สำเร็จ":
        completed_at = ""

    db.execute(
        """
        UPDATE tickets
        SET status = ?, technician = ?, note = ?, repair_cost = ?,
            updated_at = ?, completed_at = ?, synced_to_sheet = 0
        WHERE ticket_no = ?
        """,
        (status, clean_tech, clean_note, repair_cost, ts, completed_at, clean_no),
    )

    # Sync linked asset status automatically when sending for external repair or completing
    if existing["asset_code"]:
        if status == "ส่งซ่อม / เคลม":
            db.execute(
                "UPDATE assets SET status = 'กำลังส่งซ่อม', updated_at = ? WHERE asset_code = ? COLLATE NOCASE AND status != 'ปลดระวาง'",
                (ts, existing["asset_code"]),
            )
        elif status in ("สำเร็จ", "ยกเลิก"):
            db.execute(
                "UPDATE assets SET status = 'ใช้งานปกติ', updated_at = ? WHERE asset_code = ? COLLATE NOCASE AND status = 'กำลังส่งซ่อม'",
                (ts, existing["asset_code"]),
            )

    changes = []
    if existing["status"] != status:
        changes.append(f"สถานะ: {existing['status']} -> {status}")
    if (existing["technician"] or "") != clean_tech:
        changes.append(f"ช่าง: {existing['technician'] or '-'} -> {clean_tech or '-'}")
    if abs(float(existing["repair_cost"] or 0) - repair_cost) > 0.001:
        changes.append(f"ค่าใช้จ่าย: {existing['repair_cost']:,.2f} -> {repair_cost:,.2f} บาท")
    if (existing["note"] or "") != clean_note and clean_note:
        changes.append(f"บันทึก: {clean_note[:80]}")

    detail = " | ".join(changes) if changes else "บันทึกข้อมูลงานซ่อม"
    log_activity(actor, "อัปเดตงานซ่อม", "ticket", clean_no, detail, ip_address, db)
    db.commit()

    updated = db.execute("SELECT * FROM tickets WHERE ticket_no = ?", (clean_no,)).fetchone()
    return True, dict(updated)


def delete_ticket(ticket_no: str, actor: str, ip_address: str) -> tuple[bool, str]:
    clean_no = (ticket_no or "").strip()
    db = get_db()
    existing = db.execute("SELECT * FROM tickets WHERE ticket_no = ?", (clean_no,)).fetchone()
    if not existing:
        return False, "ไม่พบงานซ่อมที่ต้องการลบ"
    db.execute("DELETE FROM tickets WHERE ticket_no = ?", (clean_no,))
    log_activity(
        actor,
        "ลบงานซ่อม",
        "ticket",
        clean_no,
        f"ผู้แจ้ง: {existing['requester_name']} | อุปกรณ์: {existing['device']}",
        ip_address,
        db,
    )
    db.commit()
    return True, f"ลบงานซ่อม {clean_no} เรียบร้อยแล้ว"


def get_ticket_by_no(ticket_no: str):
    clean_no = (ticket_no or "").strip()
    if not clean_no:
        return None
    db = get_db()
    row = db.execute(
        "SELECT * FROM tickets WHERE ticket_no = ? COLLATE NOCASE",
        (clean_no,),
    ).fetchone()
    return dict(row) if row else None


def get_ticket_logs(ticket_no: str) -> list[dict]:
    db = get_db()
    rows = db.execute(
        """
        SELECT actor, action, detail, created_at
        FROM activity_logs
        WHERE target_type = 'ticket' AND target_id = ? COLLATE NOCASE
        ORDER BY created_at DESC LIMIT 30
        """,
        (ticket_no,),
    ).fetchall()
    return [dict(r) for r in rows]


def list_tickets(
    search: str = "",
    status: str = "",
    priority: str = "",
    technician: str = "",
    date_from: str = "",
    date_to: str = "",
    page: int = 1,
    per_page: int = 15,
) -> dict:
    db = get_db()
    clauses = []
    params: list = []

    if search.strip():
        like = f"%{search.strip()}%"
        clauses.append(
            "(ticket_no LIKE ? OR requester_name LIKE ? OR department LIKE ? "
            "OR device LIKE ? OR asset_code LIKE ? OR problem LIKE ? OR technician LIKE ?)"
        )
        params.extend([like] * 7)
    if status in STATUSES:
        clauses.append("status = ?")
        params.append(status)
    elif status == "__open__":
        placeholders = ",".join("?" for _ in OPEN_STATUSES)
        clauses.append(f"status IN ({placeholders})")
        params.extend(OPEN_STATUSES)
    if priority in PRIORITIES:
        clauses.append("priority = ?")
        params.append(priority)
    if technician.strip():
        if technician == "__unassigned__":
            clauses.append("TRIM(technician) = ''")
        else:
            clauses.append("technician = ?")
            params.append(technician.strip())
    if date_from.strip():
        clauses.append("substr(date_reported, 1, 10) >= ?")
        params.append(date_from.strip())
    if date_to.strip():
        clauses.append("substr(date_reported, 1, 10) <= ?")
        params.append(date_to.strip())

    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    total = db.execute(f"SELECT COUNT(*) AS cnt FROM tickets {where_sql}", params).fetchone()["cnt"]

    page = max(1, page)
    pages = max(1, math.ceil(total / per_page))
    if page > pages:
        page = pages
    offset = (page - 1) * per_page

    rows = db.execute(
        f"SELECT * FROM tickets {where_sql} ORDER BY date_reported DESC, id DESC LIMIT ? OFFSET ?",
        [*params, per_page, offset],
    ).fetchall()

    return {
        "rows": [dict(r) for r in rows],
        "total": total,
        "page": page,
        "pages": pages,
        "per_page": per_page,
    }


def count_open_tickets() -> int:
    db = get_db()
    placeholders = ",".join("?" for _ in OPEN_STATUSES)
    return db.execute(
        f"SELECT COUNT(*) AS cnt FROM tickets WHERE status IN ({placeholders})",
        OPEN_STATUSES,
    ).fetchone()["cnt"]


def get_dashboard_data() -> dict:
    db = get_db()
    counts = {s: 0 for s in STATUSES}
    for row in db.execute("SELECT status, COUNT(*) AS cnt FROM tickets GROUP BY status").fetchall():
        st = normalize_status(row["status"])
        counts[st] = counts.get(st, 0) + row["cnt"]

    total = sum(counts.values())
    open_count = sum(counts[s] for s in OPEN_STATUSES)
    completed = counts["สำเร็จ"]
    cancelled = counts["ยกเลิก"]
    effective_total = max(0, total - cancelled)
    completion_rate = round((completed / effective_total) * 100, 1) if effective_total > 0 else 0.0

    # Complete 8-status breakdown per technician
    tech_stats: dict[str, dict] = {}
    tech_rows = db.execute(
        """
        SELECT CASE WHEN TRIM(technician) = '' THEN 'ยังไม่ระบุช่าง' ELSE technician END AS tech,
               status, COUNT(*) AS cnt
        FROM tickets
        GROUP BY tech, status
        ORDER BY tech ASC
        """
    ).fetchall()
    for r in tech_rows:
        tech = r["tech"]
        st = normalize_status(r["status"])
        if tech not in tech_stats:
            tech_stats[tech] = {s: 0 for s in STATUSES}
            tech_stats[tech]["_total"] = 0
        tech_stats[tech][st] += r["cnt"]
        tech_stats[tech]["_total"] += r["cnt"]

    # Sort technicians by total tickets descending
    tech_stats = dict(sorted(tech_stats.items(), key=lambda kv: kv[1]["_total"], reverse=True))

    # Top devices
    device_rows = db.execute(
        """
        SELECT CASE WHEN TRIM(device) = '' THEN 'อื่นๆ' ELSE device END AS dev, COUNT(*) AS cnt
        FROM tickets
        GROUP BY dev
        ORDER BY cnt DESC, dev ASC
        LIMIT 10
        """
    ).fetchall()
    device_stats = {r["dev"]: r["cnt"] for r in device_rows}

    # Monthly trend (last 6 calendar months)
    now = datetime.now()
    month_keys = []
    y, m = now.year, now.month
    for _ in range(6):
        month_keys.append(f"{y:04d}-{m:02d}")
        m -= 1
        if m == 0:
            m = 12
            y -= 1
    month_keys.reverse()

    monthly_map = {k: {"tickets": 0, "cost": 0.0} for k in month_keys}
    m_rows = db.execute(
        """
        SELECT substr(date_reported, 1, 7) AS ym, COUNT(*) AS cnt, COALESCE(SUM(repair_cost), 0) AS cost
        FROM tickets
        WHERE substr(date_reported, 1, 7) >= ?
        GROUP BY ym
        """,
        (month_keys[0],),
    ).fetchall()
    for r in m_rows:
        if r["ym"] in monthly_map:
            monthly_map[r["ym"]]["tickets"] = r["cnt"]
            monthly_map[r["ym"]]["cost"] = round(float(r["cost"] or 0), 2)

    ticket_cost_total = float(
        db.execute("SELECT COALESCE(SUM(repair_cost), 0) AS s FROM tickets").fetchone()["s"] or 0
    )
    pm_cost_total = float(
        db.execute("SELECT COALESCE(SUM(cost), 0) AS s FROM pm_schedules").fetchone()["s"] or 0
    )

    recent_tickets = [
        dict(r)
        for r in db.execute(
            "SELECT * FROM tickets ORDER BY date_reported DESC, id DESC LIMIT 6"
        ).fetchall()
    ]
    recent_logs = [
        dict(r)
        for r in db.execute(
            "SELECT * FROM activity_logs ORDER BY created_at DESC, id DESC LIMIT 8"
        ).fetchall()
    ]

    unsynced_count = db.execute(
        "SELECT COUNT(*) AS cnt FROM tickets WHERE synced_to_sheet = 0"
    ).fetchone()["cnt"]

    return {
        "counts": counts,
        "total": total,
        "open_count": open_count,
        "completion_rate": completion_rate,
        "total_cost": round(ticket_cost_total + pm_cost_total, 2),
        "ticket_cost_total": round(ticket_cost_total, 2),
        "pm_cost_total": round(pm_cost_total, 2),
        "tech_stats": tech_stats,
        "device_stats": device_stats,
        "monthly_trend": {k: monthly_map[k]["tickets"] for k in month_keys},
        "monthly_costs": {k: monthly_map[k]["cost"] for k in month_keys},
        "recent_tickets": recent_tickets,
        "recent_logs": recent_logs,
        "unsynced_count": unsynced_count,
    }
