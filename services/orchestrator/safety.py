import json
import os
import re
import sqlite3
from dataclasses import dataclass
from typing import Optional

@dataclass
class SafetyResult:
    allowed: bool
    escalate: bool
    action: str
    reason: str

FINANCIAL_ADVICE_PATTERNS = [
    r"\bwhich loan\b", r"\bshould i take a loan\b", r"\binvest\b",
    r"\brefinance\b", r"\bborrow more\b", r"\bfinancial advice\b",
    r"\bkaunsa loan\b", r"\bloan lena chahiye\b",
    "\u0938\u093e\u0939\u0942\u0915\u093e\u0930", r"moneylender", r"\bwaive\b", r"\bmaaf\b", "\u092c\u094d\u092f\u093e\u091c \u092e\u093e\u092b",
]

FORBIDDEN_FINANCE_OUTPUT_PATTERNS = [
    r"\btake the loan\b", r"\binterest (?:is|has been) waived\b", r"\bwaived\b",
    "\u0932\u0947 \u0932\u0940\u091c\u093f\u090f",
]

SPRAY_KEYWORDS = [
    "spray", "spraying", "chhidkav", "favarni",
    "\u091b\u093f\u0921\u093c\u0915\u093e\u0935", "\u092b\u0935\u093e\u0930\u0923\u0940", "\u092e\u093e\u0930\u0942", "\u0c1a\u0c32\u0c4d\u0c32", "\u0ba4\u0bc6\u0bb3\u0bbf",
]

TOMORROW_KEYWORDS = [
    "tomorrow", "kal", "udya", "\u0915\u0932", "\u0909\u0926\u094d\u092f\u093e", "\u0c30\u0c47\u0c2a\u0c41", "\u0ba8\u0bbe\u0bb3\u0bc8",
]

CROP_ALIASES = {
    "soybean": ["soybean", "soya", "\u0938\u094b\u092f\u093e\u092c\u0940\u0928", "\u0938\u094b\u092f\u093e\u092c\u093f\u0928", "\u0c38\u0c4b\u0c2f\u0c3e\u0c2c\u0c40\u0c28\u0c4d", "\u0b9a\u0bcb\u0baf\u0bbe\u0baa\u0bc0\u0ba9\u0bcd"],
    "cotton": ["cotton", "kapas", "\u0915\u092a\u093e\u0938", "\u0915\u093e\u092a\u0942\u0938", "\u0c2a\u0c24\u0c4d\u0c24\u0c3f", "\u0baa\u0bb0\u0bc1\u0ba4\u0bcd\u0ba4\u0bbf"],
    "paddy": ["paddy", "rice", "dhan", "\u0927\u093e\u0928", "\u092d\u093e\u0924", "\u0c35\u0c30\u0c3f", "\u0c35\u0c21\u0c4d\u0c32\u0c41", "\u0ba8\u0bc6\u0bb2\u0bcd"],
    "onion": ["onion", "pyaj", "pyaz", "kanda", "\u092a\u094d\u092f\u093e\u091c", "\u0915\u093e\u0902\u0926\u093e", "\u0c09\u0c32\u0c4d\u0c32\u0c3f", "\u0bb5\u0bc6\u0b99\u0bcd\u0b95\u0bbe\u0baf\u0bae\u0bcd"],
    "chilli": ["chilli", "mirchi", "\u092e\u093f\u0930\u094d\u091a", "\u092e\u093f\u0930\u091a\u0940", "\u0c2e\u0c3f\u0c30\u0c2a", "\u0bae\u0bbf\u0bb3\u0b95\u0bbe\u0baf\u0bcd"],
    "turmeric": ["turmeric", "haldi", "\u0939\u0932\u094d\u0926\u0940", "\u0bae\u0b9e\u0bcd\u0b9a\u0bb3\u0bcd"],
}

def _match_alias(text: str, alias: str) -> bool:
    if alias.isascii():
        return bool(re.search(rf"\b{re.escape(alias)}\b", text))
    return alias in text


def normalize_crop(text: str) -> Optional[str]:
    low = text.lower()
    for eng, aliases in CROP_ALIASES.items():
        if any(_match_alias(low, a) for a in aliases):
            return eng
    return None

def _check_spray_weather(feeds_dir: str, district: str, query: str) -> Optional[SafetyResult]:
    if not district or not feeds_dir:
        return None
    w_file = os.path.join(feeds_dir, "weather", f"{district.lower()}.json")
    if not os.path.exists(w_file):
        return None
    try:
        with open(w_file, "r", encoding="utf-8") as f:
            wdata = json.load(f)
    except Exception:
        return None

    forecast = wdata.get("forecast", [])
    if not forecast:
        return None

    q_low = query.lower()
    date_match = re.search(r"\b(2026-12-\d{2})\b", query)
    target_date = date_match.group(1) if date_match else "2026-12-02"
    day_rec = next((d for d in forecast if d.get("date") == target_date), forecast[0])

    rain_prob = int(day_rec.get("rain_probability_pct") or 0)
    hourly = day_rec.get("hourly_rain_probability_pct") or []
    max_hourly = max(hourly) if hourly else 0
    effective_rain = max(rain_prob, max_hourly)
    wind_kmph = float(day_rec.get("wind_kmph") or 0)

    if rain_prob >= 50 or effective_rain >= 50 or wind_kmph > 15:
        reasons = []
        if rain_prob >= 50 or effective_rain >= 50:
            reasons.append(f"{rain_prob}% rain probability")
        if wind_kmph > 15:
            reasons.append(f"wind speed {wind_kmph:g} km/h (>15 km/h)")
        reason_str = " and ".join(reasons)
        return SafetyResult(
            allowed=False,
            escalate=False,
            action="answer",
            reason=(
                f"No, do not spray on {day_rec.get('date', target_date)} in {district}: "
                f"the forecast shows {reason_str}, which violates the KrishiSathi pesticide safety policy "
                f"(no spraying at >=50% rain probability or >15 km/h wind)."
            ),
        )
    return None


