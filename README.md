# IT Repair System (ระบบแจ้งซ่อม IT)

เว็บแอปแจ้งซ่อมอุปกรณ์ IT พัฒนาด้วย Python (Flask) เชื่อมต่อฐานข้อมูลบน Google Sheets ผ่าน Google Apps Script

## ฟีเจอร์หลัก
- **Dashboard (`/dashboard`)**: สรุปภาพรวมงานแจ้งซ่อม กราฟสถิติ และรายการงานล่าสุด (เข้าดูได้ทุกคน)
- **ระบบล็อกอินผู้ใช้ (`/login`, `/logout`)**: ตรวจสอบชื่อผู้ใช้และรหัสผ่านจากแท็บ `03_user` ใน Google Sheet (ผู้ใช้ใหม่จะถูกบันทึกอัตโนมัติ)
- **ฟอร์มแจ้งซ่อม (`/`)**: ต้องล็อกอินก่อนใช้งาน บันทึกข้อมูลลงแท็บ `รายการแจ้งซ่อม` และ `ประวัติการซ่อม`
- **ระบบแอดมิน (`/admin/login`, `/admin`)**: เข้าสู่ระบบเฉพาะผู้ดูแลระบบ เพื่อค้นหา กรอง และอัปเดตสถานะงานซ่อมพร้อมชื่อช่างลง Google Sheet

## วิธีติดตั้งและรัน
1. สร้าง virtual environment และติดตั้งแพ็กเกจ:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\pip.exe install -r requirements.txt
   ```
2. คัดลอกไฟล์ `.env.example` เป็น `.env` แล้วใส่ค่าจริง:
   - `APPS_SCRIPT_URL`: ลิงก์ Web App (`/exec`) จาก Google Apps Script
   - `API_SECRET`: รหัสลับให้ตรงกับ `API_SECRET` ใน `Code.gs`
   - `FLASK_SECRET_KEY`: รหัสลับสำหรับ Flask session
3. นำโค้ดจาก `Code.gs` ไปวางใน Google Apps Script (แก้ `API_SECRET` และ `USER_SHEET_ID` ให้เป็นค่าจริง) แล้วกด Deploy เป็น Web App
4. รันเซิร์ฟเวอร์:
   ```powershell
   .\.venv\Scripts\python.exe app.py
   ```
5. เปิดใช้งานที่ `http://127.0.0.1:5000/dashboard`
