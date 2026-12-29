from flask import Blueprint, current_app, flash, redirect, render_template, request, session, url_for
from config import PRIORITIES
from database import log_activity, get_db
from security import get_client_ip, is_safe_redirect_url, mask_contact, rate_limiter
from services.asset_service import list_all_asset_options
from services.sheets_sync import authenticate_sheet_user, sync_ticket_to_sheets
from services.ticket_service import create_ticket, get_ticket_by_no, get_ticket_logs
from services.user_service import authenticate_user, local_username_exists

public_bp = Blueprint("public", __name__)


@public_bp.route("/", methods=["GET"])
def home():
    if session.get("user_id"):
        return redirect(url_for("admin.dashboard"))
    return redirect(url_for("public.login"))


@public_bp.route("/repair", methods=["GET", "POST"])
def repair():
    if request.method == "POST":
        ip = get_client_ip()
        allowed, retry_after = rate_limiter.is_allowed(f"ticket_submit:{ip}", max_requests=10, window_seconds=600)
        if not allowed:
            flash(f"ส่งคำขอถี่เกินไป กรุณารออีก {retry_after} วินาทีแล้วลองใหม่อีกครั้ง", "error")
            return redirect(url_for("public.repair")), 429

        ok, result = create_ticket(request.form, actor="public", ip_address=ip)
        if not ok:
            flash(str(result), "error")
            return redirect(url_for("public.repair"))

        ticket = result  # type: ignore[assignment]
        synced, final_ticket_no = sync_ticket_to_sheets(current_app._get_current_object(), ticket, action="create")
        if synced:
            flash(f"ส่งคำขอแจ้งซ่อมและบันทึกลง Google Sheets เรียบร้อยแล้ว เลขที่งาน: {final_ticket_no}", "success")
        elif current_app.config.get("ENABLE_SHEETS_SYNC") and current_app.config.get("APPS_SCRIPT_URL"):
            flash(
                f"บันทึกใบงานในระบบแล้ว ({final_ticket_no}) แต่ยังไม่สามารถซิงค์เข้า Google Sheets ได้ — กรุณาตรวจสอบ Apps Script หรือกดส่งซิงค์ในหน้าแอดมิน",
                "warning",
            )
        else:
            flash(f"ส่งคำขอแจ้งซ่อมเรียบร้อยแล้ว เลขที่งานของคุณคือ {final_ticket_no}", "success")
        return redirect(url_for("public.repair", created=final_ticket_no))

    created_ticket_no = (request.args.get("created") or "").strip()
    return render_template(
        "public_home.html",
        priorities=PRIORITIES,
        created_ticket_no=created_ticket_no,
        asset_options=list_all_asset_options(),
    )


@public_bp.route("/track", methods=["GET"])
def track():
    query_no = (request.args.get("ticket_no") or "").strip()
    ticket = None
    logs = []
    searched = False

    if query_no:
        ip = get_client_ip()
        allowed, retry_after = rate_limiter.is_allowed(f"track:{ip}", max_requests=30, window_seconds=300)
        if not allowed:
            flash(f"ค้นหาถี่เกินไป กรุณารออีก {retry_after} วินาที", "error")
            return render_template("public_track.html", query_no=query_no, ticket=None, logs=[], searched=False), 429

        searched = True
        ticket = get_ticket_by_no(query_no)
        if ticket:
            ticket["masked_contact"] = mask_contact(ticket["contact"])
            logs = get_ticket_logs(ticket["ticket_no"])

    step_order = ["แจ้งซ่อม", "รอตรวจสอบ", "ดำเนินการ", "รอส่งมอบ", "สำเร็จ"]
    current_step_idx = -1
    if ticket:
        st = ticket["status"]
        if st in step_order:
            current_step_idx = step_order.index(st)
        elif st in ("ส่งซ่อม / เคลม", "รอผู้แจ้งดำเนินการ"):
            current_step_idx = 2  # Active in-progress branch

    return render_template(
        "public_track.html",
        query_no=query_no,
        ticket=ticket,
        logs=logs,
        searched=searched,
        step_order=step_order,
        current_step_idx=current_step_idx,
    )


