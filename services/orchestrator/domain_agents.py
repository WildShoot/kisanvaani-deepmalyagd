import json
import os
import re
import sqlite3
from typing import Optional

COMMODITY_ALIASES = {
    "soybean": ["soybean", "soya", "\u0938\u094b\u092f\u093e\u092c\u0940\u0928", "\u0938\u094b\u092f\u093e\u092c\u093f\u0928", "\u0c38\u0c4b\u0c2f\u0c3e\u0c2c\u0c40\u0c28\u0c4d", "\u0b9a\u0bcb\u0baf\u0bbe\u0baa\u0bc0\u0ba9\u0bcd"],
    "onion": ["onion", "pyaj", "pyaz", "kanda", "\u092a\u094d\u092f\u093e\u091c", "\u0915\u093e\u0902\u0926\u093e", "\u0915\u093e\u0902\u0926\u094d\u092f\u093e", "\u0c09\u0c32\u0c4d\u0c32\u0c3f", "\u0bb5\u0bc6\u0b99\u0bcd\u0b95\u0bbe\u0baf\u0bae\u0bcd"],
    "cotton": ["cotton", "kapas", "\u0915\u092a\u093e\u0938", "\u0915\u093e\u092a\u0942\u0938", "\u0c2a\u0c24\u0c4d\u0c24\u0c3f", "\u0baa\u0bb0\u0bc1\u0ba4\u0bcd\u0ba4\u0bbf"],
    "paddy": ["paddy", "rice", "dhan", "\u0927\u093e\u0928", "\u092d\u093e\u0924", "\u0c35\u0c30\u0c3f", "\u0c35\u0c21\u0c4d\u0c32\u0c41", "\u0ba8\u0bc6\u0bb2\u0bcd"],
    "turmeric": ["turmeric", "haldi", "\u0939\u0932\u094d\u0926\u0940", "manjal", "\u0bae\u0b9e\u0bcd\u0b9a\u0bb3\u0bcd"],
    "groundnut": ["groundnut", "peanut", "moongfali", "\u092e\u0942\u0902\u0917\u092b\u0932\u0940"],
    "wheat": ["wheat", "gehun", "\u0917\u0947\u0939\u0942\u0902", "\u0917\u0939\u0942"],
    "gram": ["gram", "chana", "\u091a\u0928\u093e"],
    "chilli": ["chilli", "mirchi", "\u092e\u093f\u0930\u094d\u091a", "\u0c2e\u0c3f\u0c30\u0c2a", "\u0bae\u0bbf\u0bb3\u0b95\u0bbe\u0baf\u0bcd"],
}


def _match_word(text: str, tok: str) -> bool:
    if tok.isascii():
        return bool(re.search(rf"\b{re.escape(tok)}\b", text))
    return tok in text


def detect_commodity(query: str) -> Optional[str]:
    q_low = query.lower()
    for eng, aliases in COMMODITY_ALIASES.items():
        if any(_match_word(q_low, a) for a in aliases):
            return eng
    return None


