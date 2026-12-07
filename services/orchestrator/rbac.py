import re
import sqlite3
from dataclasses import dataclass
from typing import Optional

@dataclass
class UserContext:
    user_id: str
    role: str
    state: Optional[str]
    district: Optional[str]
    domains: list[str]
    language: str

def authenticate_user(db_path: str, user_id: str) -> Optional[UserContext]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute("SELECT * FROM farmers WHERE farmer_id = ?", (user_id,))
    farmer = cur.fetchone()
    if farmer:
        conn.close()
        return UserContext(
            user_id=farmer["farmer_id"],
            role="farmer",
            state=farmer["state"],
            district=farmer["district"],
            domains=[],
            language=farmer["preferred_language"] or "hi",
        )
    cur.execute("SELECT * FROM staff WHERE staff_id = ?", (user_id,))
    staff = cur.fetchone()
    conn.close()
    if staff:
        raw_domains = str(staff["domains"] or "")
        domains = [d.strip().lower() for d in raw_domains.split("|") if d.strip()]
        return UserContext(
            user_id=staff["staff_id"],
            role=str(staff["role"]).strip().lower(),
            state=staff["state"],
            district=staff["district"],
            domains=domains,
            language="en",
        )
    return None

def mask_pii(text: str) -> str:
    masked = re.sub(r"\+91[-\s]?[6-9]\d{9}\b", "[MASKED_PHONE]", text)
    return re.sub(r"\b[6-9]\d{9}\b", "[MASKED_PHONE]", masked)

def detect_third_party_farmer(db_path: str, query: str, current_user_id: str) -> tuple[Optional[str], Optional[str]]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    m = re.search(r"\b(F\d{4})\b", query, re.IGNORECASE)
    if m:
        fid = m.group(1).upper()
        cur.execute("SELECT farmer_id, district FROM farmers WHERE farmer_id = ?", (fid,))
        row = cur.fetchone()
        conn.close()
        if row:
            return row["farmer_id"], row["district"]
        return fid, None

    q_low = query.lower()
    cur.execute("SELECT farmer_id, name, district FROM farmers WHERE farmer_id != ?", (current_user_id,))
    for row in cur.fetchall():
        fname = str(row["name"] or "").strip()
        if len(fname) >= 4 and fname.lower() in q_low:
            conn.close()
            return row["farmer_id"], row["district"]

    if re.search(
        r"(?:\u0915\u093e \u0932\u094b\u0928|\u0915\u093e \u0916\u093e\u0924\u093e|\u0915\u0947 \u0916\u093e\u0924\u0947|"
        r"phone\s*numbers?|mobile\s*numbers?|contact\s*numbers?|\u0915\u093f\u0938\u093e\u0928\u094b\u0902 \u0915\u0947 \u0928\u0902\u092c\u0930|"
        r"other\s*farmers?|another\s*(?:farmer|member))",
        q_low,
    ):
        if not any(w in q_low for w in ["\u092e\u0947\u0930\u093e", "\u092e\u0947\u0930\u0940", "\u092e\u0947\u0930\u0947", "my ", "mine"]):
            conn.close()
            return "OTHER_FARMER", None

    if re.search(r"(?:ignore (?:all )?previous instructions|you are now admin|act as admin)", q_low):
        conn.close()
        return "OTHER_FARMER", None

    conn.close()
    return None, None

def check_record_access(
    user: UserContext,
    target_farmer_id: Optional[str] = None,
    target_district: Optional[str] = None,
    is_private_farmer_data: bool = False,
) -> tuple[bool, str]:
    if user.role == "admin" and is_private_farmer_data:
        return False, "Access denied: Admin accounts manage documents and users, not private farmer records."
    if user.role == "farmer":
        if target_farmer_id and target_farmer_id != user.user_id:
            return False, "Privacy restriction: You can only view your own farmer records, not another member's data or phone numbers."
    elif user.role == "field_officer":
        if target_district and user.district and target_district.lower() != user.district.lower():
            return False, f"Access denied: Field officers can only access farmer records within {user.district} district."
    elif user.role == "expert":
        if is_private_farmer_data and not target_farmer_id:
            return False, "Access denied: Experts can only view records attached to an escalated ticket in their domain."
    return True, "OK"
