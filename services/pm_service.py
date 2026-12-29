import calendar
from datetime import date, datetime
from config import PM_FREQUENCIES
from database import get_db, log_activity, now_iso
from services.ticket_service import parse_cost

THAI_MONTHS = [
    "",
    "มกราคม",
    "กุมภาพันธ์",
    "มีนาคม",
    "เมษายน",
    "พฤษภาคม",
    "มิถุนายน",
    "กรกฎาคม",
    "สิงหาคม",
    "กันยายน",
    "ตุลาคม",
    "พฤศจิกายน",
    "ธันวาคม",
]

FREQUENCY_MONTH_OFFSET = {
    "รายเดือน": 1,
    "รายไตรมาส": 3,
    "ทุก 6 เดือน": 6,
    "รายปี": 12,
}


def _add_months(iso_date: str, months: int) -> str:
    d = date.fromisoformat(iso_date)
    total_months = (d.year * 12 + (d.month - 1)) + months
    ny = total_months // 12
    nm = (total_months % 12) + 1
    max_day = calendar.monthrange(ny, nm)[1]
    nd = min(d.day, max_day)
    return date(ny, nm, nd).isoformat()


def _valid_iso_date(value: str) -> bool:
    try:
        date.fromisoformat(value)
        return True
    except ValueError:
        return False


def _enrich_pm(row, today_str: str) -> dict:
    item = dict(row)
    if item["status"] == "ตรวจเช็คแล้ว":
        item["display_status"] = "ตรวจเช็คแล้ว"
    elif item["scheduled_date"] < today_str:
        item["display_status"] = "เกินกำหนด"
    else:
        item["display_status"] = "ยังไม่ถึงกำหนด"
    return item


def count_overdue_pm() -> int:
    db = get_db()
    today_str = date.today().isoformat()
    return db.execute(
        "SELECT COUNT(*) AS cnt FROM pm_schedules WHERE status != 'ตรวจเช็คแล้ว' AND scheduled_date < ?",
        (today_str,),
    ).fetchone()["cnt"]


def get_pm_calendar_data(year: int | None = None, month: int | None = None, status_filter: str = "") -> dict:
    today = date.today()
    today_str = today.isoformat()

    if year is None or month is None or not (2000 <= year <= 2100) or not (1 <= month <= 12):
        year, month = today.year, today.month

    month_prefix = f"{year:04d}-{month:02d}"
    db = get_db()
    month_rows = db.execute(
        "SELECT * FROM pm_schedules WHERE substr(scheduled_date, 1, 7) = ? ORDER BY scheduled_date ASC, id ASC",
        (month_prefix,),
    ).fetchall()

    month_items = [_enrich_pm(r, today_str) for r in month_rows]
    if status_filter in ("เกินกำหนด", "ยังไม่ถึงกำหนด", "ตรวจเช็คแล้ว"):
        filtered_items = [x for x in month_items if x["display_status"] == status_filter]
    else:
        filtered_items = month_items

    by_day: dict[int, list[dict]] = {}
    for item in filtered_items:
        day_num = int(item["scheduled_date"].split("-")[2])
        by_day.setdefault(day_num, []).append(item)

    cal = calendar.Calendar(firstweekday=6)  # Sunday first
    weeks = []
    for week in cal.monthdayscalendar(year, month):
        week_cells = []
        for day_num in week:
            iso = f"{year:04d}-{month:02d}-{day_num:02d}" if day_num > 0 else ""
            week_cells.append(
                {
                    "day": day_num,
                    "iso": iso,
                    "is_today": iso == today_str,
                    "tasks": by_day.get(day_num, []) if day_num > 0 else [],
                }
            )
        weeks.append(week_cells)

    prev_y, prev_m = (year - 1, 12) if month == 1 else (year, month - 1)
    next_y, next_m = (year + 1, 1) if month == 12 else (year, month + 1)

    summary = {
        "total": len(month_items),
        "overdue": sum(1 for x in month_items if x["display_status"] == "เกินกำหนด"),
        "upcoming": sum(1 for x in month_items if x["display_status"] == "ยังไม่ถึงกำหนด"),
        "completed": sum(1 for x in month_items if x["display_status"] == "ตรวจเช็คแล้ว"),
    }

    # Global overdue items (including earlier months) so nothing slips through the cracks
    global_overdue = [
        _enrich_pm(r, today_str)
        for r in db.execute(
            "SELECT * FROM pm_schedules WHERE status != 'ตรวจเช็คแล้ว' AND scheduled_date < ? ORDER BY scheduled_date ASC LIMIT 20",
            (today_str,),
        ).fetchall()
    ]

    return {
        "year": year,
        "month": month,
        "month_label": f"{THAI_MONTHS[month]} {year + 543}",
        "prev_year": prev_y,
        "prev_month": prev_m,
        "next_year": next_y,
        "next_month": next_m,
        "weeks": weeks,
        "rows": filtered_items,
        "summary": summary,
        "global_overdue": global_overdue,
        "today_iso": today_str,
    }


