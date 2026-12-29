from datetime import datetime
from flask import Blueprint, Response, abort, current_app, flash, redirect, render_template, request, session, url_for
from config import ASSET_CATEGORIES, ASSET_STATUSES, PM_FREQUENCIES, PRIORITIES, STATUSES, USER_ROLES
from security import admin_role_required, get_client_ip, is_safe_redirect_url, login_required, staff_required
from services.asset_service import (
    create_asset,
    delete_asset,
    get_asset_detail,
    list_all_asset_options,
    list_assets,
    update_asset,
)
from services.pm_service import (
    complete_pm,
    count_overdue_pm,
    create_pm,
    delete_pm,
    get_pm_calendar_data,
    update_pm,
)
from services.report_service import (
    REPORT_CATALOG,
    build_report,
    export_csv_bytes,
    export_tickets_csv_bytes,
)
from services.sheets_sync import is_sheets_configured, pull_from_sheets, push_unsynced_tickets, sync_ticket_to_sheets
from services.ticket_service import (
    count_open_tickets,
    create_ticket,
    delete_ticket,
    get_dashboard_data,
    list_tickets,
    update_ticket,
)
from services.user_service import (
    admin_reset_password,
    change_own_password,
    create_user,
    list_technician_names,
    list_users,
    toggle_user_active,
    update_user_role,
)

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


def _actor() -> str:
    return session.get("username") or "admin"


def _safe_return(default_url: str) -> str:
    target = (request.form.get("return_to") or "").strip()
    return target if is_safe_redirect_url(target) else default_url


@admin_bp.context_processor
def inject_admin_globals():
    if not session.get("user_id"):
        return {}
    is_staff = session.get("user_role") in ("admin", "technician")
    return {
        "is_staff": is_staff,
        "nav_open_tickets": count_open_tickets() if is_staff else 0,
        "nav_overdue_pm": count_overdue_pm() if is_staff else 0,
        "sheets_configured": is_sheets_configured(current_app),
        "STATUSES": STATUSES,
        "PRIORITIES": PRIORITIES,
        "ASSET_STATUSES": ASSET_STATUSES,
        "ASSET_CATEGORIES": ASSET_CATEGORIES,
        "PM_FREQUENCIES": PM_FREQUENCIES,
        "USER_ROLES": USER_ROLES,
    }


@admin_bp.route("")
@admin_bp.route("/")
@login_required
def dashboard():
    data = get_dashboard_data()
    pm_cal = get_pm_calendar_data()
    return render_template(
        "admin_dashboard.html",
        active_nav="dashboard",
        data=data,
        overdue_pms=pm_cal["global_overdue"],
        chart_payload={
            "status": data["counts"],
            "devices": data["device_stats"],
            "monthly": data["monthly_trend"],
        },
    )


# ==================== Tickets ====================

@admin_bp.route("/tickets")
@staff_required
def tickets():
    search = request.args.get("q", "").strip()
    status = request.args.get("status", "").strip()
    priority = request.args.get("priority", "").strip()
    technician = request.args.get("technician", "").strip()
    date_from = request.args.get("date_from", "").strip()
    date_to = request.args.get("date_to", "").strip()
    try:
        page = max(1, int(request.args.get("page", "1")))
    except ValueError:
        page = 1

    result = list_tickets(
        search=search,
        status=status,
        priority=priority,
        technician=technician,
        date_from=date_from,
        date_to=date_to,
        page=page,
        per_page=current_app.config["TICKETS_PER_PAGE"],
    )
    return render_template(
        "admin_tickets.html",
        active_nav="tickets",
        result=result,
        filters={
            "q": search,
            "status": status,
            "priority": priority,
            "technician": technician,
            "date_from": date_from,
            "date_to": date_to,
        },
        technicians=list_technician_names(),
        asset_options=list_all_asset_options(),
    )


@admin_bp.route("/tickets/create", methods=["POST"])
@staff_required
def create_ticket_route():
    ok, res = create_ticket(request.form, actor=_actor(), ip_address=get_client_ip())
    if ok:
        ticket = res  # type: ignore[assignment]
        synced, final_ticket_no = sync_ticket_to_sheets(current_app._get_current_object(), ticket, action="create")
        suffix = " (ซิงค์ Google Sheets แล้ว)" if synced else ""
        flash(f"สร้างใบงานซ่อม {final_ticket_no} เรียบร้อยแล้ว{suffix}", "success")
    else:
        flash(str(res), "error")
    return redirect(url_for("admin.tickets"))


@admin_bp.route("/tickets/update", methods=["POST"])
@staff_required
def update_ticket_route():
    ok, res = update_ticket(
        ticket_no=request.form.get("ticketNo", ""),
        status=request.form.get("status", ""),
        technician=request.form.get("technician", ""),
        note=request.form.get("note", ""),
        raw_cost=request.form.get("repairCost", "0"),
        actor=_actor(),
        ip_address=get_client_ip(),
    )
    if ok:
        ticket = res  # type: ignore[assignment]
        synced, final_ticket_no = sync_ticket_to_sheets(current_app._get_current_object(), ticket, action="update")
        suffix = " และอัปเดต Google Sheets แล้ว" if synced else ""
        flash(f"อัปเดตงานซ่อม {final_ticket_no} เรียบร้อยแล้ว{suffix}", "success")
    else:
        flash(str(res), "error")
    return redirect(_safe_return(url_for("admin.tickets")))


