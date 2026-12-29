from __future__ import annotations
import logging
import sqlite3
import threading
import time
from datetime import datetime
import requests
from database import get_db, log_activity, now_iso
from services.ticket_service import normalize_priority, normalize_status

logger = logging.getLogger(__name__)
_hydrate_lock = threading.Lock()
_hydrated_db_paths: set[str] = set()
_hydrate_fail_until: dict[str, float] = {}

# Map Thai web priorities to Google Sheets colored dropdown chip values
PRIORITY_TO_SHEET = {
    "ปกติ": "Normal",
    "เร่งด่วน": "Urgent",
    "เร่งด่วนมาก": "Critical",
}


def normalize_sheet_datetime(raw: str | None, fallback: str) -> str:
    text = str(raw or "").strip()
    if not text:
        return fallback
    cleaned = text.replace(",", "").strip()
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
        "%d/%m/%Y %H:%M:%S",
        "%d/%m/%Y %H:%M",
        "%d/%m/%Y",
    ):
        try:
            dt = datetime.strptime(cleaned, fmt)
            return dt.strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
    try:
        dt = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return text[:30]


def is_sheets_configured(app) -> bool:
    return bool(app.config.get("APPS_SCRIPT_URL") and app.config.get("API_SECRET"))


def _normalize_sheet_role(raw_role: str | None) -> str:
    val = str(raw_role or "").strip().lower()
    if val in ("admin", "ผู้ดูแล", "ผู้ดูแลระบบ", "แอดมิน"):
        return "admin"
    if val in ("technician", "tech", "ช่าง", "ช่างไอที"):
        return "technician"
    return "user"


def authenticate_sheet_user(
    app, username: str, password: str, admin_only: bool = False
) -> tuple[bool, dict | str, bool]:
    """Authenticate or auto-register a user against the Google Sheets 03_user tab."""
    if not is_sheets_configured(app) or not app.config.get("ENABLE_SHEETS_SYNC"):
        return False, "ชื่อผู้ใช้หรือรหัสผ่านไม่ถูกต้อง", False

    url = app.config["APPS_SCRIPT_URL"]
    secret = app.config["API_SECRET"]
    payload = {
        "secret": secret,
        "action": "login",
        "username": username,
        "password": password,
    }
    if admin_only:
        payload["adminOnly"] = True
    try:
        resp = _post_with_retry(url, payload, timeout=20)
        data = resp.json()
    except ValueError:
        logger.warning("Google Sheets login returned non-JSON response")
        return False, "ไม่สามารถตรวจสอบบัญชีกับ Google Sheets ได้ในขณะนี้", False
    except Exception as exc:
        logger.warning("Google Sheets login request failed (%s)", type(exc).__name__)
        return False, "ไม่สามารถเชื่อมต่อฐานข้อมูลผู้ใช้ (Google Sheets) ได้ในขณะนี้", False

    if not data.get("success"):
        msg = str(data.get("message") or "ชื่อผู้ใช้หรือรหัสผ่านไม่ถูกต้อง").strip()
        return False, msg, False

    raw_user = data.get("user") or {}
    clean_username = str(raw_user.get("username") or username).strip()
    display_name = str(raw_user.get("name") or clean_username).strip()
    role = _normalize_sheet_role(raw_user.get("role"))
    if role == "user" and raw_user.get("status"):
        role = _normalize_sheet_role(raw_user.get("status"))
    is_new = bool(data.get("isNewUser"))
    if admin_only and (is_new or role not in ("admin", "technician")):
        return False, "ชื่อผู้ใช้หรือรหัสผ่านไม่ถูกต้อง", False
    return True, {"username": clean_username, "display_name": display_name, "role": role}, is_new