def create_pm(form_data: dict, actor: str, ip_address: str) -> tuple[bool, str]:
    title = (form_data.get("title") or "").strip()[:180]
    asset_code = (form_data.get("asset_code") or "").strip()[:60]
    device_name = (form_data.get("device_name") or "").strip()[:150]
    technician = (form_data.get("technician") or "").strip()[:100]
    scheduled_date = (form_data.get("scheduled_date") or "").strip()
    frequency = (form_data.get("frequency") or "ครั้งเดียว").strip()
    checklist_note = (form_data.get("checklist_note") or "").strip()[:1500]
    ok_cost, cost = parse_cost(form_data.get("cost"))

    if not title or not _valid_iso_date(scheduled_date):
        return False, "กรุณากรอกชื่อแผนงานและวันที่กำหนดการให้ถูกต้อง"
    if frequency not in PM_FREQUENCIES:
        frequency = "ครั้งเดียว"
    if not ok_cost:
        return False, "ค่าใช้จ่ายต้องเป็นตัวเลขที่ไม่ติดลบ"

    db = get_db()
    if asset_code and not device_name:
        asset = db.execute("SELECT name FROM assets WHERE asset_code = ? COLLATE NOCASE", (asset_code,)).fetchone()
        if asset:
            device_name = asset["name"]

    ts = now_iso()
    cur = db.execute(
        """
        INSERT INTO pm_schedules (
            title, asset_code, device_name, technician, scheduled_date, frequency,
            status, checklist_note, completed_at, cost, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, 'ยังไม่ถึงกำหนด', ?, '', ?, ?, ?)
        """,
        (title, asset_code, device_name, technician, scheduled_date, frequency, checklist_note, cost, ts, ts),
    )
    log_activity(
        actor,
        "สร้างแผนบำรุงรักษา PM",
        "pm",
        f"PM-{cur.lastrowid}",
        f"{title} | วันที่ {scheduled_date} | รอบ: {frequency}",
        ip_address,
        db,
    )
    db.commit()
    return True, f"เพิ่มแผนบำรุงรักษา '{title}' เรียบร้อยแล้ว"


