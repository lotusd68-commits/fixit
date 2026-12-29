import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from app import create_app
from security import rate_limiter

BASE_DIR = Path(__file__).resolve().parent.parent


class ITRepairSystemTestCase(unittest.TestCase):
    def setUp(self):
        rate_limiter.clear_all()
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "test_it_repair.db"
        self.app = create_app(
            {
                "TESTING": True,
                "DEBUG": False,
                "DATABASE_PATH": self.db_path,
                "SECRET_KEY": "a" * 64,
                "ADMIN_USERNAME": "admin",
                "ADMIN_PASSWORD": "TestAdmin123!",
                "ADMIN_DISPLAY_NAME": "Admin Tester",
                "ENABLE_SHEETS_SYNC": False,
                "APPS_SCRIPT_URL": "https://script.google.com/macros/s/fake-id/exec",
                "API_SECRET": "super-secret-value-never-leak",
            }
        )
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmpdir.cleanup()
        rate_limiter.clear_all()

    def _get_csrf(self, path="/repair"):
        resp = self.client.get(path)
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
        self.assertIsNotNone(match, f"CSRF token not found on {path}")
        return match.group(1)

    def _login(self, username="admin", password="TestAdmin123!"):
        token = self._get_csrf("/login")
        return self.client.post(
            "/login",
            data={"csrf_token": token, "username": username, "password": password},
            follow_redirects=True,
        )

    # ==================== 1. Security Tests ====================

    def test_root_redirects_to_login_then_dashboard(self):
        # Unauthenticated visit to / goes straight to /login
        r_guest = self.client.get("/", follow_redirects=False)
        self.assertEqual(r_guest.status_code, 302)
        self.assertEqual(r_guest.headers["Location"], "/login")

        # After logging in, / goes straight to /admin/ (Dashboard)
        self._login()
        r_auth = self.client.get("/", follow_redirects=False)
        self.assertEqual(r_auth.status_code, 302)
        self.assertEqual(r_auth.headers["Location"], "/admin/")

    def test_security_headers_and_no_cache_on_admin(self):
        resp = self.client.get("/repair")
        self.assertIn("script-src 'self'", resp.headers.get("Content-Security-Policy", ""))
        self.assertNotIn("unsafe-inline", resp.headers.get("Content-Security-Policy", ""))
        self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(resp.headers.get("X-Frame-Options"), "DENY")

        login_resp = self.client.get("/login")
        self.assertIn("no-store", login_resp.headers.get("Cache-Control", ""))

    def test_csrf_required_on_all_posts(self):
        resp = self.client.post("/repair", data={"requesterName": "A", "device": "PC", "problem": "Broken"})
        self.assertEqual(resp.status_code, 403)

        resp = self.client.post("/login", data={"username": "admin", "password": "TestAdmin123!"})
        self.assertEqual(resp.status_code, 403)

        resp = self.client.post("/logout")
        self.assertEqual(resp.status_code, 403)

    def test_login_rate_limiting_and_open_redirect_protection(self):
        token = self._get_csrf("/login")
        for _ in range(5):
            r = self.client.post("/login", data={"csrf_token": token, "username": "admin", "password": "Wrong123"})
            self.assertEqual(r.status_code, 200)
        # 6th attempt blocked with 429
        r6 = self.client.post("/login", data={"csrf_token": token, "username": "admin", "password": "Wrong123"})
        self.assertEqual(r6.status_code, 429)

        # Reset limiter and verify external next= redirect is blocked
        rate_limiter.clear_all()
        r_ok = self.client.post(
            "/login",
            data={
                "csrf_token": token,
                "username": "admin",
                "password": "TestAdmin123!",
                "next": "https://evil.example/phish",
            },
            follow_redirects=False,
        )
        self.assertEqual(r_ok.status_code, 302)
        self.assertEqual(r_ok.headers["Location"], "/admin/")

    def test_logout_post_only(self):
        self._login()
        self.assertEqual(self.client.get("/logout").status_code, 405)
        token = self._get_csrf("/admin")
        resp = self.client.post("/logout", data={"csrf_token": token}, follow_redirects=False)
        self.assertEqual(resp.status_code, 302)
        # After logout, /admin must redirect to login
        admin_resp = self.client.get("/admin", follow_redirects=False)
        self.assertEqual(admin_resp.status_code, 302)
        self.assertIn("/login", admin_resp.headers["Location"])

    def test_xss_escaping_and_csv_formula_sanitization(self):
        token = self._get_csrf("/repair")
        xss_name = "O'Reilly <script>alert(1)</script>"
        formula_problem = "=HYPERLINK(\"http://evil.com\",\"Click\")"
        r = self.client.post(
            "/repair",
            data={
                "csrf_token": token,
                "requesterName": xss_name,
                "contact": "0812345678",
                "department": "IT",
                "device": "PC'); alert('xss'); //",
                "assetId": "PC-XSS-01",
                "location": "Room 101",
                "priority": "เร่งด่วนมาก",
                "problem": formula_problem,
            },
            follow_redirects=True,
        )
        self.assertEqual(r.status_code, 200)

        self._login()
        tickets_html = self.client.get("/admin/tickets").get_data(as_text=True)
        self.assertNotIn("<script>alert(1)</script>", tickets_html)
        self.assertNotIn("onclick=", tickets_html.lower())

        csv_resp = self.client.get("/admin/tickets/export")
        self.assertEqual(csv_resp.status_code, 200)
        csv_text = csv_resp.data.decode("utf-8-sig")
        self.assertIn("'=HYPERLINK", csv_text)

    def test_template_static_security_hygiene(self):
        template_dir = BASE_DIR / "templates"
        for html_file in template_dir.rglob("*.html"):
            content = html_file.read_text(encoding="utf-8")
            self.assertNotRegex(content, r"\bon[a-z]+\s*=", f"Inline JS event found in {html_file}")
            self.assertNotRegex(content, r'\sstyle="', f"Inline style attribute found in {html_file}")
            # Every <script> tag must either have src= or type="application/json"
            for tag in re.findall(r"<script[^>]*>", content, flags=re.IGNORECASE):
                self.assertTrue(
                    "src=" in tag.lower() or 'type="application/json"' in tag.lower(),
                    f"Inline executable <script> found in {html_file}: {tag}",
                )
            # Every POST form must contain csrf_token
            for form_body in re.findall(r'<form[^>]*method="post"[^>]*>.*?</form>', content, flags=re.IGNORECASE | re.DOTALL):
                self.assertIn("csrf_token", form_body, f"POST form missing csrf_token in {html_file}")

    # ==================== 2. End-to-End Feature Tests ====================

    def test_ticket_lifecycle_tracking_and_asset_deduplication(self):
        token = self._get_csrf("/repair")
        # Create 3 tickets for the same asset_code PC-01
        ticket_nos = []
        for idx in range(3):
            resp = self.client.post(
                "/repair",
                data={
                    "csrf_token": token,
                    "requesterName": f"สมชาย {idx}",
                    "contact": "0891234567",
                    "department": "บัญชี",
                    "device": "Dell OptiPlex",
                    "assetId": "PC-01",
                    "location": "ชั้น 2",
                    "priority": "เร่งด่วน" if idx == 0 else "ปกติ",
                    "problem": f"เปิดไม่ติด ครั้งที่ {idx + 1}",
                },
                follow_redirects=True,
            )
            self.assertEqual(resp.status_code, 200)
            body = resp.get_data(as_text=True)
            m = re.search(r"IT-\d{6}-\d{4}", body)
            self.assertIsNotNone(m)
            ticket_nos.append(m.group(0))

        # Public tracking should work and mask contact
        track_resp = self.client.get(f"/track?ticket_no={ticket_nos[0]}")
        track_html = track_resp.get_data(as_text=True)
        self.assertEqual(track_resp.status_code, 200)
        self.assertIn(ticket_nos[0], track_html)
        self.assertIn("089****67", track_html)
        self.assertNotIn("0891234567", track_html)

        # Login as admin and verify asset registry deduplicated PC-01 to 1 row
        self._login()
        assets_html = self.client.get("/admin/assets").get_data(as_text=True)
        self.assertEqual(assets_html.count(">PC-01<"), 1)

        # Update first ticket: send for repair -> then complete with cost & note
        admin_csrf = self._get_csrf("/admin/tickets")
        self.client.post(
            "/admin/tickets/update",
            data={
                "csrf_token": admin_csrf,
                "ticketNo": ticket_nos[0],
                "status": "ส่งซ่อม / เคลม",
                "technician": "ช่างเอ",
                "repairCost": "1500.50",
                "note": "เปลี่ยน Power Supply ใหม่",
            },
            follow_redirects=True,
        )
        # Asset status should reflect กำลังส่งซ่อม
        detail_html = self.client.get("/admin/assets/1").get_data(as_text=True)
        self.assertIn("กำลังส่งซ่อม", detail_html)
        self.assertIn("เปลี่ยน Power Supply ใหม่", detail_html)
        self.assertIn("1,500.50", detail_html)

        # Complete the ticket -> asset returns to ใช้งานปกติ
        self.client.post(
            "/admin/tickets/update",
            data={
                "csrf_token": admin_csrf,
                "ticketNo": ticket_nos[0],
                "status": "สำเร็จ",
                "technician": "ช่างเอ",
                "repairCost": "1500.50",
                "note": "เปลี่ยน Power Supply และทดสอบเรียบร้อย",
            },
            follow_redirects=True,
        )
        detail_html2 = self.client.get("/admin/assets/1").get_data(as_text=True)
        self.assertIn("ใช้งานปกติ", detail_html2)

        # Dashboard renders all 8 statuses and chart data
        dash_html = self.client.get("/admin").get_data(as_text=True)
        for st in ["แจ้งซ่อม", "รอตรวจสอบ", "ดำเนินการ", "ส่งซ่อม / เคลม", "รอผู้แจ้งดำเนินการ", "รอส่งมอบ", "สำเร็จ", "ยกเลิก"]:
            self.assertIn(st, dash_html)
        self.assertIn("dashboardChartData", dash_html)

    def test_pm_calendar_overdue_and_recurring_completion(self):
        self._login()
        csrf = self._get_csrf("/admin/maintenance")

        # Create an overdue monthly PM linked to an asset
        self.client.post(
            "/admin/assets/create",
            data={"csrf_token": csrf, "asset_code": "SVR-01", "name": "Main Server", "category": "เซิร์ฟเวอร์ / UPS"},
            follow_redirects=True,
        )
        resp = self.client.post(
            "/admin/maintenance/create",
            data={
                "csrf_token": csrf,
                "title": "ตรวจเช็คเซิร์ฟเวอร์ประจำเดือน",
                "scheduled_date": "2025-01-15",
                "frequency": "รายเดือน",
                "asset_code": "SVR-01",
                "technician": "ช่างบี",
                "cost": "300",
                "checklist_note": "เช็ค RAID และ Backup",
            },
            follow_redirects=True,
        )
        self.assertEqual(resp.status_code, 200)

        # Viewing 2025-01 calendar should show overdue status
        cal_html = self.client.get("/admin/maintenance?year=2025&month=1").get_data(as_text=True)
        self.assertIn("ตรวจเช็คเซิร์ฟเวอร์ประจำเดือน", cal_html)
        self.assertIn("เกินกำหนด", cal_html)

        # Complete with auto-generate next month -> creates 2025-02-15
        comp_resp = self.client.post(
            "/admin/maintenance/1/complete",
            data={"csrf_token": csrf, "cost": "450", "checklist_note": "ปกติทุกจุด", "create_next": "1"},
            follow_redirects=True,
        )
        self.assertEqual(comp_resp.status_code, 200)
        self.assertIn("2025-02-15", comp_resp.get_data(as_text=True))

        feb_html = self.client.get("/admin/maintenance?year=2025&month=2&view=list").get_data(as_text=True)
        self.assertIn("2025-02-15", feb_html)

        # Asset detail PM & Cost tabs should display the PM record & 450.00 cost
        asset_html = self.client.get("/admin/assets/1").get_data(as_text=True)
        self.assertIn("ตรวจเช็คเซิร์ฟเวอร์ประจำเดือน", asset_html)
        self.assertIn("450.00", asset_html)

    def test_all_eight_reports_and_csv_exports(self):
        self._login()
        csrf = self._get_csrf("/admin/tickets")
        self.client.post(
            "/admin/tickets/create",
            data={
                "csrf_token": csrf,
                "requesterName": "วิชัย",
                "device": "Printer HP",
                "assetId": "PRN-01",
                "priority": "เร่งด่วน",
                "problem": "กระดาษติด",
            },
            follow_redirects=True,
        )
        for report_type in ["workload", "pm", "assets", "summary", "priority", "devices", "costs", "logs"]:
            r_html = self.client.get(f"/admin/reports?type={report_type}")
            self.assertEqual(r_html.status_code, 200, f"Report page failed for {report_type}")
            r_csv = self.client.get(f"/admin/reports/export?type={report_type}")
            self.assertEqual(r_csv.status_code, 200, f"Report CSV failed for {report_type}")
            self.assertTrue(r_csv.data.startswith(b"\xef\xbb\xbf"), f"Missing UTF-8 BOM for {report_type}")

    def test_role_based_access_and_password_change(self):
        self._login()
        csrf = self._get_csrf("/admin/users")
        # Create technician account
        r = self.client.post(
            "/admin/users/create",
            data={
                "csrf_token": csrf,
                "username": "tech01",
                "display_name": "ช่างหนึ่ง",
                "role": "technician",
                "password": "TechPass123",
            },
            follow_redirects=True,
        )
        self.assertIn("tech01", r.get_data(as_text=True))

        # Logout admin, login as tech01
        self.client.post("/logout", data={"csrf_token": csrf})
        self._login("tech01", "TechPass123")

        # Tech can access dashboard & tickets
        self.assertEqual(self.client.get("/admin").status_code, 200)
        self.assertEqual(self.client.get("/admin/tickets").status_code, 200)

        # Tech cannot access /admin/users
        users_resp = self.client.get("/admin/users", follow_redirects=False)
        self.assertEqual(users_resp.status_code, 302)

        # Tech changes own password
        acc_csrf = self._get_csrf("/admin/account")
        pw_resp = self.client.post(
            "/admin/account",
            data={
                "csrf_token": acc_csrf,
                "current_password": "TechPass123",
                "new_password": "NewTechPass456",
                "confirm_password": "NewTechPass456",
            },
            follow_redirects=True,
        )
        self.assertIn("เปลี่ยนรหัสผ่านเรียบร้อยแล้ว", pw_resp.get_data(as_text=True))

    @patch("services.sheets_sync.requests.get")
    def test_sheets_sync_pull_and_safe_error_handling(self, mock_get):
        self._login()
        csrf = self._get_csrf("/admin/tickets")

        # Success import
        fake_resp = MagicMock()
        fake_resp.raise_for_status.return_value = None
        fake_resp.json.return_value = {
            "success": True,
            "tickets": [
                {
                    "ticketNo": "SHEET-001",
                    "requesterName": "ผู้แจ้งจากชีต",
                    "device": "Notebook Lenovo",
                    "assetId": "NB-99",
                    "problem": "แบตเสื่อม",
                    "priority": "ปกติ",
                    "status": "Received",
                    "technician": "ช่างซี",
                }
            ],
        }
        mock_get.return_value = fake_resp

        r = self.client.post("/admin/sync/pull", data={"csrf_token": csrf}, follow_redirects=True)
        html = r.get_data(as_text=True)
        self.assertIn("SHEET-001", html)
        self.assertIn("แจ้งซ่อม", html)  # "Received" normalized to "แจ้งซ่อม"

        # Simulate network error -> must NEVER leak APPS_SCRIPT_URL or API_SECRET
        mock_get.side_effect = RuntimeError("Connection failed to https://script.google.com?secret=super-secret-value-never-leak")
        r_err = self.client.post("/admin/sync/pull", data={"csrf_token": csrf}, follow_redirects=True)
        err_html = r_err.get_data(as_text=True)
        self.assertNotIn("super-secret-value-never-leak", err_html)
        self.assertNotIn("script.google.com", err_html)
        self.assertIn("ไม่สามารถเชื่อมต่อ Google Sheets ได้", err_html)

    @patch("services.sheets_sync.requests.post")
    def test_auto_sync_create_adopts_sheet_ticket_no(self, mock_post):
        self.app.config["ENABLE_SHEETS_SYNC"] = True
        fake_resp = MagicMock()
        fake_resp.raise_for_status.return_value = None
        fake_resp.json.return_value = {"success": True, "ticketNo": "GS-2026-0099"}
        mock_post.return_value = fake_resp

        token = self._get_csrf("/repair")
        r = self.client.post(
            "/repair",
            data={
                "csrf_token": token,
                "requesterName": "ผู้ทดสอบซิงค์",
                "device": "Laptop",
                "problem": "จอไม่ติด",
                "priority": "เร่งด่วน",
            },
            follow_redirects=True,
        )
        self.assertEqual(r.status_code, 200)
        self.assertIn("GS-2026-0099", r.get_data(as_text=True))
        self.assertTrue(mock_post.called)
        # Verify Thai priority 'เร่งด่วน' maps to Google Sheets colored chip value 'Urgent'
        sent_payload = mock_post.call_args.kwargs["json"]
        self.assertEqual(sent_payload["priority"], "Urgent")

        # Also test 'เร่งด่วนมาก' -> 'Critical'
        r2 = self.client.post(
            "/repair",
            data={
                "csrf_token": token,
                "requesterName": "ผู้ทดสอบด่วนมาก",
                "device": "Server",
                "problem": "ระบบล่ม",
                "priority": "เร่งด่วนมาก",
            },
            follow_redirects=True,
        )
        self.assertEqual(r2.status_code, 200)
        sent_payload2 = mock_post.call_args.kwargs["json"]
        self.assertEqual(sent_payload2["priority"], "Critical")

        # Public tracking should immediately find the Google Sheets ticket number
        track = self.client.get("/track?ticket_no=GS-2026-0099")
        self.assertIn("ผู้ทดสอบซิงค์", track.get_data(as_text=True))

    def test_static_assets_and_error_pages_and_asset_rename_sync(self):
        for asset_url in ["/static/css/app.css", "/static/js/app.js", "/static/js/charts.js"]:
            with self.client.get(asset_url) as r:
                self.assertEqual(r.status_code, 200, f"Static asset missing: {asset_url}")

        self.assertEqual(self.client.get("/non-existent-page-404").status_code, 404)

        self._login()
        csrf = self._get_csrf("/admin/assets")
        self.client.post(
            "/admin/assets/create",
            data={"csrf_token": csrf, "asset_code": "OLD-01", "name": "Workstation 1", "department": "HR"},
            follow_redirects=True,
        )
        self.client.post(
            "/admin/tickets/create",
            data={"csrf_token": csrf, "requesterName": "นภา", "device": "Workstation 1", "assetId": "OLD-01", "problem": "จอฟ้า"},
            follow_redirects=True,
        )
        # Rename OLD-01 -> NEW-01 and confirm linked ticket stays visible in Asset Detail
        self.client.post(
            "/admin/assets/1/update",
            data={
                "csrf_token": csrf,
                "asset_code": "NEW-01",
                "name": "Workstation 1 Pro",
                "category": "คอมพิวเตอร์ตั้งโต๊ะ",
                "status": "ใช้งานปกติ",
            },
            follow_redirects=True,
        )
        detail = self.client.get("/admin/assets/1").get_data(as_text=True)
        self.assertIn("NEW-01", detail)
        self.assertIn("จอฟ้า", detail)

    @patch("services.sheets_sync.requests.get")
    def test_vercel_cold_start_hydration_and_entrypoint(self, mock_get):
        import app as root_entry
        self.assertIsNotNone(root_entry.app)

        fake_resp = MagicMock()
        fake_resp.raise_for_status.return_value = None
        fake_resp.json.return_value = {
            "success": True,
            "tickets": [
                {
                    "ticketNo": "VERCEL-001",
                    "requesterName": "ผู้ใช้บน Vercel",
                    "device": "MacBook",
                    "priority": "Critical",
                    "status": "Received",
                    "dateReported": "29/12/2026 14:00",
                }
            ],
        }
        mock_get.return_value = fake_resp

        self.app.config["IS_VERCEL"] = True
        self.app.config["ENABLE_SHEETS_SYNC"] = True
        r = self.client.get("/track?ticket_no=VERCEL-001")
        self.assertEqual(r.status_code, 200)
        html = r.get_data(as_text=True)
        self.assertIn("ผู้ใช้บน Vercel", html)
        self.assertIn("เร่งด่วนมาก", html)

        # Simulate ephemeral /tmp DB wiped between build & runtime -> must self-heal cleanly (no 500!)
        if self.db_path.exists():
            self.db_path.unlink()
        r_home = self.client.get("/repair")
        self.assertEqual(r_home.status_code, 200)
        self.assertIn("แจ้งซ่อมอุปกรณ์ไอที", r_home.get_data(as_text=True))
        # Admin login must still work right after /tmp DB wipe
        login_resp = self._login("admin", "TestAdmin123!")
        self.assertEqual(login_resp.status_code, 200)
        self.assertIn("ภาพรวมระบบแจ้งซ่อม", login_resp.get_data(as_text=True))

    @patch("services.sheets_sync.requests.post")
    def test_sheet_03_user_login_and_dashboard_only_rbac(self, mock_post):
        self.app.config["ENABLE_SHEETS_SYNC"] = True

        # 1) New general user registers/logs in via 03_user Apps Script
        new_user_resp = MagicMock()
        new_user_resp.raise_for_status.return_value = None
        new_user_resp.json.return_value = {
            "success": True,
            "isNewUser": True,
            "user": {"username": "somchai", "name": "somchai", "role": "user"},
        }
        mock_post.return_value = new_user_resp

        token = self._get_csrf("/login")
        r = self.client.post(
            "/login",
            data={"csrf_token": token, "username": "somchai", "password": "mypassword1"},
            follow_redirects=True,
        )
        self.assertEqual(r.status_code, 200)
        sent = mock_post.call_args.kwargs["json"]
        self.assertEqual(sent["action"], "login")
        self.assertEqual(sent["username"], "somchai")
        self.assertEqual(sent["password"], "mypassword1")

        dash_html = r.get_data(as_text=True)
        self.assertIn("ภาพรวมระบบแจ้งซ่อม", dash_html)
        self.assertIn("somchai", dash_html)
        # Regular user must NOT see admin nav tabs or internal System Log
        self.assertNotIn("/admin/tickets", dash_html)
        self.assertNotIn("/admin/maintenance", dash_html)
        self.assertNotIn("/admin/assets", dash_html)
        self.assertNotIn("/admin/reports", dash_html)
        self.assertNotIn("/admin/users", dash_html)
        self.assertNotIn("กิจกรรมล่าสุดในระบบ", dash_html)

        # Direct access to all admin-only routes must be blocked for role='user'
        for restricted in [
            "/admin/tickets",
            "/admin/maintenance",
            "/admin/assets",
            "/admin/reports",
            "/admin/users",
            "/admin/account",
        ]:
            blocked = self.client.get(restricted, follow_redirects=False)
            self.assertEqual(blocked.status_code, 302, f"Regular user should be blocked from {restricted}")
            self.assertEqual(blocked.headers["Location"], "/admin/")

        # Logout and verify wrong password for existing 03_user is rejected
        logout_token = self._get_csrf("/admin")
        self.client.post("/logout", data={"csrf_token": logout_token})

        bad_pw_resp = MagicMock()
        bad_pw_resp.raise_for_status.return_value = None
        bad_pw_resp.json.return_value = {
            "success": False,
            "message": "รหัสผ่านไม่ถูกต้อง (ชื่อผู้ใช้นี้มีในระบบแล้ว)",
        }
        mock_post.return_value = bad_pw_resp
        token2 = self._get_csrf("/login")
        r_bad = self.client.post(
            "/login",
            data={"csrf_token": token2, "username": "somchai", "password": "wrongpw"},
            follow_redirects=True,
        )
        self.assertIn("รหัสผ่านไม่ถูกต้อง", r_bad.get_data(as_text=True))

        # Verify wrong password for local 'admin' calls Apps Script ONLY with adminOnly=True and never creates a user
        mock_post.reset_mock()
        mock_post.return_value = bad_pw_resp
        r_admin_bad = self.client.post(
            "/login",
            data={"csrf_token": token2, "username": "admin", "password": "not-the-admin-password"},
            follow_redirects=True,
        )
        self.assertTrue(mock_post.called)
        self.assertTrue(mock_post.call_args.kwargs["json"].get("adminOnly"))
        self.assertIn("ชื่อผู้ใช้หรือรหัสผ่านไม่ถูกต้อง", r_admin_bad.get_data(as_text=True))

    @patch("services.sheets_sync.requests.get")
    @patch("services.sheets_sync.requests.post")
    def test_multi_admin_simultaneous_sessions_and_vercel_ip_isolation(self, mock_post, mock_get):
        mock_get.return_value = MagicMock(
            raise_for_status=MagicMock(return_value=None),
            json=MagicMock(return_value={"success": True, "tickets": []}),
        )
        # Create an app with extra admins configured via ADMIN_ACCOUNTS (persists across Vercel cold starts)
        extra_db = Path(self.tmpdir.name) / "multi_admin.db"
        app2 = create_app(
            {
                "TESTING": True,
                "IS_VERCEL": True,
                "DATABASE_PATH": extra_db,
                "SECRET_KEY": "b" * 64,
                "ADMIN_USERNAME": "admin",
                "ADMIN_PASSWORD": "AdminMain123!",
                "ADMIN_ACCOUNTS": "admin2:SecondAdmin123!:แอดมินคนที่ 2,admin3:ThirdAdmin123!:แอดมินคนที่ 3",
                "ENABLE_SHEETS_SYNC": True,
                "APPS_SCRIPT_URL": "https://script.google.com/macros/s/fake-id/exec",
                "API_SECRET": "fake-secret",
            }
        )
        # 3 separate clients (e.g., PC + Phone 1 + Phone 2) logged in as 3 different admins simultaneously
        c1 = app2.test_client()
        c2 = app2.test_client()
        c3 = app2.test_client()

        def login_client(cl, uname, pw, x_ip):
            g = cl.get("/login", headers={"X-Real-IP": x_ip})
            tok = re.search(r'name="csrf_token"\s+value="([^"]+)"', g.get_data(as_text=True)).group(1)
            return cl.post(
                "/login",
                data={"csrf_token": tok, "username": uname, "password": pw},
                headers={"X-Real-IP": x_ip},
                follow_redirects=True,
            )

        # Client 1: primary admin
        r1 = login_client(c1, "admin", "AdminMain123!", "203.0.113.1")
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(c1.get("/admin/users").status_code, 200)

        # Client 2: second env admin (admin2) simultaneously
        r2 = login_client(c2, "admin2", "SecondAdmin123!", "203.0.113.2")
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(c2.get("/admin/tickets").status_code, 200)
        self.assertEqual(c2.get("/admin/users").status_code, 200)

        # Client 3: third admin authenticated via 03_user Google Sheet with role='admin' simultaneously
        sheet_admin_resp = MagicMock()
        sheet_admin_resp.raise_for_status.return_value = None
        sheet_admin_resp.json.return_value = {
            "success": True,
            "isNewUser": False,
            "user": {"username": "patiphan", "name": "ปฏิภาณ", "role": "admin"},
        }
        mock_post.return_value = sheet_admin_resp
        r3 = login_client(c3, "patiphan", "SheetPass123", "203.0.113.3")
        self.assertEqual(r3.status_code, 200)
        self.assertEqual(c3.get("/admin/tickets").status_code, 200)
        self.assertEqual(c3.get("/admin/users").status_code, 200)

        # Verify Client 1 is STILL logged in simultaneously
        self.assertEqual(c1.get("/admin/tickets").status_code, 200)

        # Verify failed logins by one user on Vercel do NOT rate-limit another admin on another IP
        bad_client = app2.test_client()
        mock_post.return_value = MagicMock(
            raise_for_status=MagicMock(return_value=None),
            json=MagicMock(return_value={"success": False, "message": "wrong"}),
        )
        for _ in range(5):
            login_client(bad_client, "admin", "WrongPass999", "198.51.100.99")
        # admin3 on a different IP can still log in immediately
        c4 = app2.test_client()
        r4 = login_client(c4, "admin3", "ThirdAdmin123!", "203.0.113.4")
        self.assertEqual(r4.status_code, 200)
        self.assertEqual(c4.get("/admin/tickets").status_code, 200)


if __name__ == "__main__":
    unittest.main()