def hydrate_if_serverless_empty(app) -> None:
    """On Vercel cold starts (/tmp DB starts empty), auto-load tickets from Google Sheets once."""
    if not is_sheets_configured(app) or not app.config.get("ENABLE_SHEETS_SYNC"):
        return
    db_key = str(app.config["DATABASE_PATH"])
    if db_key in _hydrated_db_paths:
        return
    if time.monotonic() < _hydrate_fail_until.get(db_key, 0.0):
        return
    with _hydrate_lock:
        if db_key in _hydrated_db_paths or time.monotonic() < _hydrate_fail_until.get(db_key, 0.0):
            return
        try:
            db = get_db()
            cnt = db.execute("SELECT COUNT(*) AS cnt FROM tickets").fetchone()["cnt"]
            if cnt == 0:
                ok, _msg = pull_from_sheets(app, actor="vercel-sync", ip_address="serverless", timeout=7)
                if ok:
                    _hydrated_db_paths.add(db_key)
                else:
                    _hydrate_fail_until[db_key] = time.monotonic() + 30.0
            else:
                _hydrated_db_paths.add(db_key)
        except Exception as exc:
            _hydrate_fail_until[db_key] = time.monotonic() + 30.0
            logger.warning("Serverless cold-start hydration skipped (%s)", type(exc).__name__)


def _build_sheet_payload(secret: str, ticket: dict, action: str) -> dict:
    if action == "update":
        note_parts = []
        if ticket.get("note"):
            note_parts.append(str(ticket["note"]).strip())
        cost = float(ticket.get("repair_cost") or 0)
        if cost > 0 and f"{cost:,.2f}" not in (ticket.get("note") or ""):
            note_parts.append(f"ค่าใช้จ่าย: {cost:,.2f} บาท")
        return {
            "secret": secret,
            "action": "update",
            "ticketNo": ticket["ticket_no"],
            "status": ticket["status"],
            "technician": ticket["technician"] or "",
            "note": " | ".join(note_parts),
        }
    return {
        "secret": secret,
        "requesterName": ticket["requester_name"],
        "contact": ticket["contact"] or "",
        "department": ticket["department"] or "",
        "device": ticket["device"],
        "assetId": ticket["asset_code"] or "",
        "location": ticket["location"] or "",
        "problem": ticket["problem"],
        "priority": PRIORITY_TO_SHEET.get(ticket["priority"], "Normal"),
    }


def _adopt_sheet_ticket_no(db: sqlite3.Connection, local_id: int, old_no: str, sheet_no: str) -> str:
    clean_sheet_no = str(sheet_no or "").strip()
    if not clean_sheet_no or clean_sheet_no == old_no:
        return old_no
    conflict = db.execute(
        "SELECT id FROM tickets WHERE ticket_no = ? AND id != ?",
        (clean_sheet_no, local_id),
    ).fetchone()
    if conflict:
        return old_no
    db.execute("UPDATE tickets SET ticket_no = ? WHERE id = ?", (clean_sheet_no, local_id))
    db.execute(
        "UPDATE activity_logs SET target_id = ? WHERE target_type = 'ticket' AND target_id = ?",
        (clean_sheet_no, old_no),
    )
    return clean_sheet_no


def _post_with_retry(url: str, payload: dict, timeout: int = 25):
    last_exc = None
    for attempt in range(2):
        try:
            resp = requests.post(url, json=payload, timeout=timeout)
            resp.raise_for_status()
            return resp
        except (requests.ConnectTimeout, requests.ConnectionError) as exc:
            last_exc = exc
            if attempt == 0:
                continue
            raise
    raise last_exc  # type: ignore[misc]


def sync_ticket_to_sheets(app, ticket: dict, action: str = "create", timeout: int = 25) -> tuple[bool, str]:
    """Synchronize a created or updated ticket directly to Google Sheets with safe offline fallback."""
    ticket_no = ticket["ticket_no"]
    if not app.config.get("ENABLE_SHEETS_SYNC") or not is_sheets_configured(app):
        return False, ticket_no

    url = app.config["APPS_SCRIPT_URL"]
    secret = app.config["API_SECRET"]
    payload = _build_sheet_payload(secret, ticket, action)

    try:
        resp = _post_with_retry(url, payload, timeout=timeout)
        data = resp.json()
        if not data.get("success"):
            if action == "update":
                # Fallback: if ticket does not yet exist in Google Sheets, create it first
                create_resp = _post_with_retry(
                    url,
                    _build_sheet_payload(secret, ticket, "create"),
                    timeout=timeout,
                )
                create_data = create_resp.json()
                if not create_data.get("success"):
                    logger.warning("Google Sheets rejected ticket sync for %s", ticket_no)
                    return False, ticket_no
                data = create_data
                sheet_no = str(data.get("ticketNo") or "").strip()
                if sheet_no:
                    db = get_db()
                    ticket_no = _adopt_sheet_ticket_no(db, ticket["id"], ticket_no, sheet_no)
                    # Push status/technician/note immediately after creating the row
                    updated_ticket = dict(ticket)
                    updated_ticket["ticket_no"] = ticket_no
                    _post_with_retry(
                        url,
                        _build_sheet_payload(secret, updated_ticket, "update"),
                        timeout=timeout,
                    )
            else:
                logger.warning("Google Sheets rejected ticket creation for %s", ticket_no)
                return False, ticket_no

        db = get_db()
        if action == "create":
            sheet_no = str(data.get("ticketNo") or "").strip()
            if sheet_no:
                ticket_no = _adopt_sheet_ticket_no(db, ticket["id"], ticket_no, sheet_no)
        db.execute("UPDATE tickets SET synced_to_sheet = 1 WHERE id = ?", (ticket["id"],))
        db.commit()
        return True, ticket_no
    except Exception as exc:
        logger.warning("Google Sheets sync failed for %s (%s)", ticket_no, type(exc).__name__)
        return False, ticket_no


