import csv
import io
from datetime import date
from config import OPEN_STATUSES, PRIORITIES, STATUSES
from database import get_db
from security import sanitize_csv_cell
from services.ticket_service import normalize_priority, normalize_status

REPORT_CATALOG = [
    {
        "key": "workload",
        "title": "ข้อมูลการทำงาน",
        "desc": "สรุปภาระงานและอัตราปิดงานของช่างแต่ละคนครบทุกสถานะ",
        "badge": "ช่าง / SLA",
    },
    {
        "key": "pm",
        "title": "แผนบำรุงรักษา (PM)",
        "desc": "รายงานผลการตรวจเช็คเชิงป้องกัน ตรงเวลา เกินกำหนด และค่าใช้จ่าย",
        "badge": "PM",
    },
    {
        "key": "assets",
        "title": "ทะเบียนอุปกรณ์",
        "desc": "รายการอุปกรณ์ทั้งหมด จำนวนครั้งที่ซ่อม และค่าซ่อมสะสม",
        "badge": "ทรัพย์สิน",
    },
    {
        "key": "summary",
        "title": "สรุปจำนวนงานซ่อม",
        "desc": "สถิติงานซ่อมรายเดือน งานค้าง งานสำเร็จ และอัตราปิดงาน",
        "badge": "รายเดือน",
    },
    {
        "key": "priority",
        "title": "ความเร่งด่วน",
        "desc": "จำแนกงานตามระดับปกติ เร่งด่วน และเร่งด่วนมาก",
        "badge": "Priority",
    },
    {
        "key": "devices",
        "title": "สถิติการซ่อมบำรุง",
        "desc": "อันดับอุปกรณ์ที่เกิดปัญหาบ่อยที่สุดพร้อมสัดส่วนและค่าใช้จ่าย",
        "badge": "Top Issues",
    },
    {
        "key": "costs",
        "title": "ค่าซ่อมบำรุง",
        "desc": "สรุปค่าซ่อมและค่าบำรุงรักษา PM รายเดือนและรายการค่าใช้จ่ายสูง",
        "badge": "การเงิน",
    },
    {
        "key": "logs",
        "title": "System Log",
        "desc": "ประวัติการใช้งานและการเปลี่ยนแปลงสถานะทั้งหมดในระบบ",
        "badge": "Audit",
    },
]

REPORT_MAP = {r["key"]: r for r in REPORT_CATALOG}


def _date_clause(column: str, date_from: str, date_to: str):
    clauses = []
    params = []
    if date_from:
        clauses.append(f"substr({column}, 1, 10) >= ?")
        params.append(date_from)
    if date_to:
        clauses.append(f"substr({column}, 1, 10) <= ?")
        params.append(date_to)
    return ("WHERE " + " AND ".join(clauses)) if clauses else "", params


