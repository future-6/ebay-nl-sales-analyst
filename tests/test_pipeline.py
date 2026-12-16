"""End-to-end tests for CSV generation, ingestion, PII stripping, SQL safety, and eval."""

from __future__ import annotations

import csv
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app import ensure_database_initialized, fetch_kpis
from eval.run_eval import EVAL_BENCHMARK, results_match, run_benchmark
from scripts.generate_demo_csv import generate_demo_csv
from src.ingest import (
    clean_currency,
    derive_category,
    get_row_count,
    ingest_csv,
    parse_date_iso,
    parse_ebay_csv,
)
from src.schema import EBAY_82_COLUMNS, PII_COLUMNS
from src.sql_agent import (
    SQLAgent,
    SQLSafetyError,
    execute_readonly_sql,
    get_schema_context,
    validate_readonly_sql,
)


def test_generate_demo_csv_structure(tmp_path: Path) -> None:
    out_csv = tmp_path / "demo.csv"
    generate_demo_csv(output_path=out_csv, num_rows=500, seed=42)

    with out_csv.open("r", encoding="utf-8", newline="") as f:
        rows = list(csv.reader(f))

    assert rows[0][0] == "eBay-OrdersReport-Demo"
    assert rows[1] == []
    assert rows[2] == EBAY_82_COLUMNS
    assert len(rows[2]) == 82
    assert len(rows) == 503  # 2 metadata/blank + 1 header + 500 data rows


def test_cleaners_and_category_derivation() -> None:
    assert clean_currency("$49.99") == 49.99
    assert clean_currency("$1,234.50") == 1234.50
    assert clean_currency("($15.25)") == -15.25
    assert clean_currency("--") == 0.0

    assert parse_date_iso("Dec-15-26") == "2026-12-15"
    assert parse_date_iso("12/15/2026") == "2026-12-15"
    assert parse_date_iso("2026-01-05") == "2026-01-05"
    assert parse_date_iso("Dec-15-26 14:32:10 PST") == "2026-12-15"
    assert parse_date_iso("--") is None

    assert derive_category("Nike Air Max Sneakers", "FTW-SNK-101") == "Footwear"
    assert derive_category("Patagonia Fleece Jacket", "APP-JKT-001") == "Apparel"
    assert derive_category("Sony WH-1000XM5 Headphones", "ELC-AUD-201") == "Electronics"
    assert derive_category("Osprey Commuter Backpack", "ACC-BAG-301") == "Accessories"
    assert derive_category("Breville Espresso Coffee Maker", "HOM-KIT-401") == "Home & Garden"
    assert derive_category("Pokemon Booster Bundle", "COL-TRD-501") == "Collectibles"


def test_ingest_strips_pii_and_upserts_idempotently(tmp_path: Path) -> None:
    csv_path = tmp_path / "demo.csv"
    db_path = tmp_path / "test_sales.db"
    generate_demo_csv(output_path=csv_path, num_rows=50, seed=7)

    df, stripped = parse_ebay_csv(csv_path)
    assert len(df) == 50
    assert set(stripped) == set(PII_COLUMNS)
    for pii_col in PII_COLUMNS:
        assert pii_col not in df.columns

    # Verify computed columns
    assert (df["net_item_revenue"] == (df["Sold For"] + df["Shipping And Handling"]).round(2)).all()
    assert set(df["derived_category"]).issubset(
        {"Apparel", "Footwear", "Electronics", "Accessories", "Home & Garden", "Collectibles", "Other"}
    )

    # First ingest: 50 added, 0 updated
    stats1 = ingest_csv(csv_path, db_path=db_path)
    assert stats1.rows_added == 50
    assert stats1.rows_updated == 0
    assert stats1.total_rows_in_db == 50

    # Verify SQLite columns exclude PII
    with sqlite3.connect(db_path) as conn:
        cols = [r[1] for r in conn.execute("PRAGMA table_info(orders);").fetchall()]
    for pii_col in PII_COLUMNS:
        assert pii_col not in cols

    # Second ingest of exact same CSV: 0 added, 50 updated, still 50 total
    stats2 = ingest_csv(csv_path, db_path=db_path)
    assert stats2.rows_added == 0
    assert stats2.rows_updated == 50
    assert stats2.total_rows_in_db == 50

    # Overlapping CSV: modify 1 existing row and add 1 new row
    with csv_path.open("r", encoding="utf-8", newline="") as f:
        rows = list(csv.reader(f))
    header = rows[2]
    sold_for_idx = header.index("Sold For")
    order_idx = header.index("Order Number")
    item_idx = header.index("Item Number")

    overlap_rows = rows[:4]  # metadata + blank + header + row 1
    overlap_rows[3] = list(overlap_rows[3])
    overlap_rows[3][sold_for_idx] = "$999.99"

    new_row = list(rows[4])
    new_row[order_idx] = "99-99999-99999"
    new_row[item_idx] = "299999999999"
    overlap_rows.append(new_row)

    overlap_csv = tmp_path / "overlap.csv"
    with overlap_csv.open("w", encoding="utf-8", newline="") as f:
        csv.writer(f).writerows(overlap_rows)

    stats3 = ingest_csv(overlap_csv, db_path=db_path)
    assert stats3.rows_added == 1
    assert stats3.rows_updated == 1
    assert stats3.total_rows_in_db == 51


