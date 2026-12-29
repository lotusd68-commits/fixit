// ===== วางต่อท้ายใน Code.gs (ไม่ต้องลบโค้ดเดิม) =====
// แล้วเพิ่ม 1 บรรทัดใน doPost หลังตรวจ secret ผ่านแล้ว:
//    if (data.action === "login") return respond(loginUser(data));

const USER_SHEET_ID = "YOUR_SPREADSHEET_ID";
const USER_SHEET_NAME = "03_user";

// ตำแหน่งคอลัมน์ในแท็บ 03_user (A=0, B=1, C=2, D=3, E=4, F=5)
const COL_USER = 4; // คอลัมน์ E (user)
const COL_PASS = 5; // คอลัมน์ F (passwd)

const USER_HEADERS = {
  name:    ["name", "fullname", "full_name", "display_name", "ชื่อ", "ชื่อ-สกุล", "ชื่อสกุล", "ชื่อ-นามสกุล"],
  role:    ["role", "permission", "level", "type", "user_role", "สิทธิ์", "สิทธิ", "บทบาท", "ระดับ", "ประเภท", "ประเภทผู้ใช้", "ตำแหน่ง"],
  status:  ["status", "active", "สถานะ"],
  created: ["created", "created_at", "date", "timestamp", "วันที่", "วันที่สร้าง", "เวลา"]
};

function findOrCreateUserSheet_(ss) {
  let sheet = ss.getSheetByName(USER_SHEET_NAME);
  if (sheet) return sheet;
  sheet = ss.getSheets().find(s => /user/i.test(s.getName()));
  if (sheet) return sheet;
  sheet = ss.insertSheet(USER_SHEET_NAME);
  sheet.appendRow(["วันที่สร้าง", "ชื่อ", "สิทธิ์", "สถานะ", "user", "passwd"]);
  return sheet;
}

function colIndex_(headers, aliases, fallback) {
  const idx = headers.findIndex(h => aliases.indexOf(h) !== -1);
  return idx !== -1 ? idx : fallback;
}

function sha256Hex_(text) {
  const bytes = Utilities.computeDigest(
    Utilities.DigestAlgorithm.SHA_256, text, Utilities.Charset.UTF_8);
  return bytes.map(b => ("0" + (b < 0 ? b + 256 : b).toString(16)).slice(-2)).join("");
}

function loginUser(data) {
  data = data || {};
  const username = String(data.username || "").trim();
  const password = String(data.password || "");
  if (!username || !password) {
    return { success: false, message: "กรุณากรอกชื่อผู้ใช้และรหัสผ่าน" };
  }

  const lock = LockService.getScriptLock();
  lock.waitLock(10000);

  try {
    const ss = SpreadsheetApp.openById(USER_SHEET_ID);
    const sheet = findOrCreateUserSheet_(ss);
    const rows = sheet.getDataRange().getDisplayValues();
    const headers = rows.length > 0 ? rows[0].map(h => String(h).trim().toLowerCase()) : [];

    const cName = colIndex_(headers, USER_HEADERS.name, -1);
    const cRole = colIndex_(headers, USER_HEADERS.role, -1);
    const cStatus = colIndex_(headers, USER_HEADERS.status, -1);
    const cCreated = colIndex_(headers, USER_HEADERS.created, -1);
    const hashed = sha256Hex_(password);

    // 1) ตรวจหาผู้ใช้เดิมในคอลัมน์ E (COL_USER)
    for (let i = 1; i < rows.length; i++) {
      const row = rows[i];
      const rowUser = String(row[COL_USER] || "").trim();
      if (!rowUser || rowUser.toLowerCase() !== username.toLowerCase()) continue;

      const stored = String(row[COL_PASS] || "").trim();
      const passOk = stored === password || stored === password.trim() || stored.toLowerCase() === hashed;
      if (!passOk) {
        return { success: false, message: "รหัสผ่านไม่ถูกต้อง (ชื่อผู้ใช้นี้มีในระบบแล้ว)" };
      }

      if (cStatus !== -1) {
        const st = String(row[cStatus] || "").trim().toLowerCase();
        if (["inactive", "disabled", "false", "0", "ปิด", "ปิดใช้งาน", "ระงับ"].indexOf(st) !== -1) {
          return { success: false, message: "บัญชีนี้ถูกปิดการใช้งาน" };
        }
      }

      const displayName = (cName !== -1 && String(row[cName] || "").trim()) ? String(row[cName]).trim() : rowUser;
      const roleVal = (cRole !== -1 && String(row[cRole] || "").trim()) ? String(row[cRole]).trim() : "user";

      return {
        success: true,
        isNewUser: false,
        user: { username: rowUser, name: displayName, role: roleVal }
      };
    }

    // 2) ยังไม่มีชื่อผู้ใช้นี้ -> ถ้าเข้าทางหน้าแอดมินห้ามสร้างบัญชีอัตโนมัติ
    if (data.adminOnly) {
      return { success: false, message: "ชื่อผู้ใช้หรือรหัสผ่านไม่ถูกต้อง" };
    }

    // บันทึกลงแท็บ 03_user (E=user, F=passwd) แล้วเข้าสู่ระบบทันที
    const totalCols = Math.max(headers.length, COL_PASS + 1);
    const newRow = new Array(totalCols).fill("");
    const nowText = Utilities.formatDate(new Date(), Session.getScriptTimeZone(), "dd/MM/yyyy HH:mm:ss");

    newRow[COL_USER] = username;
    newRow[COL_PASS] = password;
    if (cName !== -1 && cName !== COL_USER && cName !== COL_PASS) newRow[cName] = username;
    if (cRole !== -1 && cRole !== COL_USER && cRole !== COL_PASS) newRow[cRole] = "user";
    if (cStatus !== -1 && cStatus !== COL_USER && cStatus !== COL_PASS) newRow[cStatus] = "active";
    if (cCreated !== -1 && cCreated !== COL_USER && cCreated !== COL_PASS) newRow[cCreated] = nowText;

    const nextRow = Math.max(sheet.getLastRow() + 1, 2);
    sheet.getRange(nextRow, 1, 1, totalCols).setNumberFormat("@").setValues([newRow]);

    return {
      success: true,
      isNewUser: true,
      user: { username: username, name: username, role: "user" }
    };
  } finally {
    lock.releaseLock();
  }
}
