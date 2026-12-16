# eBay NL Sales Analyst

A privacy-first natural-language business intelligence app for **eBay Seller Hub Orders Reports**, built with **Streamlit**, **SQLite**, **Pandas**, and the **Google Gemini API (`google-genai`, `gemini-3.5-flash-lite`)**.

**[Live Interactive Demo](https://ebay-nl-sales-analyst-dh5tfhumvh8pe5icrgu4wv.streamlit.app/)** — Query the pre-loaded 500-order dataset or upload your own eBay Orders CSV directly in your browser.

## Demo

![eBay NL Sales Analyst Demo](assets/demo_screenshot.png)

## Features

- **Real eBay 82-Column CSV Ingestion**: Dynamically detects the `Sales Record Number` header row past top metadata/blank lines, cleans currency strings (`$49.99 -> 49.99`), normalizes dates to ISO `YYYY-MM-DD`, computes `net_item_revenue`, and derives `derived_category` from titles and SKUs.
- **PII Stripping at Ingestion**: Strips buyer PII columns (`Buyer Name`, `Buyer Email`, `Buyer Address 1/2`, `Ship To Name`, `Ship To Phone`, `Ship To Address 1/2`) before any database write.
- **Idempotent SQLite Upserts**: Keyed on `("Order Number", "Item Number")` so overlapping CSV uploads update existing records without duplicating rows.
- **Read-Only Self-Healing NL-to-SQL Agent**: Uses `gemini-3.5-flash-lite` grounded on live SQLite schema & distinct values, enforces strict `SELECT`-only validation, executes against a read-only SQLite URI connection, and retries up to 2 times on SQL errors.
- **Interactive Streamlit Dashboard**: Auto-seeds 500 synthetic orders on first launch, displays KPI cards, supports drag-and-drop CSV uploads, clickable sample questions, interactive charts/tables, and expandable generated SQL.
- **25-Question Evaluation Suite**: Benchmarks execution match accuracy and query latency across diverse analytics questions.

---

## Architecture Overview

```mermaid
flowchart LR
    A["eBay Orders CSV (82 cols)"] --> B["src/ingest.py\nHeader Detect + PII Strip\nClean Currency & ISO Dates\nDerive Category & Net Revenue"]
    B --> C[("SQLite (orders table)\nPK: Order Number + Item Number")]
    D["User Question (Streamlit UI)"] --> E["src/sql_agent.py\nSchema + Distinct Values Context\nGemini 3.5 Flash-Lite"]
    E --> F["Safety Validator\nSELECT-only + Read-Only URI"]
    F -->|SQL Error| E
    F --> C
    C --> G["DataFrame + Chart + NL Answer"]
```

---

## Project Structure

```text
ebay-nl-sales-analyst/
├── app.py                        # Streamlit dashboard & CSV upload UI
├── requirements.txt              # Python dependencies
├── .env.example                  # Environment variable template
├── .gitignore                    # Excludes *.db, .env, __pycache__/, private_data/
├── scripts/
│   └── generate_demo_csv.py      # Generates 500 synthetic 82-col eBay order rows
├── src/
│   ├── __init__.py
│   ├── schema.py                 # Canonical 82-column list, PII list, category rules
│   ├── ingest.py                 # CSV parser, PII stripper, cleaner, SQLite upserter
│   └── sql_agent.py              # Gemini NL-to-SQL agent, validator, self-healing loop
├── eval/
│   ├── run_eval.py               # 25-question benchmark for accuracy & latency
│   └── results.json              # Latest benchmark output
├── assets/
│   └── .gitkeep                  # Drop demo_screenshot.png here
├── tests/
│   └── test_pipeline.py          # Automated unit & integration tests
└── sample_data/
    └── demo_ebay_orders.csv      # Generated 500-row synthetic demo dataset
```

---

## Setup Instructions

1. **Create and activate a virtual environment**
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   ```

2. **Install dependencies**
   ```bash
   pip install -r requirements.txt
   ```

3. **Configure your Gemini API key**
   ```bash
   cp .env.example .env
   # Edit .env and set GEMINI_API_KEY=your_actual_key
   ```

4. **Run the Streamlit app**
   ```bash
   streamlit run app.py
   ```
   On first startup, the app automatically runs `scripts/generate_demo_csv.py` (if needed) and seeds `data/ebay_sales.db` with 500 synthetic orders.

5. **Run the evaluation benchmark**
   ```bash
   # Verify all 25 ground-truth SQL queries offline:
   python eval/run_eval.py --dry-run

   # Run full Gemini NL-to-SQL benchmark (requires GEMINI_API_KEY):
   python eval/run_eval.py
   ```

---

## Evaluation

Results from running `.venv/bin/python eval/run_eval.py --output eval/results.json` against the 500-row demo dataset ([eval/results.json](eval/results.json)):

| Metric | Value |
| :--- | :--- |
| Benchmark Size | 25 questions |
| Execution Match Accuracy | **100.00%** (**25/25**) |
| Valid Executable SQL Rate | **100.00%** (**25/25**) |
| Self-Healing Retries Used | 0/25 (0.00%) |
| Average Query Latency | **2.713s** |