def test_sql_safety_validator() -> None:
    # Valid queries
    assert validate_readonly_sql("SELECT COUNT(*) FROM orders;").startswith("SELECT")
    assert validate_readonly_sql("```sql\nWITH x AS (SELECT 1) SELECT * FROM x\n```").startswith("WITH")
    assert "REPLACE" in validate_readonly_sql(
        'SELECT REPLACE("Shipping Service", \'USPS\', \'UPS\') FROM orders'
    )
    assert "Drop" in validate_readonly_sql(
        'SELECT * FROM orders WHERE "Item Title" LIKE \'%Drop%\''
    )

    # Blocked queries
    bad_queries = [
        "",
        "DROP TABLE orders;",
        "DELETE FROM orders;",
        "UPDATE orders SET \"Sold For\" = 0;",
        "INSERT INTO orders (\"Order Number\", \"Item Number\") VALUES ('1', '2');",
        "ALTER TABLE orders ADD COLUMN x TEXT;",
        "PRAGMA table_info(orders);",
        "ATTACH DATABASE '/tmp/x.db' AS x;",
        "SELECT * FROM orders; DROP TABLE orders;",
        "WITH t AS (SELECT 1) DELETE FROM orders;",
        "REPLACE INTO orders (\"Order Number\", \"Item Number\") VALUES ('1', '2');",
    ]
    for q in bad_queries:
        with pytest.raises(SQLSafetyError):
            validate_readonly_sql(q)


def test_schema_context_and_self_healing_agent(tmp_path: Path) -> None:
    csv_path = tmp_path / "demo.csv"
    db_path = tmp_path / "agent.db"
    generate_demo_csv(output_path=csv_path, num_rows=40, seed=11)
    ingest_csv(csv_path, db_path=db_path)

    ctx = get_schema_context(db_path)
    assert "derived_category" in ctx
    assert "Shipping Service" in ctx
    assert "Sold Via Promoted Listings" in ctx

    # Mock Gemini client: 1st returns bad column, 2nd returns valid SQL, 3rd summarizes answer
    mock_client = MagicMock()
    mock_client.models.generate_content.side_effect = [
        SimpleNamespace(text='{"sql": "SELECT nonexistent_col FROM orders"}'),
        SimpleNamespace(text='{"sql": "SELECT COUNT(*) AS cnt FROM orders"}'),
        SimpleNamespace(text="There are 40 orders in the database."),
    ]

    agent = SQLAgent(db_path=db_path, api_key="test-key", max_retries=2)
    agent._client = mock_client

    result = agent.ask("How many rows are in orders?", include_answer=True)
    assert result.attempts == 2
    assert result.retries_used == 1
    assert len(result.error_history) == 1
    assert "no such column" in result.error_history[0].lower()
    assert int(result.df.iloc[0]["cnt"]) == 40
    assert "40 orders" in result.answer

    # Verify max_retries exceeded raises RuntimeError
    mock_fail_client = MagicMock()
    mock_fail_client.models.generate_content.side_effect = [
        SimpleNamespace(text='{"sql": "DROP TABLE orders"}'),
        SimpleNamespace(text='{"sql": "SELECT bad_col FROM orders"}'),
        SimpleNamespace(text='{"sql": "SELECT still_bad FROM orders"}'),
    ]
    failing_agent = SQLAgent(db_path=db_path, api_key="test-key", max_retries=2)
    failing_agent._client = mock_fail_client
    with pytest.raises(RuntimeError, match="after 3 attempts"):
        failing_agent.ask("Fail test", include_answer=False)


def test_eval_dry_run_and_app_helpers(tmp_path: Path) -> None:
    demo_csv = tmp_path / "demo_500.csv"
    db_path = tmp_path / "app.db"

    stats = ensure_database_initialized(db_path=db_path, demo_csv_path=demo_csv)
    assert stats is not None
    assert stats.rows_added == 500
    assert get_row_count(db_path) == 500

    # Calling again is a no-op
    assert ensure_database_initialized(db_path=db_path, demo_csv_path=demo_csv) is None

    kpis = fetch_kpis(db_path)
    assert kpis["gross_revenue"] > 0
    assert kpis["total_orders"] > 0
    assert kpis["units_sold"] >= 500
    assert 0.0 < kpis["promoted_revenue_share"] < 100.0

    # Run 25-question benchmark dry-run
    assert len(EVAL_BENCHMARK) == 25
    summary = run_benchmark(db_path=db_path, dry_run=True)
    assert summary["ground_truth_valid"] == 25

    # Verify results_match helper
    df1 = execute_readonly_sql("SELECT derived_category, COUNT(*) AS n FROM orders GROUP BY derived_category", db_path)
    df2 = execute_readonly_sql(
        "SELECT derived_category AS cat, COUNT(*) AS total FROM orders GROUP BY derived_category ORDER BY cat DESC",
        db_path,
    )
    assert results_match(df1, df2, order_sensitive=False)