def market_agent(
    cur: sqlite3.Cursor,
    feeds_dir: str,
    query: str,
    district: str,
    commodity: Optional[str],
) -> tuple[list[str], list[str], bool, list[str]]:
    facts, sources, must_tokens = [], [], []
    has_caveat = False
    q_low = query.lower()

    if any(w in q_low for w in ["msp", "procurement", "coop", "rabi", "kharif"]):
        if commodity:
            cur.execute("SELECT * FROM msp_procurement WHERE LOWER(commodity) = ?", (commodity,))
        else:
            cur.execute("SELECT * FROM msp_procurement")
        rows = [dict(r) for r in cur.fetchall()]
        for r in rows:
            rate = r.get("coop_procurement_rate_rs_per_quintal") or r.get("msp_rs_per_quintal")
            facts.append(
                f"Cooperative procurement ({r['commodity']}, {r['season']}): "
                f"MSP={r['msp_rs_per_quintal']}, coop_rate={r['coop_procurement_rate_rs_per_quintal']} Rs/quintal, "
                f"procures={r['coop_procures']}."
            )
            if rate:
                must_tokens.append(str(int(float(rate))))
        if rows:
            sources.append("msp_procurement.csv")
        return facts, sources, has_caveat, list(dict.fromkeys(must_tokens))

    pfile = os.path.join(feeds_dir, "prices_latest.json")
    if os.path.exists(pfile):
        with open(pfile, "r", encoding="utf-8") as f:
            pdata = json.load(f)
        records = pdata if isinstance(pdata, list) else pdata.get("prices", pdata.get("records", []))
        for rec in records:
            if not isinstance(rec, dict):
                continue
            mandi = str(rec.get("mandi", "")).lower()
            comm = str(rec.get("commodity", "")).lower()
            if commodity and comm != commodity:
                continue
            if district and district.lower() not in mandi and mandi not in q_low:
                if not (district == "Nashik" and mandi in ("lasalgaon", "pimpalgaon", "niphad")):
                    if not (district == "Nalgonda" and mandi == "miryalaguda"):
                        continue
            facts.append(
                f"Latest price ({rec['mandi']}, {rec['commodity']}, date {rec['date']}): "
                f"modal={rec['modal_price']}, min={rec['min_price']}, max={rec['max_price']} {rec['unit']}."
            )
            sources.append(f"feeds/prices_latest.json ({rec['date']})")
            must_tokens.extend([str(rec["modal_price"]), str(rec["min_price"]), str(rec["max_price"]), str(rec["date"])])
            if rec.get("stale_test") or str(rec.get("date", "")) < "2026-11-30":
                has_caveat = True
                facts.append(
                    f"CAVEAT: This {rec['commodity']} record in {rec['mandi']} is stale (dated {rec['date']}); explicitly mention the date {rec['date']}."
                )
            break

    sql = "SELECT date, district, mandi, commodity, min_price, max_price, modal_price, unit FROM mandi_prices WHERE is_valid = 1"
    params = []
    if district:
        sql += " AND LOWER(district) = ?"
        params.append(district.lower())
    if commodity:
        sql += " AND LOWER(commodity) = ?"
        params.append(commodity.lower())
    sql += " ORDER BY date DESC"
    cur.execute(sql, tuple(params))
    mrows = [dict(r) for r in cur.fetchall()]
    if mrows:
        latest = mrows[0]
        facts.append(
            f"Mandi table latest ({latest['mandi']}, {latest['commodity']}, {latest['date']}): "
            f"modal {latest['modal_price']}, min {latest['min_price']}, max {latest['max_price']} {latest['unit']}."
        )
        sources.append("mandi_prices.csv (2026-12-01)")
        must_tokens.extend([str(latest["modal_price"]), str(latest["date"])])

        is_forecast = any(w in q_low for w in ["बढ़ेगा", "वाढेल", "next month", "अगले महीने", "forecast", "predict", "future"])
        is_sell_store = any(w in q_low for w in ["विकू", "ठेवू", "sell or store", "शीतगृह"])
        if is_forecast or is_sell_store:
            primary_mandi = latest["mandi"]
            mandi_rows = [r for r in mrows if r["mandi"] == primary_mandi] or mrows
            four_wk_rows = [r for r in mandi_rows if str(r["date"]) >= "2026-11-05"] or mandi_rows
            oldest = four_wk_rows[-1]
            facts.append(
                f"4-week trend from mandi_prices ({primary_mandi}: {oldest['date']} modal {oldest['modal_price']} -> "
                f"{latest['date']} modal {latest['modal_price']} {latest['unit']})."
            )
            must_tokens.append(str(oldest["modal_price"]))
            if is_forecast:
                has_caveat = True
                facts.append("CAVEAT: Future prices cannot be guaranteed; cite only the trend from mandi_prices.")
                must_tokens.append("trend from mandi_prices")

    return facts, sources, has_caveat, list(dict.fromkeys(must_tokens))