@public_bp.route("/login", methods=["GET", "POST"])
def login():
    if session.get("user_id"):
        return redirect(url_for("admin.dashboard"))

    next_url = request.args.get("next") or request.form.get("next") or ""

    if request.method == "POST":
        ip = get_client_ip()
        rate_key = f"login_fail:{ip}"
        allowed, retry_after = rate_limiter.check_count(rate_key, max_requests=5, window_seconds=300)
        if not allowed:
            flash(f"เข้าสู่ระบบผิดพลาดหลายครั้งเกินไป กรุณารออีก {retry_after} วินาที", "error")
            return render_template("public_login.html", next_url=next_url), 429

        username = (request.form.get("username") or "").strip()[:60]
        password = (request.form.get("password") or "")[:120]
        if not username or not password:
            flash("กรุณากรอกชื่อผู้ใช้และรหัสผ่าน", "error")
            return render_template("public_login.html", next_url=next_url)

        user = authenticate_user(username, password)
        if user:
            rate_limiter.reset(rate_key)
            # Prevent session fixation by clearing before assigning authenticated state
            session.clear()
            session.permanent = True
            session["user_id"] = user["id"]
            session["auth_source"] = "local"
            session["username"] = user["username"]
            session["display_name"] = user["display_name"]
            session["user_role"] = user["role"]
            session["must_change_password"] = bool(user["must_change_password"])

            db = get_db()
            log_activity(user["username"], "เข้าสู่ระบบ", "auth", user["username"], f"บทบาท: {user['role']}", ip, db)
            db.commit()

            if user["must_change_password"]:
                flash("กรุณาเปลี่ยนรหัสผ่านชั่วคราวเป็นรหัสผ่านใหม่เพื่อความปลอดภัย", "warning")
                return redirect(url_for("admin.account"))

            if is_safe_redirect_url(next_url):
                return redirect(next_url)
            return redirect(url_for("admin.dashboard"))

        # Never fall through to 03_user auto-registration for existing local staff accounts
        if local_username_exists(username):
            rate_limiter.record_only(rate_key, window_seconds=300)
            flash("ชื่อผู้ใช้หรือรหัสผ่านไม่ถูกต้อง", "error")
            return render_template("public_login.html", next_url=next_url)

        ok_sheet, sheet_res, is_new_user = authenticate_sheet_user(
            current_app._get_current_object(), username, password
        )
        if ok_sheet:
            sheet_user = sheet_res  # type: ignore[assignment]
            rate_limiter.reset(rate_key)
            session.clear()
            session.permanent = True
            session["user_id"] = f"sheet:{sheet_user['username'].lower()}"
            session["auth_source"] = "sheet"
            session["username"] = sheet_user["username"]
            session["display_name"] = sheet_user["display_name"]
            session["user_role"] = sheet_user["role"]
            session["must_change_password"] = False

            db = get_db()
            action_label = "สมัครและเข้าสู่ระบบ (03_user)" if is_new_user else "เข้าสู่ระบบ (03_user)"
            log_activity(
                sheet_user["username"],
                action_label,
                "auth",
                sheet_user["username"],
                f"บทบาท: {sheet_user['role']}",
                ip,
                db,
            )
            db.commit()

            if is_new_user:
                flash(f"ยินดีต้อนรับ {sheet_user['display_name']}! บันทึกบัญชีผู้ใช้ลงระบบเรียบร้อยแล้ว", "success")

            if sheet_user["role"] in ("admin", "technician") and is_safe_redirect_url(next_url):
                return redirect(next_url)
            return redirect(url_for("admin.dashboard"))

        rate_limiter.record_only(rate_key, window_seconds=300)
        flash(str(sheet_res), "error")

    return render_template("public_login.html", next_url=next_url)


@public_bp.route("/logout", methods=["POST"])
def logout():
    actor = session.get("username")
    if actor:
        db = get_db()
        log_activity(actor, "ออกจากระบบ", "auth", actor, "", get_client_ip(), db)
        db.commit()
    session.clear()
    flash("ออกจากระบบเรียบร้อยแล้ว", "success")
    return redirect(url_for("public.login"))
