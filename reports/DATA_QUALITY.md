# KisanVaani Data Quality Report

Audit run at simulated clock `2026-12-01T21:30:00+05:30` by [services/ingestion/ingest.py](file:///c:/Users/deepm/OneDrive/Desktop/KisanVaani_Assignment/services/ingestion/ingest.py). Raw machine-readable output is stored in [data_anomalies.json](file:///c:/Users/deepm/OneDrive/Desktop/KisanVaani_Assignment/reports/data_anomalies.json).

## Summary of Findings & Handling

| Source | Anomaly / Condition | Details | How System Handles It |
|---|---|---|---|
| `chemicals.csv` | Null / Missing Values | `notes` is null in 5 rows | Preserved `NULL` in SQLite; `safety.py` checks `status` and `aliases` safely |
| `depot_inventory.csv` | Null / Missing Values | `next_restock_date` is null in 115 rows (in-stock items) | Preserved `NULL`; only surfaced when `qty_available == 0` |
| `insurance_claims.csv` | Null / Missing Values | `assessed_loss_pct` (5), `approved_amount_rs` (5), `paid_on` (8), `rejection_reason` (12) | Preserved `NULL`; finance agent reports current claim `status` without inventing missing fields |
| `ledger.csv` | Null / Missing Values & Signed Amounts | `reference` is null in 238 rows; `amount_rs` contains negative values for debits | Preserved `NULL` references; negative `amount_rs` kept valid (`is_valid=1`) because debits represent input purchases and loan repayments |
| `msp_procurement.csv` | Null / Missing Values | `coop_procurement_rate_rs_per_quintal` is null in 3 rows (non-procured crops) | Preserved `NULL`; falls back to `msp_rs_per_quintal` when cooperative does not procure |
| `orders.csv` | Null / Missing Values | `delivered_on` (46), `delay_reason` (79) | Preserved `NULL` for in-transit / non-delayed orders |
| `orders.csv` | Future Timestamp Anomaly | 4 rows in `delivered_on` are after `2026-12-01` | Flagged in audit report; retained for inspection with temporal warning |
| `schemes.csv` | Null / Missing Values | `superseded_documents` is null in 2 rows | Preserved `NULL` for schemes without older circulars |
| `staff.csv` | Null / Missing Values | `district` (5), `villages` (5), `domains` (9) | Preserved `NULL`; RBAC checks role before district/domain scoping |
| `subsidy_applications.csv` | Null / Missing Values | `subsidy_rs` (1), `paid_on` (2) | Preserved `NULL` for pending applications |
| `feeds/prices_latest.json` | Stale Feed Record | Erode / groundnut record is dated `2026-11-24` (`stale_test: true`) | Market agent flags `has_caveat=True` and explicitly cites `2026-11-24` |
| `knowledge/schemes/drip_subsidy_circular_2025_scanned.pdf` | Scanned Image-Only PDF | No embedded text layer | Extracted 719 chars via Tesseract OCR (`eng+hin+mar`) + `pdf2image` |
| `knowledge/schemes/drip_subsidy_circular_2025_scanned.pdf` | Superseded Document | Marked superseded in `schemes.csv` and `manifest.csv` | Indexed in ChromaDB with `is_superseded=True`; excluded by default and retrieved only when historical/2025 queries are asked |

## Ingestion Fixes Verified
- **Composite primary keys (`TABLE_KEYS`):** Prevented false duplicate drops on `mandi_prices.csv`, `depot_inventory.csv`, and `dose_limits.csv`.
- **Manifest path resolution:** Resolved `knowledge/`-prefixed paths against `DATA_DIR`, ensuring all 12 knowledge files are indexed.
