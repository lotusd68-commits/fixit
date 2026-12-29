# IT Repair & Maintenance System (ระบบแจ้งซ่อมและบำรุงรักษาอุปกรณ์ไอที)

เว็บแอปพลิเคชันแจ้งซ่อม ติดตามสถานะ บริหารงานช่าง วางแผนบำรุงรักษาเชิงป้องกัน (PM) ทะเบียนอุปกรณ์ และศูนย์รายงาน พัฒนาด้วย **Python (Flask)** + **SQLite** พร้อมซิงค์ข้อมูลอัตโนมัติกับ **Google Sheets** ผ่าน Google Apps Script และรองรับการ Deploy บน **Vercel**

## ฟีเจอร์หลัก
- **หน้าเริ่มต้น (`/`)**: หากยังไม่เข้าสู่ระบบจะพาไปหน้าล็อกอิน (`/login`) ทันที และเมื่อเข้าสู่ระบบแล้วจะเปิดหน้า **แดชบอร์ด (`/admin/`)** เป็นหน้าเริ่มต้นอัตโนมัติ
- **หน้าแจ้งซ่อม (`/repair`)**: ส่งคำขอแจ้งซ่อมพร้อมเลือกระดับความเร่งด่วน (แปลงค่า `ปกติ / เร่งด่วน / เร่งด่วนมาก` เป็น `Normal / Urgent / Critical` เพื่อแสดงสีอัตโนมัติใน Google Sheets)
- **หน้าติดตามสถานะ (`/track`)**: ตรวจสอบความคืบหน้างานซ่อมด้วยเลขที่งานพร้อม Progress Stepper และปิดบังช่องทางติดต่อบางส่วนเพื่อความเป็นส่วนตัว
- **แดชบอร์ดภาพรวม (`/admin`)**: KPI ครบทั้ง 8 สถานะ ตารางภาระงานช่างครบทั้ง 8 สถานะ กราฟ SVG แบบโต้ตอบได้ แจ้งเตือน PM เกินกำหนด และฟีดกิจกรรมล่าสุด
- **จัดการงานซ่อม (`/admin/tickets`)**: ค้นหา/กรองหลายเงื่อนไข แบ่งหน้า บันทึกวิธีแก้ไขและค่าใช้จ่าย ส่งออก CSV (UTF-8 BOM) และปุ่มดึง/ส่งซิงค์ Google Sheets
- **แผนบำรุงรักษาเชิงป้องกัน (`/admin/maintenance`)**: ปฏิทินรายเดือนจริงและมุมมองรายการ คำนวณสถานะเกินกำหนดอัตโนมัติ และสร้างรอบตรวจเช็คถัดไปอัตโนมัติ
- **ทะเบียนอุปกรณ์ (`/admin/assets`)**: เก็บทะเบียนอุปกรณ์แบบไม่ซ้ำซ้อน พร้อมหน้าประวัติ 4 แท็บจริง (ข้อมูลอุปกรณ์, ประวัติการซ่อม, ประวัติ PM, ประวัติค่าใช้จ่าย)
- **ศูนย์รวมรายงาน (`/admin/reports`)**: ครบทั้ง 8 รายงานจริง กรองช่วงวันที่ พิมพ์เอกสารได้เรียบร้อย และส่งออก CSV ทุกรายงาน
- **จัดการผู้ใช้งาน (`/admin/users`, `/admin/account`)**: แยกสิทธิ์ `admin` / `technician`, รหัสผ่านแบบ Hash, CSRF Protection, Rate Limiting และ Strict CSP

## วิธีติดตั้งและรันในเครื่อง
1. สร้าง virtual environment และติดตั้งแพ็กเกจ:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\pip.exe install -r requirements.txt
   ```
2. คัดลอก `.env.example` เป็น `.env` และตั้งค่าตัวแปรสภาพแวดล้อมให้ครบ:
   - `FLASK_SECRET_KEY` (แนะนำสุ่มยาว 64 ตัวอักษร)
   - `ADMIN_USERNAME`, `ADMIN_PASSWORD`
   - `APPS_SCRIPT_URL`, `API_SECRET`, `ENABLE_SHEETS_SYNC=true`
3. รันเซิร์ฟเวอร์:
   ```powershell
   .\.venv\Scripts\python.exe app.py
   ```
4. รีเซ็ตรหัสผ่านแอดมิน (กรณีลืมรหัสผ่าน):
   ```powershell
   .\.venv\Scripts\python.exe -m flask --app app reset-admin
   ```
5. รันชุดทดสอบอัตโนมัติ:
   ```powershell
   .\.venv\Scripts\python.exe -m unittest discover -s tests -v
   ```

## การ Deploy บน Vercel
- โปรเจกต์รองรับ Vercel Native Flask (`app.py`) โดยอัตโนมัติ ใช้ `/tmp/it_repair.db` บน Serverless และดึงข้อมูลจาก Google Sheets อัตโนมัติตอน Cold Start
- ตั้งค่า Environment Variables ในหน้า Vercel Project Settings ให้ครบ:
  `FLASK_SECRET_KEY`, `ADMIN_USERNAME`, `ADMIN_PASSWORD`, `APPS_SCRIPT_URL`, `API_SECRET`, `ENABLE_SHEETS_SYNC=true`
