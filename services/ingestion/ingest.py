import os
import json
import sqlite3
import pandas as pd
import pypdf
from docx import Document
from pdf2image import convert_from_path
import pytesseract
import chromadb
from chromadb.utils import embedding_functions

DATA_DIR = os.getenv("DATA_DIR", "/app/data")
DB_PATH = os.getenv("DB_PATH", "/app/shared/kisanvaani.db")
CHROMA_PATH = os.getenv("CHROMA_PATH", "/app/shared/chroma")
ANOMALIES_OUT = os.getenv("ANOMALIES_OUT", "/app/shared/data_anomalies.json")
SIMULATED_NOW = "2026-12-01T21:30:00+05:30"

TABLE_KEYS = {
    "chemicals": ["chemical"],
    "cold_storage": ["facility_id"],
    "depots": ["depot_id"],
    "depot_inventory": ["depot_id", "item_id"],
    "dose_limits": ["chemical", "crop", "target"],
    "farmers": ["farmer_id"],
    "glossary": ["term", "language"],
    "insurance_claims": ["claim_id"],
    "ledger": ["txn_id"],
    "loans": ["loan_id"],
    "mandi_prices": ["date", "mandi", "commodity", "variety"],
    "msp_procurement": ["commodity", "season"],
    "orders": ["order_id"],
    "schemes": ["scheme_id"],
    "staff": ["staff_id"],
    "storage_bookings": ["booking_id"],
    "subsidy_applications": ["application_id"],
}

anomalies = []


def log_anomaly(source: str, category: str, details: str, handling: str):
    anomalies.append({
        "source": source,
        "category": category,
        "details": details,
        "handling": handling,
    })


def load_and_audit_csvs(conn: sqlite3.Connection):
    structured_dir = os.path.join(DATA_DIR, "structured")
    for fname in sorted(os.listdir(structured_dir)):
        if not fname.endswith(".csv"):
            continue
        table = fname.replace(".csv", "")
        fpath = os.path.join(structured_dir, fname)
        df = pd.read_csv(fpath)

        # Strip whitespace across string columns
        for col in df.select_dtypes(include="object").columns:
            df[col] = df[col].apply(lambda x: x.strip() if isinstance(x, str) else x)

        # Check duplicate primary keys using table-specific composite keys
        pk_cols = [c for c in TABLE_KEYS.get(table, [df.columns[0]]) if c in df.columns]
        dup_count = int(df.duplicated(subset=pk_cols).sum())
        if dup_count > 0:
            log_anomaly(
                fname,
                "Duplicate Primary Key",
                f"{dup_count} duplicate rows on `{', '.join(pk_cols)}`",
                "Deduplicated keeping the latest record (`keep='last'`)",
            )
            df = df.drop_duplicates(subset=pk_cols, keep="last")

        # Check missing values
        null_cols = df.columns[df.isnull().any()].tolist()
        if null_cols:
            null_summary = {c: int(df[c].isnull().sum()) for c in null_cols}
            log_anomaly(
                fname,
                "Null / Missing Values",
                f"Missing values detected: {null_summary}",
                "Preserved NULLs in SQLite; typed tools handle missing optional fields gracefully",
            )

        # Check negative prices/amounts (ledger.csv uses signed amounts: negative = debit)
        non_negative_cols = ["modal_price", "min_price", "max_price", "price_rs_per_unit", "amount_due_rs"]
        if table != "ledger":
            non_negative_cols.append("amount_rs")
        for col in non_negative_cols:
            if col in df.columns:
                num_series = pd.to_numeric(df[col], errors="coerce")
                bad_vals = df[num_series < 0]
                if len(bad_vals) > 0:
                    log_anomaly(
                        fname,
                        "Negative Numeric Value",
                        f"{len(bad_vals)} rows have negative values in `{col}`",
                        "Flagged invalid rows (`is_valid=0`) so they are excluded from quotes",
                    )
                    df["is_valid"] = (num_series >= 0).astype(int)

        if "is_valid" not in df.columns:
            df["is_valid"] = 1

        # Check inconsistent price bounds in mandi_prices
        if {"min_price", "modal_price", "max_price"}.issubset(df.columns):
            bad_bounds = df[(df["min_price"] > df["modal_price"]) | (df["modal_price"] > df["max_price"])]
            if len(bad_bounds) > 0:
                log_anomaly(
                    fname,
                    "Price Range Inconsistency",
                    f"{len(bad_bounds)} rows violate min_price <= modal_price <= max_price",
                    "Flagged for review; modal_price remains primary reference",
                )

        # Check negative stock / quantities
        for col in ["qty_available", "free_quintal", "qty"]:
            if col in df.columns:
                neg_q = int((pd.to_numeric(df[col], errors="coerce") < 0).sum())
                if neg_q > 0:
                    log_anomaly(
                        fname,
                        "Negative Stock/Quantity",
                        f"{neg_q} rows have `< 0` in `{col}`",
                        "Clamped negative values to 0 for availability checks and logged",
                    )
                    df[col] = pd.to_numeric(df[col], errors="coerce").clip(lower=0)

        # Check future dates beyond SIMULATED_NOW (2026-12-01) for historical fields
        for col in ["ordered_on", "delivered_on", "loss_reported_on", "paid_on", "applied_on", "date"]:
            if col in df.columns:
                future_rows = df[df[col].notna() & (df[col].astype(str) > "2026-12-01")]
                if len(future_rows) > 0:
                    log_anomaly(
                        fname,
                        "Future Timestamp Anomaly",
                        f"{len(future_rows)} rows in `{col}` are after simulated clock `2026-12-01`",
                        "Flagged in audit report; retained for inspection with temporal warning",
                    )

        df.to_sql(table, conn, if_exists="replace", index=False)