def pull_from_sheets(app, actor: str, ip_address: str, timeout: int = 20) -> tuple[bool, str]:
    if not is_sheets_configured(app):
        return False, "ยังไม่ได้ตั้งค่า APPS_SCRIPT_URL และ API_SECRET ในไฟล์ .env"

    url = app.config["APPS_SCRIPT_URL"]
    secret = app.config["API_SECRET"]

    try:
        resp = requests.get(url, params={"secret": secret}, timeout=timeout)
        resp.raise_for_status()
        data = resp.json()
        if not data.get("success"):
            return False, "ปลายทาง Google Sheets ปฏิเสธคำขอ กรุณาตรวจสอบ API_SECRET"
        remote_tickets = data.get("tickets", [])
    except requests.Timeout:
        return False, "เชื่อมต่อ Google Sheets เกินเวลาที่กำหนด (Timeout)"
    except ValueError:
        logger.warning("Google Sheets returned non-JSON response (check Apps Script code/deployment)")
        return False, "ปลายทาง Google Apps Script ตอบกลับไม่เป็น JSON (อาจมี SyntaxError หรือยังไม่ได้ตั้งสิทธิ์ Deploy เป็น Anyone)"
    except Exception as exc:
        logger.warning("Failed pulling tickets from Google Sheets (%s)", type(exc).__name__)
        return False, "ไม่สามารถเชื่อมต่อ Google Sheets ได้ในขณะนี้"

    db = get_db()
    ts = now_iso()
    inserted = 0
    updated = 0

    for item in remote_tickets:
        ticket_no = str(item.get("ticketNo") or "").strip()
        if not ticket_no:
            continue
        requester = str(item.get("requesterName") or "ไม่ระบุ").strip()[:120]
        contact = str(item.get("contact") or "").strip()[:120]
        department = str(item.get("department") or "").strip()[:120]
        device = str(item.get("device") or "อื่นๆ").strip()[:150]
        asset_code = str(item.get("assetId") or "").strip()[:60]
        location = str(item.get("location") or "").strip()[:150]
        problem = str(item.get("problem") or "-").strip()[:2000]
        priority = normalize_priority(str(item.get("priority") or ""))
        status = normalize_status(str(item.get("status") or ""))
        technician = str(item.get("technician") or "").strip()[:100]
        note = str(item.get("note") or "").strip()[:2000]
        date_reported = normalize_sheet_datetime(item.get("dateReported"), ts)

        existing = db.execute("SELECT id FROM tickets WHERE ticket_no = ?", (ticket_no,)).fetchone()
        if existing:
            db.execute(
                """
                UPDATE tickets
                SET status = ?, technician = ?, note = ?, updated_at = ?, synced_to_sheet = 1
                WHERE ticket_no = ?
                """,
                (status, technician, note, ts, ticket_no),
            )
            updated += 1
        else:
            db.execute(
                """
                INSERT INTO tickets (
                    ticket_no, requester_name, contact, department, device, asset_code,
                    location, problem, priority, status, technician, note, repair_cost,
                    date_reported, updated_at, completed_at, synced_to_sheet
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0.0, ?, ?, ?, 1)
                """,
                (
                    ticket_no,
                    requester,
                    contact,
                    department,
                    device,
                    asset_code,
                    location,
                    problem,
                    priority,
                    status,
                    technician,
                    note,
                    date_reported,
                    ts,
                    ts if status == "สำเร็จ" else "",
                ),
            )
            inserted += 1

        if asset_code:
            has_asset = db.execute(
                "SELECT id FROM assets WHERE asset_code = ? COLLATE NOCASE", (asset_code,)
            ).fetchone()
            if not has_asset:
                db.execute(
                    """
                    INSERT INTO assets (asset_code, name, category, department, location, status, created_at, updated_at)
                    VALUES (?, ?, 'อื่นๆ', ?, ?, 'ใช้งานปกติ', ?, ?)
                    """,
                    (asset_code, device, department, location, ts, ts),
                )

    log_activity(
        actor,
        "ซิงค์ข้อมูลจาก Google Sheets",
        "sync",
        "google_sheets",
        f"นำเข้าใหม่ {inserted} รายการ, อัปเดต {updated} รายการ",
        ip_address,
        db,
    )
    db.commit()
    return True, f"ซิงค์ข้อมูลจาก Google Sheets สำเร็จ (นำเข้าใหม่ {inserted} รายการ, อัปเดต {updated} รายการ)"