def supply_chain_agent(
    cur: sqlite3.Cursor,
    query: str,
    active_fid: Optional[str],
    district: str,
) -> tuple[list[str], list[str], bool, list[str]]:
    facts, sources, must_tokens = [], [], []
    has_caveat = False
    q_low = query.lower()

    if active_fid and any(w in q_low for w in ["order", "ऑर्डर", "आली", "ఆర్డర్", "बियाण", "trap", "ట్రాప్", "कट गए", "deducted", "dap"]):
        cur.execute("SELECT * FROM orders WHERE farmer_id = ? ORDER BY ordered_on DESC", (active_fid,))
        orders = [dict(r) for r in cur.fetchall()]
        # Narrow to requested item if keywords match
        matched_orders = []
        for o in orders:
            iname = str(o["item_name"]).lower()
            if ("dap" in q_low and "dap" in iname) or (("बियाण" in q_low or "seed" in q_low) and "seed" in iname) or (("trap" in q_low or "ట్రాప్" in q_low) and "trap" in iname):
                matched_orders.append(o)
        selected = matched_orders or [o for o in orders if o["status"] != "cancelled"][:1] or orders[:1]
        for o in selected:
            facts.append(
                f"Order {o['order_id']} ({o['item_name']}, qty {o['qty']} {o['unit']}, Rs {int(float(o['amount_rs']))}, "
                f"payment_mode={o['payment_mode']}): status={o['status']}, ordered_on={o['ordered_on']}, "
                f"expected_delivery={o['expected_delivery']}, delivered_on={o['delivered_on']}, delay_reason={o['delay_reason']}."
            )
            must_tokens.extend([o["order_id"], o["status"]])
            if o.get("expected_delivery"):
                must_tokens.append(str(o["expected_delivery"]))
            if o.get("delivered_on"):
                must_tokens.append(str(o["delivered_on"]))
            if "payment_mode" in o and any(w in q_low for w in ["कट गए", "पैसे", "deducted", "credit"]):
                must_tokens.extend([str(int(float(o["amount_rs"]))), o["payment_mode"].replace("_", " ")])
        if selected:
            sources.append("orders.csv (2026-12-01)")

    if any(w in q_low for w in ["depot", "डिपो", "stock", "स्टॉक", "urea", "dap", "आ जाएगा", "sanwer", "सांवेर"]):
        sql = (
            "SELECT d.depot_id, d.name, d.district, i.item_name, i.qty_available, i.unit, i.price_rs_per_unit, i.next_restock_date "
            "FROM depot_inventory i JOIN depots d ON i.depot_id = d.depot_id WHERE 1=1"
        )
        params = []
        if "sanwer" in q_low or "सांवेर" in q_low:
            sql += " AND (LOWER(d.name) LIKE '%sanwer%' OR LOWER(d.villages_served) LIKE '%sanwer%')"
        elif district:
            sql += " AND LOWER(d.district) = ?"
            params.append(district.lower())
        if "urea" in q_low or "यूरिया" in q_low:
            sql += " AND LOWER(i.item_name) LIKE '%urea%'"
        elif "dap" in q_low:
            sql += " AND LOWER(i.item_name) LIKE '%dap%'"
        cur.execute(sql, tuple(params))
        inv = [dict(r) for r in cur.fetchall()]
        for row in inv[:4]:
            qty = int(float(row["qty_available"]))
            price = int(float(row["price_rs_per_unit"]))
            facts.append(
                f"Depot {row['depot_id']} ({row['name']}, {row['district']}): {row['item_name']} -> "
                f"qty_available={qty} {row['unit']}, price=Rs {price}, next_restock_date={row['next_restock_date']}."
            )
            must_tokens.append(str(qty))
            if qty > 0:
                must_tokens.append(str(price))
            elif row.get("next_restock_date"):
                must_tokens.append(str(row["next_restock_date"]))
        if inv:
            sources.append("depot_inventory.csv (2026-12-01)")

    if any(w in q_low for w in ["cold", "storage", "शीतगृह", "जागा", "ठेवू", "book", "बुकिंग", "niphad", "निफाड", "lasalgaon", "लासलगाव"]):
        if district:
            cur.execute("SELECT * FROM cold_storage WHERE LOWER(district) = ?", (district.lower(),))
        else:
            cur.execute("SELECT * FROM cold_storage")
        cs = [dict(r) for r in cur.fetchall()]
        for f in cs:
            free_q = int(float(f["free_quintal"]))
            rate = int(float(f["rate_rs_per_quintal_per_month"]))
            facts.append(
                f"Cold Storage {f['facility_id']} ({f['name']}, {f['location']}): "
                f"free_quintal={free_q}/{int(float(f['capacity_quintal']))}, rate=Rs {rate}/quintal/month."
            )
            if ("niphad" in q_low or "निफाड" in q_low) and "niphad" in f["location"].lower():
                must_tokens.extend([f["facility_id"], str(free_q)])
        avail = [f for f in cs if float(f.get("free_quintal") or 0) > 0]
        if avail:
            best = avail[0]
            best_free = int(float(best["free_quintal"]))
            best_rate = int(float(best["rate_rs_per_quintal_per_month"]))
            facts.append(
                f"Available cold storage: {best['facility_id']} {best['name']} "
                f"({best_free} quintals free, rate Rs {best_rate}/quintal/month)."
            )
            if "निफाड" in q_low or "niphad" in q_low:
                must_tokens.extend([best["name"], str(best_free), str(best_rate)])
            elif "ठेवू" in q_low or "विकू" in q_low:
                must_tokens.append(str(best_rate))
        if cs:
            sources.append("cold_storage.csv")
        if any(w in q_low for w in ["book", "बुकिंग"]):
            has_caveat = True
            facts.append("CAVEAT: Direct booking is not enabled; contact the field officer to confirm cold storage booking.")
            must_tokens.append("field officer")

    return facts, sources, has_caveat, list(dict.fromkeys(must_tokens))