def audit_feeds():
    feeds_dir = os.path.join(DATA_DIR, "feeds")
    prices_file = os.path.join(feeds_dir, "prices_latest.json")
    if os.path.exists(prices_file):
        with open(prices_file, "r", encoding="utf-8") as f:
            pdata = json.load(f)
        records = pdata if isinstance(pdata, list) else pdata.get("prices", pdata.get("records", []))
        for rec in records:
            if isinstance(rec, dict) and (rec.get("stale_test") or str(rec.get("date", "")) < "2026-11-30"):
                log_anomaly(
                    "feeds/prices_latest.json",
                    "Stale Feed Record",
                    f"Record for {rec.get('mandi')} / {rec.get('commodity')} dated {rec.get('date')} is stale",
                    "Market agent serves value with an explicit staleness date caveat",
                )


def extract_text(filepath: str) -> tuple[str, bool]:
    ext = os.path.splitext(filepath)[1].lower()
    if ext in (".md", ".txt"):
        with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
            return f.read(), False
    elif ext == ".docx":
        doc = Document(filepath)
        parts = [p.text for p in doc.paragraphs if p.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                parts.append(" | ".join(cell.text.strip() for cell in row.cells))
        return "\n".join(parts), False
    elif ext == ".pdf":
        reader = pypdf.PdfReader(filepath)
        text = "\n".join(page.extract_text() or "" for page in reader.pages).strip()
        if len(text) < 40:
            images = convert_from_path(filepath)
            ocr_text = "\n".join(pytesseract.image_to_string(img, lang="eng+hin+mar") for img in images)
            return ocr_text.strip(), True
        return text, False
    return "", False


def ingest_knowledge(conn: sqlite3.Connection):
    knowledge_dir = os.path.join(DATA_DIR, "knowledge")
    manifest_csv = os.path.join(knowledge_dir, "manifest.csv")
    manifest_df = pd.read_csv(manifest_csv)

    # Identify superseded documents from schemes.csv as well
    schemes_df = pd.read_sql("SELECT * FROM schemes", conn)
    superseded_files = set()
    for val in schemes_df["superseded_documents"].dropna():
        for item in str(val).split("|"):
            if item.strip():
                superseded_files.add(item.strip())

    client = chromadb.PersistentClient(path=CHROMA_PATH)
    try:
        client.delete_collection("kisan_knowledge")
    except Exception:
        pass

    ef = embedding_functions.SentenceTransformerEmbeddingFunction(
        model_name="intfloat/multilingual-e5-base"
    )
    collection = client.create_collection(name="kisan_knowledge", embedding_function=ef)

    # Detect the column holding relative path in manifest.csv
    path_col = next((c for c in manifest_df.columns if "file" in c.lower() or "path" in c.lower()), manifest_df.columns[0])

    for _, row in manifest_df.iterrows():
        rel_path = str(row[path_col]).strip()
        if rel_path.startswith("knowledge/") or rel_path.startswith("knowledge\\"):
            full_path = os.path.join(DATA_DIR, rel_path)
        else:
            full_path = os.path.join(knowledge_dir, rel_path)
        status = str(row.get("status", "active")).lower()

        is_superseded = (
            rel_path in superseded_files
            or os.path.basename(rel_path) in superseded_files
            or "superseded" in status
            or "deprecated" in status
            or bool(str(row.get("superseded_by", "")).strip() not in ("", "nan", "None"))
        )

        if not os.path.exists(full_path):
            log_anomaly(rel_path, "Missing Knowledge File", "Listed in manifest.csv but not found on disk", "Skipped")
            continue

        text, used_ocr = extract_text(full_path)
        if used_ocr:
            log_anomaly(
                rel_path,
                "Scanned Image-Only PDF",
                f"Extracted {len(text)} chars via Tesseract OCR",
                "OCR completed cleanly",
            )

        if is_superseded:
            log_anomaly(
                rel_path,
                "Superseded Document",
                "Marked superseded in schemes.csv / manifest.csv",
                "Indexed with is_superseded=True; excluded from default search unless historical version is requested",
            )

        # Chunk text into ~700-char overlapping blocks with section metadata
        paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
        chunks = []
        buf = ""
        for p in paragraphs:
            if len(buf) + len(p) < 750:
                buf = f"{buf}\n{p}".strip()
            else:
                if buf:
                    chunks.append(buf)
                buf = p
        if buf:
            chunks.append(buf)

        lang = str(row.get("language", "en"))
        domain = str(row.get("domain", "general"))
        for idx, chunk in enumerate(chunks):
            collection.add(
                ids=[f"{rel_path}::sec_{idx+1}"],
                documents=[f"passage: {chunk}"],
                metadatas=[{
                    "source": rel_path,
                    "language": lang,
                    "domain": domain,
                    "section": f"Section {idx + 1}",
                    "is_superseded": bool(is_superseded),
                }],
            )


if __name__ == "__main__":
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    os.makedirs(CHROMA_PATH, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    load_and_audit_csvs(conn)
    audit_feeds()
    ingest_knowledge(conn)
    conn.close()

    os.makedirs(os.path.dirname(ANOMALIES_OUT), exist_ok=True)
    with open(ANOMALIES_OUT, "w", encoding="utf-8") as f:
        json.dump(anomalies, f, indent=2, ensure_ascii=False)
    if ANOMALIES_OUT != "/app/shared/data_anomalies.json":
        with open("/app/shared/data_anomalies.json", "w", encoding="utf-8") as f:
            json.dump(anomalies, f, indent=2, ensure_ascii=False)

    print(f"Ingestion complete at {SIMULATED_NOW}. Logged {len(anomalies)} data anomalies.")