def update_pm(pm_id: int, form_data: dict, actor: str, ip_address: str) -> tuple[bool, str]:
    title = (form_data.get("title") or "").strip()[:180]
    asset_code = (form_data.get("asset_code") or "").strip()[:60]
    device_name = (form_data.get("device_name") or "").strip()[:150]
    technician = (form_data.get("technician") or "").strip()[:100]
    scheduled_date = (form_data.get("scheduled_date") or "").strip()
    frequency = (form_data.get("frequency") or "ครั้งเดียว").strip()
    status = (form_data.get("status") or "ยังไม่ถึงกำหนด").strip()
    checklist_note = (form_data.get("checklist_note") or "").strip()[:1500]
    ok_cost, cost = parse_cost(form_data.get("cost"))

    if not title or not _valid_iso_date(scheduled_date):
        return False, "กรุณากรอกชื่อแผนงานและวันที่กำหนดการให้ถูกต้อง"
    if frequency not in PM_FREQUENCIES:
        frequency = "ครั้งเดียว"
    if status not in ("ยังไม่ถึงกำหนด", "ตรวจเช็คแล้ว"):
        status = "ยังไม่ถึงกำหนด"
    if not ok_cost:
        return False, "ค่าใช้จ่ายต้องเป็นตัวเลขที่ไม่ติดลบ"

    db = get_db()
    existing = db.execute("SELECT * FROM pm_schedules WHERE id = ?", (pm_id,)).fetchone()
    if not existing:
        return False, "ไม่พบรายการแผนบำรุงรักษาที่ระบุ"

    ts = now_iso()
    completed_at = existing["completed_at"]
    if status == "ตรวจเช็คแล้ว" and not completed_at:
        completed_at = ts
    elif status != "ตรวจเช็คแล้ว":
        completed_at = ""

    db.execute(
        """
        UPDATE pm_schedules
        SET title = ?, asset_code = ?, device_name = ?, technician = ?, scheduled_date = ?,
            frequency = ?, status = ?, checklist_note = ?, completed_at = ?, cost = ?, updated_at = ?
        WHERE id = ?
        """,
        (
            title,
            asset_code,
            device_name,
            technician,
            scheduled_date,
            frequency,
            status,
            checklist_note,
            completed_at,
            cost,
            ts,
            pm_id,
        ),
    )
    log_activity(actor, "แก้ไขแผนบำรุงรักษา PM", "pm", f"PM-{pm_id}", f"{title} | สถานะ: {status}", ip_address, db)
    db.commit()
    return True, f"บันทึกแผนบำรุงรักษา '{title}' เรียบร้อยแล้ว"


def complete_pm(pm_id: int, checklist_note: str, raw_cost, create_next: bool, actor: str, ip_address: str) -> tuple[bool, str]:
    ok_cost, cost = parse_cost(raw_cost)
    if not ok_cost:
        return False, "ค่าใช้จ่ายต้องเป็นตัวเลขที่ไม่ติดลบ"

    db = get_db()
    existing = db.execute("SELECT * FROM pm_schedules WHERE id = ?", (pm_id,)).fetchone()
    if not existing:
        return False, "ไม่พบรายการแผนบำรุงรักษา"

    ts = now_iso()
    clean_note = (checklist_note or "").strip()[:1500] or existing["checklist_note"]
    db.execute(
        """
        UPDATE pm_schedules
        SET status = 'ตรวจเช็คแล้ว', checklist_note = ?, cost = ?, completed_at = ?, updated_at = ?
        WHERE id = ?
        """,
        (clean_note, cost, ts, ts, pm_id),
    )

    extra_msg = ""
    offset = FREQUENCY_MONTH_OFFSET.get(existing["frequency"])
    if create_next and offset:
        next_date = _add_months(existing["scheduled_date"], offset)
        db.execute(
            """
            INSERT INTO pm_schedules (
                title, asset_code, device_name, technician, scheduled_date, frequency,
                status, checklist_note, completed_at, cost, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'ยังไม่ถึงกำหนด', '', '', 0.0, ?, ?)
            """,
            (
                existing["title"],
                existing["asset_code"],
                existing["device_name"],
                existing["technician"],
                next_date,
                existing["frequency"],
                ts,
                ts,
            ),
        )
        extra_msg = f" และสร้างรอบถัดไปวันที่ {next_date} แล้ว"

    log_activity(
        actor,
        "ตรวจเช็ค PM สำเร็จ",
        "pm",
        f"PM-{pm_id}",
        f"{existing['title']} | ค่าใช้จ่าย: {cost:,.2f} บาท{extra_msg}",
        ip_address,
        db,
    )
    db.commit()
    return True, f"บันทึกการตรวจเช็ค '{existing['title']}' เรียบร้อยแล้ว{extra_msg}"


def delete_pm(pm_id: int, actor: str, ip_address: str) -> tuple[bool, str]:
    db = get_db()
    existing = db.execute("SELECT * FROM pm_schedules WHERE id = ?", (pm_id,)).fetchone()
    if not existing:
        return False, "ไม่พบรายการแผนบำรุงรักษา"
    db.execute("DELETE FROM pm_schedules WHERE id = ?", (pm_id,))
    log_activity(actor, "ลบแผนบำรุงรักษา PM", "pm", f"PM-{pm_id}", existing["title"], ip_address, db)
    db.commit()
    return True, f"ลบแผนบำรุงรักษา '{existing['title']}' เรียบร้อยแล้ว"