def push_unsynced_tickets(app, actor: str, ip_address: str) -> tuple[bool, str]:
    if not is_sheets_configured(app):
        return False, "ยังไม่ได้ตั้งค่า APPS_SCRIPT_URL และ API_SECRET ในไฟล์ .env"

    url = app.config["APPS_SCRIPT_URL"]
    secret = app.config["API_SECRET"]
    db = get_db()
    rows = db.execute("SELECT * FROM tickets WHERE synced_to_sheet = 0 ORDER BY id ASC LIMIT 50").fetchall()
    if not rows:
        return True, "ข้อมูลทุกใบงานซิงค์กับ Google Sheets ครบถ้วนแล้ว"

    synced = 0
    failed = 0
    non_json_error = False
    for r in rows:
        ticket = dict(r)
        try:
            # Try update first; if not found in Sheet, create a new row and sync back ticketNo
            resp = _post_with_retry(url, _build_sheet_payload(secret, ticket, "update"), timeout=25)
            data = resp.json()
            if not data.get("success"):
                resp2 = _post_with_retry(url, _build_sheet_payload(secret, ticket, "create"), timeout=25)
                data = resp2.json()
                if data.get("success"):
                    sheet_no = str(data.get("ticketNo") or "").strip()
                    if sheet_no:
                        new_no = _adopt_sheet_ticket_no(db, ticket["id"], ticket["ticket_no"], sheet_no)
                        if ticket["status"] != "แจ้งซ่อม" or ticket["technician"] or ticket["note"]:
                            ticket["ticket_no"] = new_no
                            _post_with_retry(url, _build_sheet_payload(secret, ticket, "update"), timeout=25)
            if data.get("success"):
                db.execute("UPDATE tickets SET synced_to_sheet = 1 WHERE id = ?", (ticket["id"],))
                synced += 1
            else:
                failed += 1
        except ValueError:
            logger.warning("Push to Google Sheets returned non-JSON for %s", ticket["ticket_no"])
            failed += 1
            non_json_error = True
        except Exception as exc:
            logger.warning("Push to Google Sheets failed for %s (%s)", ticket["ticket_no"], type(exc).__name__)
            failed += 1

    log_activity(
        actor,
        "ส่งข้อมูลขึ้น Google Sheets",
        "sync",
        "google_sheets",
        f"สำเร็จ {synced} รายการ, ล้มเหลว {failed} รายการ",
        ip_address,
        db,
    )
    db.commit()
    if failed:
        hint = " (Google Apps Script ตอบกลับเป็นหน้า Error ไม่ใช่ JSON — กรุณาตรวจสอบโค้ดและการ Deploy ใน Apps Script)" if non_json_error else ""
        return False, f"ส่งข้อมูลสำเร็จ {synced} รายการ, ไม่สำเร็จ {failed} รายการ{hint}"
    return True, f"ส่งข้อมูลขึ้น Google Sheets สำเร็จ {synced} รายการ"