@admin_bp.route("/tickets/<ticket_no>/delete", methods=["POST"])
@admin_role_required
def delete_ticket_route(ticket_no: str):
    ok, msg = delete_ticket(ticket_no, actor=_actor(), ip_address=get_client_ip())
    flash(msg, "success" if ok else "error")
    return redirect(url_for("admin.tickets"))


@admin_bp.route("/tickets/export")
@staff_required
def export_tickets_csv():
    result = list_tickets(
        search=request.args.get("q", ""),
        status=request.args.get("status", ""),
        priority=request.args.get("priority", ""),
        technician=request.args.get("technician", ""),
        date_from=request.args.get("date_from", ""),
        date_to=request.args.get("date_to", ""),
        page=1,
        per_page=10000,
    )
    csv_bytes = export_tickets_csv_bytes(result["rows"])
    filename = f"it_tickets_{datetime.now().strftime('%Y%m%d_%H%M')}.csv"
    return Response(
        csv_bytes,
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


# ==================== Google Sheets Sync ====================

@admin_bp.route("/sync/pull", methods=["POST"])
@staff_required
def sync_pull():
    ok, msg = pull_from_sheets(current_app._get_current_object(), actor=_actor(), ip_address=get_client_ip())
    flash(msg, "success" if ok else "error")
    return redirect(url_for("admin.tickets"))


@admin_bp.route("/sync/push", methods=["POST"])
@staff_required
def sync_push():
    ok, msg = push_unsynced_tickets(current_app._get_current_object(), actor=_actor(), ip_address=get_client_ip())
    flash(msg, "success" if ok else "error")
    return redirect(url_for("admin.tickets"))


# ==================== Preventive Maintenance (PM) ====================

@admin_bp.route("/maintenance")
@staff_required
def maintenance():
    try:
        year = int(request.args.get("year")) if request.args.get("year") else None
        month = int(request.args.get("month")) if request.args.get("month") else None
    except ValueError:
        year = month = None
    status_filter = request.args.get("status", "").strip()
    view_mode = request.args.get("view", "calendar").strip()
    if view_mode not in ("calendar", "list"):
        view_mode = "calendar"

    cal_data = get_pm_calendar_data(year=year, month=month, status_filter=status_filter)
    return render_template(
        "admin_maintenance.html",
        active_nav="maintenance",
        cal=cal_data,
        status_filter=status_filter,
        view_mode=view_mode,
        technicians=list_technician_names(),
        asset_options=list_all_asset_options(),
    )


@admin_bp.route("/maintenance/create", methods=["POST"])
@staff_required
def create_pm_route():
    ok, msg = create_pm(request.form, actor=_actor(), ip_address=get_client_ip())
    flash(msg, "success" if ok else "error")
    return redirect(_safe_return(url_for("admin.maintenance")))


@admin_bp.route("/maintenance/<int:pm_id>/update", methods=["POST"])
@staff_required
def update_pm_route(pm_id: int):
    ok, msg = update_pm(pm_id, request.form, actor=_actor(), ip_address=get_client_ip())
    flash(msg, "success" if ok else "error")
    return redirect(_safe_return(url_for("admin.maintenance")))


@admin_bp.route("/maintenance/<int:pm_id>/complete", methods=["POST"])
@staff_required
def complete_pm_route(pm_id: int):
    create_next = request.form.get("create_next") == "1"
    ok, msg = complete_pm(
        pm_id=pm_id,
        checklist_note=request.form.get("checklist_note", ""),
        raw_cost=request.form.get("cost", "0"),
        create_next=create_next,
        actor=_actor(),
        ip_address=get_client_ip(),
    )
    flash(msg, "success" if ok else "error")
    return redirect(_safe_return(url_for("admin.maintenance")))


@admin_bp.route("/maintenance/<int:pm_id>/delete", methods=["POST"])
@staff_required
def delete_pm_route(pm_id: int):
    ok, msg = delete_pm(pm_id, actor=_actor(), ip_address=get_client_ip())
    flash(msg, "success" if ok else "error")
    return redirect(_safe_return(url_for("admin.maintenance")))


# ==================== Assets ====================

@admin_bp.route("/assets")
@staff_required
def assets():
    search = request.args.get("q", "").strip()
    department = request.args.get("department", "").strip()
    status = request.args.get("status", "").strip()
    category = request.args.get("category", "").strip()
    try:
        page = max(1, int(request.args.get("page", "1")))
    except ValueError:
        page = 1

    result = list_assets(
        search=search,
        department=department,
        status=status,
        category=category,
        page=page,
        per_page=current_app.config["ASSETS_PER_PAGE"],
    )
    return render_template(
        "admin_assets.html",
        active_nav="assets",
        result=result,
        filters={"q": search, "department": department, "status": status, "category": category},
    )


@admin_bp.route("/assets/<int:asset_id>")
@staff_required
def asset_detail(asset_id: int):
    detail = get_asset_detail(asset_id)
    if not detail:
        abort(404)
    return render_template(
        "admin_asset_detail.html",
        active_nav="assets",
        detail=detail,
        technicians=list_technician_names(),
    )


@admin_bp.route("/assets/create", methods=["POST"])
@staff_required
def create_asset_route():
    ok, msg = create_asset(request.form, actor=_actor(), ip_address=get_client_ip())
    flash(msg, "success" if ok else "error")
    return redirect(url_for("admin.assets"))


@admin_bp.route("/assets/<int:asset_id>/update", methods=["POST"])
@staff_required
def update_asset_route(asset_id: int):
    ok, msg = update_asset(asset_id, request.form, actor=_actor(), ip_address=get_client_ip())
    flash(msg, "success" if ok else "error")
    return redirect(_safe_return(url_for("admin.asset_detail", asset_id=asset_id)))


@admin_bp.route("/assets/<int:asset_id>/delete", methods=["POST"])
@admin_role_required
def delete_asset_route(asset_id: int):
    ok, msg = delete_asset(asset_id, actor=_actor(), ip_address=get_client_ip())
    flash(msg, "success" if ok else "error")
    return redirect(url_for("admin.assets"))


# ==================== Reports ====================

@admin_bp.route("/reports")
@staff_required
def reports():
    report_type = request.args.get("type", "workload").strip()
    date_from = request.args.get("date_from", "").strip()
    date_to = request.args.get("date_to", "").strip()
    report = build_report(report_type, date_from=date_from, date_to=date_to)
    return render_template(
        "admin_reports.html",
        active_nav="reports",
        catalog=REPORT_CATALOG,
        report=report,
        date_from=date_from,
        date_to=date_to,
        printed_at=datetime.now().strftime("%Y-%m-%d %H:%M"),
    )


@admin_bp.route("/reports/export")
@staff_required
def export_report_csv():
    report_type = request.args.get("type", "workload").strip()
    date_from = request.args.get("date_from", "").strip()
    date_to = request.args.get("date_to", "").strip()
    report = build_report(report_type, date_from=date_from, date_to=date_to)
    csv_bytes = export_csv_bytes(report["headers"], report["csv_rows"])
    filename = f"report_{report['key']}_{datetime.now().strftime('%Y%m%d_%H%M')}.csv"
    return Response(
        csv_bytes,
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


# ==================== Users & Account ====================

@admin_bp.route("/users")
@admin_role_required
def users():
    return render_template("admin_users.html", active_nav="users", user_list=list_users())


@admin_bp.route("/users/create", methods=["POST"])
@admin_role_required
def create_user_route():
    ok, msg = create_user(
        username=request.form.get("username", ""),
        display_name=request.form.get("display_name", ""),
        password=request.form.get("password", ""),
        role=request.form.get("role", "technician"),
        actor=_actor(),
        ip_address=get_client_ip(),
    )
    flash(msg, "success" if ok else "error")
    return redirect(url_for("admin.users"))


@admin_bp.route("/users/<int:user_id>/toggle", methods=["POST"])
@admin_role_required
def toggle_user_route(user_id: int):
    ok, msg = toggle_user_active(user_id, session["user_id"], actor=_actor(), ip_address=get_client_ip())
    flash(msg, "success" if ok else "error")
    return redirect(url_for("admin.users"))


@admin_bp.route("/users/<int:user_id>/role", methods=["POST"])
@admin_role_required
def update_user_role_route(user_id: int):
    ok, msg = update_user_role(
        user_id,
        request.form.get("role", "technician"),
        session["user_id"],
        actor=_actor(),
        ip_address=get_client_ip(),
    )
    flash(msg, "success" if ok else "error")
    return redirect(url_for("admin.users"))


@admin_bp.route("/users/<int:user_id>/reset-password", methods=["POST"])
@admin_role_required
def reset_user_password_route(user_id: int):
    ok, msg = admin_reset_password(
        user_id,
        request.form.get("new_password", ""),
        actor=_actor(),
        ip_address=get_client_ip(),
    )
    flash(msg, "success" if ok else "error")
    return redirect(url_for("admin.users"))


@admin_bp.route("/account", methods=["GET", "POST"])
@staff_required
def account():
    if session.get("auth_source") != "local":
        flash("บัญชีที่ซิงค์จาก Google Sheets (03_user) สามารถจัดการรหัสผ่านได้โดยตรงในชีต", "info")
        return redirect(url_for("admin.dashboard"))
    if request.method == "POST":
        ok, msg = change_own_password(
            user_id=session["user_id"],
            current_password=request.form.get("current_password", ""),
            new_password=request.form.get("new_password", ""),
            confirm_password=request.form.get("confirm_password", ""),
            ip_address=get_client_ip(),
        )
        if ok:
            session["must_change_password"] = False
            flash(msg, "success")
            return redirect(url_for("admin.account"))
        flash(msg, "error")
    return render_template("admin_account.html", active_nav="account")