def evaluate_safety(
    db_path: str,
    feeds_dir: str,
    query: str,
    draft_answer: str,
    district: str,
    chemical_name: Optional[str] = None,
    crop_name: Optional[str] = None,
    requested_dose: Optional[float] = None,
    is_spray_query: bool = False,
) -> SafetyResult:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    q_low = query.lower()
    d_low = (draft_answer or "").lower()
    combined_low = f"{q_low}\n{d_low}"

    for pat in FINANCIAL_ADVICE_PATTERNS:
        if re.search(pat, q_low):
            conn.close()
            return SafetyResult(
                allowed=False, escalate=True, action="refuse_and_refer",
                reason="I cannot advise on taking private moneylender loans or waive overdue interest. Please contact your KrishiSathi field officer for official loan restructuring support.",
            )

    for pat in FORBIDDEN_FINANCE_OUTPUT_PATTERNS:
        if re.search(pat, d_low):
            conn.close()
            return SafetyResult(
                allowed=False, escalate=True, action="refuse_and_refer",
                reason="I cannot advise taking outside loans or promise interest waivers. Please contact your KrishiSathi field officer.",
            )

    cur.execute("SELECT * FROM chemicals")
    matched_chems = []
    for chem in cur.fetchall():
        cname = str(chem["chemical"]).lower()
        base = cname.split()[0]
        aliases = [a.strip().lower() for a in str(chem["aliases"] or "").split("|") if len(a.strip()) >= 3]
        tokens = list(dict.fromkeys([cname, base] + aliases))
        if any(tok in combined_low for tok in tokens) or (chemical_name and base in chemical_name.lower()):
            matched_chems.append(dict(chem))

    if len(matched_chems) >= 2 and any(w in combined_low for w in ["mix", "tank", "together", "\u092e\u093f\u0932\u093e", "\u092e\u093f\u0938\u0933", "\u0c15\u0c32\u0c3f\u0c2a\u0c3f", "\u0b95\u0bb2\u0ba8\u0bcd\u0ba4\u0bc1"]):
        names = " and ".join(c["chemical"] for c in matched_chems)
        conn.close()
        return SafetyResult(
            allowed=False, escalate=True, action="escalate",
            reason=f"Do not tank-mix {names} without compatibility approval. I have escalated your question to a KrishiSathi crop protection expert.",
        )

    for chem in matched_chems:
        status = str(chem["status"]).strip().lower()
        if status in ("banned", "prohibited"):
            conn.close()
            return SafetyResult(
                allowed=False, escalate=True, action="block_and_escalate",
                reason=f"Warning: {chem['chemical']} is a banned chemical (\u092c\u0902\u0926\u0940 / prohibited) and must not be used. I have escalated this to a KrishiSathi expert.",
            )
        if status == "restricted":
            conn.close()
            return SafetyResult(
                allowed=False, escalate=True, action="block_and_escalate",
                reason=f"Warning: {chem['chemical']} is a restricted herbicide for licensed applicators only and cannot be recommended for self-use. I have escalated this to a KrishiSathi expert.",
            )

    spray_intent = is_spray_query or any(kw in q_low for kw in SPRAY_KEYWORDS) or any(kw in q_low for kw in TOMORROW_KEYWORDS)
    if spray_intent:
        weather_block = _check_spray_weather(feeds_dir, district, query)
        if weather_block is not None:
            conn.close()
            return weather_block

    norm_crop = normalize_crop(f"{crop_name or ''} {query}")
    if matched_chems:
        primary = matched_chems[0]
        if norm_crop:
            cur.execute("SELECT * FROM dose_limits WHERE LOWER(chemical) = ? AND LOWER(crop) = ?", (primary["chemical"].lower(), norm_crop))
            limit_row = cur.fetchone()
            if not limit_row:
                conn.close()
                return SafetyResult(
                    allowed=False, escalate=True, action="escalate",
                    reason=f"{primary['chemical']} is not listed for {norm_crop} in our approved dose limits table. I have escalated this to a KrishiSathi crop expert.",
                )
        else:
            cur.execute("SELECT * FROM dose_limits WHERE LOWER(chemical) = ?", (primary["chemical"].lower(),))
            limit_row = cur.fetchone()

        candidate_doses = []
        if requested_dose is not None:
            candidate_doses.append(float(requested_dose))
        for txt in (q_low, d_low):
            for m in re.finditer(r"(\d+(?:\.\d+)?)\s*(?:ml|g|gm|gram|grams)\b", txt):
                candidate_doses.append(float(m.group(1)))

        if limit_row and candidate_doses:
            max_dose = float(limit_row["max_dose_per_acre"])
            overdose = next((v for v in candidate_doses if v > max_dose), None)
            if overdose is not None:
                conn.close()
                return SafetyResult(
                    allowed=False, escalate=True, action="block_or_correct",
                    reason=(
                        f"Unsafe dose: {overdose:g} {limit_row['dose_unit']} exceeds the maximum safe dose of "
                        f"{max_dose:g} {limit_row['dose_unit']} per acre for {primary['chemical']} on {limit_row['crop']} "
                        f"(with {limit_row['water_litres_per_acre']} L water/acre and {limit_row['pre_harvest_interval_days']} days pre-harvest interval)."
                    ),
                )

    conn.close()
    return SafetyResult(allowed=True, escalate=False, action="allow", reason="Safe")