def build_report(report_key: str, date_from: str = "", date_to: str = "") -> dict:
    key = report_key if report_key in REPORT_MAP else "workload"
    db = get_db()
    meta = REPORT_MAP[key]
    today_str = date.today().isoformat()

    if key == "workload":
        where_sql, params = _date_clause("date_reported", date_from, date_to)
        rows = db.execute(f"SELECT technician, status, repair_cost FROM tickets {where_sql}", params).fetchall()
        stats = {}
        for r in rows:
            tech = (r["technician"] or "").strip() or "ยังไม่ระบุช่าง"
            st = normalize_status(r["status"])
            if tech not in stats:
                stats[tech] = {s: 0 for s in STATUSES}
                stats[tech]["total"] = 0
                stats[tech]["cost"] = 0.0
            stats[tech][st] += 1
            stats[tech]["total"] += 1
            stats[tech]["cost"] += float(r["repair_cost"] or 0)

        table_rows = []
        for tech, d in sorted(stats.items(), key=lambda kv: kv[1]["total"], reverse=True):
            eff = max(0, d["total"] - d["ยกเลิก"])
            rate = round((d["สำเร็จ"] / eff) * 100, 1) if eff > 0 else 0.0
            table_rows.append(
                {
                    "technician": tech,
                    "counts": {s: d[s] for s in STATUSES},
                    "total": d["total"],
                    "rate": rate,
                    "cost": round(d["cost"], 2),
                }
            )
        headers = ["ผู้ดำเนินการ", *STATUSES, "รวมทั้งหมด", "อัตราสำเร็จ (%)", "ค่าซ่อมรวม (บาท)"]
        csv_rows = [
            [r["technician"], *[r["counts"][s] for s in STATUSES], r["total"], r["rate"], f"{r['cost']:.2f}"]
            for r in table_rows
        ]
        return {
            "meta": meta,
            "key": key,
            "rows": table_rows,
            "statuses": STATUSES,
            "headers": headers,
            "csv_rows": csv_rows,
            "summary_cards": [
                {"label": "จำนวนผู้ดำเนินการ", "value": f"{len(table_rows)} คน"},
                {"label": "จำนวนงานทั้งหมด", "value": f"{sum(r['total'] for r in table_rows)} งาน"},
                {"label": "ปิดงานสำเร็จ", "value": f"{sum(r['counts']['สำเร็จ'] for r in table_rows)} งาน"},
            ],
        }

    if key == "pm":
        where_sql, params = _date_clause("scheduled_date", date_from, date_to)
        rows = db.execute(f"SELECT * FROM pm_schedules {where_sql} ORDER BY scheduled_date DESC", params).fetchall()
        items = []
        overdue = upcoming = completed = 0
        total_cost = 0.0
        for r in rows:
            item = dict(r)
            if item["status"] == "ตรวจเช็คแล้ว":
                item["display_status"] = "ตรวจเช็คแล้ว"
                completed += 1
            elif item["scheduled_date"] < today_str:
                item["display_status"] = "เกินกำหนด"
                overdue += 1
            else:
                item["display_status"] = "ยังไม่ถึงกำหนด"
                upcoming += 1
            total_cost += float(item["cost"] or 0)
            items.append(item)

        headers = ["วันที่กำหนด", "แผนงาน PM", "รหัสอุปกรณ์", "อุปกรณ์", "ผู้รับผิดชอบ", "รอบการตรวจ", "สถานะ", "ค่าใช้จ่าย (บาท)"]
        csv_rows = [
            [
                i["scheduled_date"],
                i["title"],
                i["asset_code"] or "-",
                i["device_name"] or "-",
                i["technician"] or "-",
                i["frequency"],
                i["display_status"],
                f"{float(i['cost'] or 0):.2f}",
            ]
            for i in items
        ]
        return {
            "meta": meta,
            "key": key,
            "rows": items,
            "headers": headers,
            "csv_rows": csv_rows,
            "summary_cards": [
                {"label": "แผน PM ทั้งหมด", "value": f"{len(items)} รายการ"},
                {"label": "ตรวจเช็คแล้ว", "value": f"{completed} รายการ"},
                {"label": "เกินกำหนด", "value": f"{overdue} รายการ"},
                {"label": "ค่าใช้จ่าย PM รวม", "value": f"{total_cost:,.2f} ฿"},
            ],
        }

    if key == "assets":
        rows = db.execute(
            """
            SELECT a.*,
                   (SELECT COUNT(*) FROM tickets t WHERE t.asset_code = a.asset_code COLLATE NOCASE) AS repair_count,
                   (SELECT COALESCE(SUM(t.repair_cost), 0) FROM tickets t WHERE t.asset_code = a.asset_code COLLATE NOCASE) AS repair_cost,
                   (SELECT COALESCE(SUM(p.cost), 0) FROM pm_schedules p WHERE p.asset_code = a.asset_code COLLATE NOCASE) AS pm_cost
            FROM assets a
            ORDER BY repair_count DESC, a.asset_code ASC
            """
        ).fetchall()
        items = [dict(r) for r in rows]
        headers = ["รหัสอุปกรณ์", "ชื่ออุปกรณ์", "หมวดหมู่", "หน่วยงาน", "สถานที่", "สถานะ", "จำนวนครั้งที่ซ่อม", "ค่าใช้จ่ายสะสม (บาท)"]
        csv_rows = [
            [
                i["asset_code"],
                i["name"],
                i["category"],
                i["department"] or "-",
                i["location"] or "-",
                i["status"],
                i["repair_count"],
                f"{float(i['repair_cost'] or 0) + float(i['pm_cost'] or 0):.2f}",
            ]
            for i in items
        ]
        return {
            "meta": meta,
            "key": key,
            "rows": items,
            "headers": headers,
            "csv_rows": csv_rows,
            "summary_cards": [
                {"label": "อุปกรณ์ทั้งหมด", "value": f"{len(items)} รายการ"},
                {"label": "ใช้งานปกติ", "value": f"{sum(1 for i in items if i['status'] == 'ใช้งานปกติ')} รายการ"},
                {"label": "กำลังส่งซ่อม", "value": f"{sum(1 for i in items if i['status'] == 'กำลังส่งซ่อม')} รายการ"},
                {
                    "label": "ค่าบำรุงรักษาสะสม",
                    "value": f"{sum(float(i['repair_cost'] or 0) + float(i['pm_cost'] or 0) for i in items):,.2f} ฿",
                },
            ],
        }

    if key == "summary":
        where_sql, params = _date_clause("date_reported", date_from, date_to)
        rows = db.execute(f"SELECT substr(date_reported, 1, 7) AS ym, status, repair_cost FROM tickets {where_sql}", params).fetchall()
        monthly = {}
        for r in rows:
            ym = r["ym"] or "ไม่ระบุ"
            st = normalize_status(r["status"])
            if ym not in monthly:
                monthly[ym] = {"ym": ym, "total": 0, "open": 0, "completed": 0, "cancelled": 0, "cost": 0.0}
            monthly[ym]["total"] += 1
            monthly[ym]["cost"] += float(r["repair_cost"] or 0)
            if st == "สำเร็จ":
                monthly[ym]["completed"] += 1
            elif st == "ยกเลิก":
                monthly[ym]["cancelled"] += 1
            else:
                monthly[ym]["open"] += 1

        items = []
        for ym in sorted(monthly.keys(), reverse=True):
            d = monthly[ym]
            eff = max(0, d["total"] - d["cancelled"])
            d["rate"] = round((d["completed"] / eff) * 100, 1) if eff > 0 else 0.0
            d["cost"] = round(d["cost"], 2)
            items.append(d)

        headers = ["เดือน (YYYY-MM)", "แจ้งซ่อมทั้งหมด", "ค้างดำเนินการ", "สำเร็จ", "ยกเลิก", "อัตราสำเร็จ (%)", "ค่าซ่อมรวม (บาท)"]
        csv_rows = [
            [i["ym"], i["total"], i["open"], i["completed"], i["cancelled"], i["rate"], f"{i['cost']:.2f}"]
            for i in items
        ]
        return {
            "meta": meta,
            "key": key,
            "rows": items,
            "headers": headers,
            "csv_rows": csv_rows,
            "chart_data": {i["ym"]: i["total"] for i in reversed(items[:12])},
            "summary_cards": [
                {"label": "รวมงานทั้งหมด", "value": f"{sum(i['total'] for i in items)} งาน"},
                {"label": "ปิดงานสำเร็จ", "value": f"{sum(i['completed'] for i in items)} งาน"},
                {"label": "ยังค้างอยู่", "value": f"{sum(i['open'] for i in items)} งาน"},
            ],
        }

    if key == "priority":
        where_sql, params = _date_clause("date_reported", date_from, date_to)
        rows = db.execute(f"SELECT priority, status FROM tickets {where_sql}", params).fetchall()
        data = {p: {"priority": p, "total": 0, "open": 0, "completed": 0, "cancelled": 0} for p in PRIORITIES}
        for r in rows:
            p = normalize_priority(r["priority"])
            st = normalize_status(r["status"])
            data[p]["total"] += 1
            if st == "สำเร็จ":
                data[p]["completed"] += 1
            elif st == "ยกเลิก":
                data[p]["cancelled"] += 1
            else:
                data[p]["open"] += 1
        grand = sum(d["total"] for d in data.values())
        items = []
        for p in PRIORITIES:
            d = data[p]
            d["percent"] = round((d["total"] / grand) * 100, 1) if grand > 0 else 0.0
            items.append(d)

        headers = ["ระดับความเร่งด่วน", "จำนวนทั้งหมด", "สัดส่วน (%)", "ค้างดำเนินการ", "สำเร็จ", "ยกเลิก"]
        csv_rows = [[i["priority"], i["total"], i["percent"], i["open"], i["completed"], i["cancelled"]] for i in items]
        return {
            "meta": meta,
            "key": key,
            "rows": items,
            "headers": headers,
            "csv_rows": csv_rows,
            "chart_data": {i["priority"]: i["total"] for i in items},
            "summary_cards": [
                {"label": "เร่งด่วนมาก", "value": f"{data['เร่งด่วนมาก']['total']} งาน"},
                {"label": "เร่งด่วน", "value": f"{data['เร่งด่วน']['total']} งาน"},
                {"label": "ปกติ", "value": f"{data['ปกติ']['total']} งาน"},
            ],
        }

    if key == "devices":
        where_sql, params = _date_clause("date_reported", date_from, date_to)
        rows = db.execute(
            f"""
            SELECT CASE WHEN TRIM(device) = '' THEN 'อื่นๆ' ELSE device END AS device_name,
                   COUNT(*) AS total,
                   SUM(CASE WHEN status = 'สำเร็จ' THEN 1 ELSE 0 END) AS completed,
                   COALESCE(SUM(repair_cost), 0) AS cost
            FROM tickets {where_sql}
            GROUP BY device_name
            ORDER BY total DESC, cost DESC
            """,
            params,
        ).fetchall()
        grand = sum(r["total"] for r in rows)
        items = []
        for r in rows:
            items.append(
                {
                    "device": r["device_name"],
                    "total": r["total"],
                    "completed": r["completed"],
                    "percent": round((r["total"] / grand) * 100, 1) if grand > 0 else 0.0,
                    "cost": round(float(r["cost"] or 0), 2),
                }
            )
        headers = ["ประเภท / ชื่ออุปกรณ์", "จำนวนครั้งที่เสีย", "สัดส่วน (%)", "ซ่อมสำเร็จ", "ค่าซ่อมรวม (บาท)"]
        csv_rows = [[i["device"], i["total"], i["percent"], i["completed"], f"{i['cost']:.2f}"] for i in items]
        return {
            "meta": meta,
            "key": key,
            "rows": items,
            "headers": headers,
            "csv_rows": csv_rows,
            "chart_data": {i["device"]: i["total"] for i in items[:10]},
            "summary_cards": [
                {"label": "ชนิดอุปกรณ์ที่แจ้งซ่อม", "value": f"{len(items)} รายการ"},
                {"label": "พบบ่อยที่สุด", "value": items[0]["device"] if items else "-"},
                {"label": "จำนวนครั้งรวม", "value": f"{grand} ครั้ง"},
            ],
        }

    if key == "costs":
        t_where, t_params = _date_clause("date_reported", date_from, date_to)
        p_where, p_params = _date_clause("scheduled_date", date_from, date_to)

        t_rows = db.execute(
            f"SELECT ticket_no, date_reported, device, asset_code, department, technician, note, repair_cost "
            f"FROM tickets {t_where} ORDER BY date_reported DESC",
            t_params,
        ).fetchall()
        p_rows = db.execute(
            f"SELECT id, scheduled_date, title, asset_code, device_name, technician, cost "
            f"FROM pm_schedules {p_where} ORDER BY scheduled_date DESC",
            p_params,
        ).fetchall()

        monthly_costs: dict[str, dict] = {}
        detail_items = []
        repair_sum = 0.0
        pm_sum = 0.0

        for r in t_rows:
            c = float(r["repair_cost"] or 0)
            repair_sum += c
            ym = (r["date_reported"] or "")[:7] or "ไม่ระบุ"
            monthly_costs.setdefault(ym, {"ym": ym, "repair_cost": 0.0, "pm_cost": 0.0, "total": 0.0})
            monthly_costs[ym]["repair_cost"] += c
            monthly_costs[ym]["total"] += c
            if c > 0:
                detail_items.append(
                    {
                        "date": r["date_reported"],
                        "type": "งานซ่อม",
                        "ref": r["ticket_no"],
                        "item": f"{r['device']} ({r['asset_code'] or '-'})",
                        "department": r["department"] or "-",
                        "technician": r["technician"] or "-",
                        "amount": round(c, 2),
                    }
                )

        for r in p_rows:
            c = float(r["cost"] or 0)
            pm_sum += c
            ym = (r["scheduled_date"] or "")[:7] or "ไม่ระบุ"
            monthly_costs.setdefault(ym, {"ym": ym, "repair_cost": 0.0, "pm_cost": 0.0, "total": 0.0})
            monthly_costs[ym]["pm_cost"] += c
            monthly_costs[ym]["total"] += c
            if c > 0:
                detail_items.append(
                    {
                        "date": r["scheduled_date"],
                        "type": "บำรุงรักษา PM",
                        "ref": f"PM-{r['id']}",
                        "item": f"{r['title']} ({r['asset_code'] or r['device_name'] or '-'})",
                        "department": "-",
                        "technician": r["technician"] or "-",
                        "amount": round(c, 2),
                    }
                )

        detail_items.sort(key=lambda x: x["date"], reverse=True)
        monthly_list = [monthly_costs[k] for k in sorted(monthly_costs.keys(), reverse=True)]

        headers = ["วันที่", "ประเภท", "เลขอ้างอิง", "รายการ", "หน่วยงาน", "ผู้ดำเนินการ", "จำนวนเงิน (บาท)"]
        csv_rows = [
            [i["date"], i["type"], i["ref"], i["item"], i["department"], i["technician"], f"{i['amount']:.2f}"]
            for i in detail_items
        ]
        return {
            "meta": meta,
            "key": key,
            "rows": detail_items,
            "monthly_costs": monthly_list,
            "headers": headers,
            "csv_rows": csv_rows,
            "chart_data": {m["ym"]: round(m["total"], 2) for m in reversed(monthly_list[:12])},
            "summary_cards": [
                {"label": "ค่าซ่อมบำรุงรวม", "value": f"{repair_sum:,.2f} ฿"},
                {"label": "ค่าตรวจเช็ค PM รวม", "value": f"{pm_sum:,.2f} ฿"},
                {"label": "ยอดใช้จ่ายสุทธิ", "value": f"{repair_sum + pm_sum:,.2f} ฿"},
            ],
        }

    # logs
    where_sql, params = _date_clause("created_at", date_from, date_to)
    rows = db.execute(
        f"SELECT * FROM activity_logs {where_sql} ORDER BY created_at DESC, id DESC LIMIT 500",
        params,
    ).fetchall()
    items = [dict(r) for r in rows]
    headers = ["วันเวลา", "ผู้ดำเนินการ", "กิจกรรม", "ประเภท", "รหัสอ้างอิง", "รายละเอียด", "IP"]
    csv_rows = [
        [i["created_at"], i["actor"], i["action"], i["target_type"], i["target_id"], i["detail"], i["ip_address"]]
        for i in items
    ]
    return {
        "meta": meta,
        "key": key,
        "rows": items,
        "headers": headers,
        "csv_rows": csv_rows,
        "summary_cards": [
            {"label": "บันทึกกิจกรรม (ล่าสุดสูงสุด 500)", "value": f"{len(items)} รายการ"},
        ],
    }