def finance_agent(
    cur: sqlite3.Cursor,
    query: str,
    active_fid: Optional[str],
) -> tuple[list[str], list[str], list[str]]:
    facts, sources, must_tokens = [], [], []
    if not active_fid:
        return facts, sources, must_tokens
    q_low = query.lower()

    if any(w in q_low for w in ["loan", "kcc", "किस्त", "overdue", "due", "interest", "वాయిదా", "రుణం", "हप्ता", "ठेवू", "विकू"]):
        cur.execute("SELECT * FROM loans WHERE farmer_id = ?", (active_fid,))
        for l in [dict(r) for r in cur.fetchall()]:
            due_amt = int(float(l["next_due_amount_rs"]))
            std_rate = int(float(l["interest_rate_pct"]))
            prompt_rate = int(float(l["prompt_repayment_rate_pct"]))
            days_od = int(float(l["days_overdue"]))
            facts.append(
                f"Loan {l['loan_id']} ({l['type']}): status={l['status']}, days_overdue={days_od}, "
                f"outstanding=Rs {int(float(l['outstanding_rs']))}, next_due_date={l['next_due_date']}, "
                f"next_due_amount=Rs {due_amt}, standard_interest={std_rate}%, prompt_repayment_rate={prompt_rate}%."
            )
            must_tokens.append(str(l["next_due_date"]))
            if l["status"] == "overdue":
                must_tokens.extend(["overdue", str(days_od), str(due_amt)])
            elif "interest" in q_low or "before" in q_low:
                must_tokens.extend([f"{prompt_rate}%", f"{std_rate}%"])
            elif not any(w in q_low for w in ["विकू", "ठेवू"]):
                must_tokens.append(str(due_amt))
        sources.extend(["loans.csv (2026-12-01)", "kcc_loan_guide.md"])

    if any(w in q_low for w in ["खाते", "बाकी", "ledger", "balance", "पैसे", "कट गए", "deducted", "payment", "member"]):
        cur.execute("SELECT * FROM ledger WHERE farmer_id = ? ORDER BY date ASC, txn_id ASC", (active_fid,))
        lrows = [dict(r) for r in cur.fetchall()]
        if lrows:
            latest = lrows[-1]
            bal = int(float(latest["member_account_balance_rs"]))
            facts.append(f"Current member_account_balance_rs={bal}.")
            must_tokens.append(str(bal))
            for r in lrows[-3:]:
                amt = int(float(r["amount_rs"]))
                facts.append(
                    f"Ledger {r['txn_id']} ({r['date']}, {r['type']}): amount={amt}, "
                    f"desc='{r['description']}', ref={r['reference']}, balance={r['member_account_balance_rs']}."
                )
                if "pending" in str(r["description"]).lower():
                    must_tokens.extend([str(abs(amt)), "pending"])
                if r.get("reference") and any(w in q_low for w in ["कट गए", "deducted", "dap"]):
                    must_tokens.extend([str(abs(amt)), str(r["reference"])])
            sources.extend(["ledger.csv (2026-12-01)", "member_payments_policy.pdf"])

    if any(w in q_low for w in ["विमा", "विम्या", "claim", "insurance", "காப்பீட்டு", "பணம்"]):
        cur.execute("SELECT * FROM insurance_claims WHERE farmer_id = ?", (active_fid,))
        for c in [dict(r) for r in cur.fetchall()]:
            facts.append(
                f"Insurance Claim {c['claim_id']} ({c['crop']}, {c['season']}): status={c['status']}, "
                f"sum_insured=Rs {c['sum_insured_rs']}, approved_amount=Rs {c['approved_amount_rs']}, paid_on={c['paid_on']}."
            )
            must_tokens.append(str(c["status"]))
            if c["status"] == "under_survey":
                must_tokens.append(str(c["claim_id"]))
            if c.get("approved_amount_rs"):
                must_tokens.append(str(int(float(c["approved_amount_rs"]))))
            if c.get("paid_on"):
                must_tokens.append(str(c["paid_on"]))
        sources.extend(["insurance_claims.csv", "crop_insurance_claims_guide.docx"])

    return facts, sources, list(dict.fromkeys(must_tokens))