def export_csv_bytes(headers: list[str], rows: list[list]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([sanitize_csv_cell(h) for h in headers])
    for row in rows:
        writer.writerow([sanitize_csv_cell(cell) for cell in row])
    # UTF-8 with BOM so Thai characters open cleanly in Microsoft Excel
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def export_tickets_csv_bytes(tickets: list[dict]) -> bytes:
    headers = [
        "เลขที่งาน",
        "วันที่แจ้ง",
        "ชื่อผู้แจ้ง",
        "ช่องทางติดต่อ",
        "สาขา/หน่วยงาน",
        "อุปกรณ์",
        "รหัสอุปกรณ์",
        "สถานที่",
        "อาการเสีย",
        "ความเร่งด่วน",
        "สถานะ",
        "ผู้ดำเนินการ",
        "บันทึก/วิธีแก้ไข",
        "ค่าซ่อม (บาท)",
        "วันที่ปิดงาน",
    ]
    rows = [
        [
            t["ticket_no"],
            t["date_reported"],
            t["requester_name"],
            t["contact"],
            t["department"],
            t["device"],
            t["asset_code"],
            t["location"],
            t["problem"],
            t["priority"],
            t["status"],
            t["technician"],
            t["note"],
            f"{float(t['repair_cost'] or 0):.2f}",
            t["completed_at"],
        ]
        for t in tickets
    ]
    return export_csv_bytes(headers, rows)