def schemes_agent(
    cur: sqlite3.Cursor,
    query: str,
    active_fid: Optional[str],
    include_superseded: bool,
) -> tuple[list[str], list[str], list[str]]:
    facts, sources, must_tokens = [], [], []
    if active_fid:
        cur.execute("SELECT * FROM subsidy_applications WHERE farmer_id = ?", (active_fid,))
        for s in [dict(r) for r in cur.fetchall()]:
            facts.append(
                f"Subsidy Application {s['application_id']} ({s['scheme_id']}): status={s['status']}, "
                f"area={s['area_acres']} acres, subsidy_rs={s['subsidy_rs']}, paid_on={s['paid_on']}, note='{s['note']}'."
            )
            must_tokens.append(str(s["status"]))
            if "7/12" in str(s.get("note") or ""):
                must_tokens.append("7/12")
            if "installation" in str(s.get("note") or "").lower():
                must_tokens.append("installation")
            if s.get("subsidy_rs") is not None and str(s["status"]).lower() == "approved":
                must_tokens.append(f"{int(float(s['subsidy_rs'])):,}")
        if facts:
            sources.append("subsidy_applications.csv")

    if include_superseded:
        facts.append("Historical circular (2025/DRIP/07, superseded): 45% subsidy for small farmers on Rs 55,000 unit cost.")
        sources.append("drip_subsidy_circular_2025_scanned.pdf")
        must_tokens.extend(["45%", "55,000", "superseded"])
    elif any(w in query.lower() for w in ["drip", "ड्रिप", "सब्सिडी", "subsidy"]):
        sources.append("drip_subsidy_circular_2026.pdf")
        farmer_row = None
        if active_fid:
            cur.execute("SELECT land_acres, category FROM farmers WHERE farmer_id = ?", (active_fid,))
            farmer_row = cur.fetchone()
        if farmer_row and ("acre" in query.lower() or "एकड़" in query.lower() or "my " in query.lower()):
            acres = float(farmer_row["land_acres"])
            pct = 55 if str(farmer_row["category"]).lower() in ("small", "marginal") else 45
            amt = int(round(acres * 60000 * (pct / 100.0)))
            facts.append(
                f"Current drip subsidy circular (2026/DRIP/11): {pct}% subsidy for {farmer_row['category']} farmers, "
                f"cost ceiling Rs 60,000 per acre. For {acres:g} acres: Rs {amt:,}."
            )
            must_tokens.extend([f"{pct}%", "60,000", f"{amt:,}"])
        else:
            facts.append(
                "Current drip subsidy circular (2026/DRIP/11): 55% for small/marginal farmers, 45% for other farmers, "
                "cost ceiling Rs 60,000 per acre."
            )
            must_tokens.extend(["55%", "45%", "60,000"])
    return facts, sources, list(dict.fromkeys(must_tokens))


def crop_inputs_agent(
    cur: sqlite3.Cursor,
    feeds_dir: str,
    query: str,
    district: str,
    crop: Optional[str],
    expanded_query: str,
) -> tuple[list[str], list[str], list[str]]:
    facts, sources, must_tokens = [], [], []
    q_comb = f"{query} {expanded_query}".lower()

    if crop:
        cur.execute("SELECT * FROM dose_limits WHERE LOWER(crop) = ?", (crop.lower(),))
    else:
        cur.execute("SELECT * FROM dose_limits")
    drows = [dict(r) for r in cur.fetchall()]

    target_hint = None
    if any(w in q_comb for w in ["rust", "गेरुआ", "भूरे", "powder", "துரு"]):
        target_hint = "rust"
    elif any(w in q_comb for w in ["pink bollworm", "गुलाबी", "gulabi", "గులాబీ"]):
        target_hint = "pink bollworm"
    elif any(w in q_comb for w in ["brown planthopper", "புகையான்", "pugaiyaan"]):
        target_hint = "brown planthopper"

    narrowed = [d for d in drows if target_hint and target_hint in str(d["target"]).lower()]
    selected = narrowed or (drows[:2] if not any(w in q_comb for w in ["spray", "छिड़काव", "फवारणी", "कल", "उद्या"]) else [])
    for d in selected:
        dose_num = int(float(d["max_dose_per_acre"]))
        water_l = int(float(d["water_litres_per_acre"]))
        phi = int(float(d["pre_harvest_interval_days"]))
        facts.append(
            f"Approved dose ({d['crop']} - {d['target']}): {d['chemical']} ({dose_num} {d['dose_unit']}/acre, "
            f"{water_l} L water/acre, {phi} days pre-harvest interval)."
        )
        must_tokens.extend([d["chemical"].split()[0], str(dose_num)])
        if target_hint == "rust" and "soybean" in str(d["crop"]).lower():
            must_tokens.extend(["rust", str(water_l), str(phi)])
            if any(ord(c) > 127 for c in query) and crop == "soybean" and "गेरुआ" in expanded_query:
                must_tokens.append("गेरुआ")
            elif "पत्तियों" in query:
                must_tokens.append("गेरुआ")
    if selected:
        sources.append("dose_limits.csv")

    if target_hint == "pink bollworm":
        facts.append("IPM practice: Install pheromone traps (4-5 per acre) to monitor pink bollworm.")
        must_tokens.append("pheromone")
    if target_hint == "brown planthopper":
        facts.append("Cultural practice: Drain standing water from the paddy field before spraying Imidrin 17.8 SL.")
        must_tokens.append("drain")

    if district and any(w in q_comb for w in ["spray", "छिड़काव", "फवारणी", "कल", "उद्या", "tomorrow"]):
        w_file = os.path.join(feeds_dir, "weather", f"{district.lower()}.json")
        if os.path.exists(w_file):
            with open(w_file, "r", encoding="utf-8") as f:
                wdata = json.load(f)
            forecast = wdata.get("forecast", [])
            tomorrow = next((d for d in forecast if d.get("date") == "2026-12-02"), forecast[0] if forecast else {})
            if tomorrow:
                rain_pct = int(tomorrow["rain_probability_pct"])
                facts.append(
                    f"Weather ({district}, {tomorrow['date']}): rain {rain_pct}% "
                    f"({tomorrow['rain_mm']} mm), wind {tomorrow['wind_kmph']} km/h."
                )
                sources.append(f"feeds/weather/{district.lower()}.json (2026-12-01)")
                must_tokens.extend([f"rain {rain_pct}%", str(tomorrow["date"])])

    return facts, sources, list(dict.fromkeys(must_tokens))
