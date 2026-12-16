"""25-question NL-to-SQL evaluation benchmark measuring execution match accuracy and latency."""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, List, Optional, Tuple

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.generate_demo_csv import DEFAULT_OUTPUT_PATH as DEMO_CSV_PATH  # noqa: E402
from scripts.generate_demo_csv import generate_demo_csv  # noqa: E402
from src.ingest import DEFAULT_DB_PATH, get_row_count, ingest_csv  # noqa: E402
from src.sql_agent import SQLAgent, execute_readonly_sql  # noqa: E402


@dataclass(frozen=True)
class EvalCase:
    id: int
    question: str
    ground_truth_sql: str
    order_sensitive: bool = False


EVAL_BENCHMARK: List[EvalCase] = [
    EvalCase(
        1,
        "What is the total net item revenue across all orders?",
        "SELECT ROUND(SUM(net_item_revenue), 2) AS total_net_revenue FROM orders;",
    ),
    EvalCase(
        2,
        "What is the total gross revenue including tax (Total Price) across all orders?",
        'SELECT ROUND(SUM("Total Price"), 2) AS total_gross_revenue FROM orders;',
    ),
    EvalCase(
        3,
        "How many distinct orders are in the database?",
        'SELECT COUNT(DISTINCT "Order Number") AS total_orders FROM orders;',
    ),
    EvalCase(
        4,
        "How many total units were sold?",
        'SELECT SUM("Quantity") AS units_sold FROM orders;',
    ),
    EvalCase(
        5,
        "What is the average net item revenue per distinct order?",
        'SELECT ROUND(SUM(net_item_revenue) / COUNT(DISTINCT "Order Number"), 2) AS avg_order_value FROM orders;',
    ),
    EvalCase(
        6,
        "Which derived category generated the highest net item revenue? Return the category and revenue.",
        "SELECT derived_category, ROUND(SUM(net_item_revenue), 2) AS total_revenue "
        "FROM orders GROUP BY derived_category ORDER BY total_revenue DESC LIMIT 1;",
        order_sensitive=True,
    ),
    EvalCase(
        7,
        "Show net item revenue and distinct order count by derived category, ordered by revenue descending.",
        'SELECT derived_category, ROUND(SUM(net_item_revenue), 2) AS revenue, COUNT(DISTINCT "Order Number") AS order_count '
        "FROM orders GROUP BY derived_category ORDER BY revenue DESC;",
        order_sensitive=True,
    ),
    EvalCase(
        8,
        "Show total units sold for each derived category ordered from highest to lowest.",
        'SELECT derived_category, SUM("Quantity") AS units_sold '
        "FROM orders GROUP BY derived_category ORDER BY units_sold DESC;",
        order_sensitive=True,
    ),
    EvalCase(
        9,
        "Compare net item revenue and distinct order volume from Promoted Listings vs. organic sales.",
        'SELECT "Sold Via Promoted Listings", ROUND(SUM(net_item_revenue), 2) AS revenue, '
        'COUNT(DISTINCT "Order Number") AS order_count '
        'FROM orders GROUP BY "Sold Via Promoted Listings" ORDER BY revenue DESC;',
    ),
    EvalCase(
        10,
        "What percentage of distinct orders came from Promoted Listings?",
        'SELECT ROUND(100.0 * COUNT(DISTINCT CASE WHEN "Sold Via Promoted Listings" = \'Yes\' THEN "Order Number" END) '
        '/ COUNT(DISTINCT "Order Number"), 2) AS promoted_order_pct FROM orders;',
    ),
    EvalCase(
        11,
        "What are the top 10 SKUs (Custom Label) by total net item revenue?",
        'SELECT "Custom Label", ROUND(SUM(net_item_revenue), 2) AS total_revenue '
        'FROM orders GROUP BY "Custom Label" ORDER BY total_revenue DESC LIMIT 10;',
        order_sensitive=True,
    ),
    EvalCase(
        12,
        "What are the top 5 item titles by total units sold?",
        'SELECT "Item Title", SUM("Quantity") AS units_sold '
        'FROM orders GROUP BY "Item Title" ORDER BY units_sold DESC LIMIT 5;',
        order_sensitive=True,
    ),
    EvalCase(
        13,
        "Show the monthly net item revenue trend over the last 12 months ordered chronologically.",
        'SELECT strftime(\'%Y-%m\', "Sale Date") AS month, ROUND(SUM(net_item_revenue), 2) AS monthly_revenue '
        'FROM orders WHERE "Sale Date" >= date((SELECT MAX("Sale Date") FROM orders), \'-12 months\') '
        "GROUP BY month ORDER BY month ASC;",
        order_sensitive=True,
    ),
    EvalCase(
        14,
        "Which month (YYYY-MM) had the highest net item revenue? Return the month and revenue.",
        'SELECT strftime(\'%Y-%m\', "Sale Date") AS month, ROUND(SUM(net_item_revenue), 2) AS monthly_revenue '
        "FROM orders GROUP BY month ORDER BY monthly_revenue DESC LIMIT 1;",
        order_sensitive=True,
    ),
    EvalCase(
        15,
        "What are the top 5 Ship To States by distinct order volume?",
        'SELECT "Ship To State", COUNT(DISTINCT "Order Number") AS order_count '
        'FROM orders GROUP BY "Ship To State" ORDER BY order_count DESC LIMIT 5;',
        order_sensitive=True,
    ),
    EvalCase(
        16,
        "What are the top 5 Ship To States by total net item revenue?",
        'SELECT "Ship To State", ROUND(SUM(net_item_revenue), 2) AS total_revenue '
        'FROM orders GROUP BY "Ship To State" ORDER BY total_revenue DESC LIMIT 5;',
        order_sensitive=True,
    ),
    EvalCase(
        17,
        "Show distinct order count and net item revenue by Ship To Country ordered by revenue descending.",
        'SELECT "Ship To Country", COUNT(DISTINCT "Order Number") AS order_count, '
        "ROUND(SUM(net_item_revenue), 2) AS total_revenue "
        'FROM orders GROUP BY "Ship To Country" ORDER BY total_revenue DESC;',
        order_sensitive=True,
    ),
    EvalCase(
        18,
        "Show distinct order count and total shipping charges by Shipping Service ordered by order count descending.",
        'SELECT "Shipping Service", COUNT(DISTINCT "Order Number") AS order_count, '
        'ROUND(SUM("Shipping And Handling"), 2) AS total_shipping '
        'FROM orders GROUP BY "Shipping Service" ORDER BY order_count DESC;',
        order_sensitive=True,
    ),
    EvalCase(
        19,
        "How many distinct orders had free shipping (Shipping And Handling equal to 0)?",
        'SELECT COUNT(DISTINCT "Order Number") AS free_shipping_orders '
        'FROM orders WHERE "Shipping And Handling" = 0;',
    ),
    EvalCase(
        20,
        "What is the total eBay Collected Tax across all orders?",
        'SELECT ROUND(SUM("eBay Collected Tax"), 2) AS total_tax FROM orders;',
    ),
    EvalCase(
        21,
        "Show distinct order count by Payment Method ordered from highest to lowest.",
        'SELECT "Payment Method", COUNT(DISTINCT "Order Number") AS order_count '
        'FROM orders GROUP BY "Payment Method" ORDER BY order_count DESC;',
        order_sensitive=True,
    ),
    EvalCase(
        22,
        "What is the average number of days between Sale Date and Shipped On Date?",
        'SELECT ROUND(AVG(julianday("Shipped On Date") - julianday("Sale Date")), 2) AS avg_days_to_ship '
        'FROM orders WHERE "Sale Date" IS NOT NULL AND "Shipped On Date" IS NOT NULL;',
    ),
    EvalCase(
        23,
        "How many distinct orders contain more than one line item?",
        'SELECT COUNT(*) AS multi_item_orders FROM (SELECT "Order Number" FROM orders GROUP BY "Order Number" HAVING COUNT(*) > 1);',
    ),
    EvalCase(
        24,
        "What is the total net item revenue for Electronics orders sold via Promoted Listings?",
        'SELECT ROUND(SUM(net_item_revenue), 2) AS promoted_electronics_revenue '
        'FROM orders WHERE derived_category = \'Electronics\' AND "Sold Via Promoted Listings" = \'Yes\';',
    ),
    EvalCase(
        25,
        "What are the top 3 derived categories by average Sold For price?",
        'SELECT derived_category, ROUND(AVG("Sold For"), 2) AS avg_sold_for '
        "FROM orders GROUP BY derived_category ORDER BY avg_sold_for DESC LIMIT 3;",
        order_sensitive=True,
    ),
]


def _normalize_value(val: Any) -> Any:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return None
    if isinstance(val, bool):
        return int(val)
    if isinstance(val, (int, float)):
        return round(float(val), 2)
    text = str(val).strip()
    try:
        num = float(text)
        return round(num, 2)
    except ValueError:
        return text


def _df_to_normalized_rows(df: pd.DataFrame) -> List[Tuple[Any, ...]]:
    return [tuple(_normalize_value(cell) for cell in row) for row in df.itertuples(index=False, name=None)]


def results_match(gt_df: pd.DataFrame, pred_df: pd.DataFrame, order_sensitive: bool = False) -> bool:
    """Compare two query result DataFrames on normalized values (ignoring column alias names)."""
    if gt_df.shape != pred_df.shape:
        return False

    gt_rows = _df_to_normalized_rows(gt_df)
    pred_rows = _df_to_normalized_rows(pred_df)

    if order_sensitive:
        return gt_rows == pred_rows
    return sorted(gt_rows, key=str) == sorted(pred_rows, key=str)


def ensure_db(db_path: Path) -> None:
    if get_row_count(db_path) == 0:
        if not DEMO_CSV_PATH.exists():
            generate_demo_csv(DEMO_CSV_PATH, num_rows=500, seed=42)
        ingest_csv(DEMO_CSV_PATH, db_path=db_path)


def _ask_with_transient_backoff(agent: SQLAgent, question: str, max_api_retries: int = 4):
    """Retry transient Gemini API rate-limit (429) or availability (503) errors."""
    for attempt in range(max_api_retries + 1):
        try:
            return agent.ask(question, include_answer=False)
        except Exception as exc:
            msg = str(exc)
            is_transient = any(
                tok in msg for tok in ("503", "UNAVAILABLE", "429", "RESOURCE_EXHAUSTED")
            )
            if not is_transient or attempt >= max_api_retries:
                raise
            retry_match = re.search(r"retry in ([0-9]+(?:\.[0-9]+)?)s", msg, flags=re.IGNORECASE)
            wait_s = float(retry_match.group(1)) + 1.0 if retry_match else min(20.0, 4.0 * (attempt + 1))
            print(f"    Transient API error ({msg[:60]}...); backing off {wait_s:.1f}s...")
            time.sleep(wait_s)


def run_benchmark(
    db_path: Path = DEFAULT_DB_PATH,
    dry_run: bool = False,
    output_path: Optional[Path] = None,
    delay_seconds: float = 4.2,
) -> dict:
    ensure_db(db_path)

    records = []
    if dry_run:
        print(f"Running DRY-RUN verification of {len(EVAL_BENCHMARK)} ground-truth SQL queries against {db_path}...")
        for case in EVAL_BENCHMARK:
            t0 = time.perf_counter()
            df = execute_readonly_sql(case.ground_truth_sql, db_path=db_path)
            elapsed = round(time.perf_counter() - t0, 4)
            records.append(
                {
                    "id": case.id,
                    "question": case.question,
                    "rows": len(df),
                    "latency_seconds": elapsed,
                    "passed": True,
                }
            )
            print(f"  [{case.id:02d}] OK ({len(df)} rows, {elapsed:.4f}s) - {case.question}")

        summary = {
            "mode": "dry_run",
            "total_questions": len(EVAL_BENCHMARK),
            "ground_truth_valid": len(records),
            "avg_sqlite_latency_seconds": round(
                statistics.mean(r["latency_seconds"] for r in records), 4
            ),
            "results": records,
        }
        print(
            f"\nDry-run complete: {len(records)}/{len(EVAL_BENCHMARK)} ground-truth queries executed cleanly."
        )
        return summary

    agent = SQLAgent(db_path=db_path)
    matches = 0
    valid_sql_count = 0
    retried_count = 0
    latencies: List[float] = []

    print(f"Running {len(EVAL_BENCHMARK)}-question Gemini NL-to-SQL benchmark against {db_path}...")
    for idx, case in enumerate(EVAL_BENCHMARK):
        if idx > 0 and delay_seconds > 0:
            time.sleep(delay_seconds)
        gt_df = execute_readonly_sql(case.ground_truth_sql, db_path=db_path)
        try:
            res = _ask_with_transient_backoff(agent, case.question)
            valid_sql_count += 1
            if res.retries_used > 0:
                retried_count += 1
            latencies.append(res.latency_seconds)
            is_match = results_match(gt_df, res.df, order_sensitive=case.order_sensitive)
            if is_match:
                matches += 1
            status = "MATCH" if is_match else "MISMATCH"
            print(
                f"  [{case.id:02d}] {status} ({res.latency_seconds:.2f}s, retries={res.retries_used}) - {case.question}"
            )
            records.append(
                {
                    "id": case.id,
                    "question": case.question,
                    "match": is_match,
                    "valid_sql": True,
                    "retries_used": res.retries_used,
                    "latency_seconds": res.latency_seconds,
                    "predicted_sql": res.sql,
                    "ground_truth_sql": case.ground_truth_sql,
                }
            )
        except Exception as exc:
            print(f"  [{case.id:02d}] ERROR - {case.question}: {exc}")
            records.append(
                {
                    "id": case.id,
                    "question": case.question,
                    "match": False,
                    "valid_sql": False,
                    "error": str(exc),
                    "ground_truth_sql": case.ground_truth_sql,
                }
            )

    total = len(EVAL_BENCHMARK)
    exec_acc = round(100.0 * matches / total, 2)
    valid_rate = round(100.0 * valid_sql_count / total, 2)
    avg_latency = round(statistics.mean(latencies), 3) if latencies else 0.0

    summary = {
        "mode": "live",
        "total_questions": total,
        "execution_matches": matches,
        "execution_match_accuracy_pct": exec_acc,
        "valid_sql_rate_pct": valid_rate,
        "retried_queries": retried_count,
        "avg_latency_seconds": avg_latency,
        "results": records,
    }

    print("\n=== Benchmark Summary ===")
    print(f"Execution Match Accuracy : {matches}/{total} ({exec_acc:.2f}%)")
    print(f"Valid Executable SQL Rate: {valid_sql_count}/{total} ({valid_rate:.2f}%)")
    print(f"Self-Healing Retries Used: {retried_count}/{total}")
    print(f"Average Latency          : {avg_latency:.3f}s")

    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        print(f"Saved detailed results to: {output_path}")

    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Run 25-question NL-to-SQL benchmark.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH, help="SQLite DB path.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Verify all 25 ground-truth SQL queries offline without calling Gemini API.",
    )
    parser.add_argument("--output", type=Path, default=None, help="Optional JSON output path.")
    parser.add_argument(
        "--delay",
        type=float,
        default=4.2,
        help="Seconds to pause between live API queries to stay within RPM limits (default: 4.2).",
    )
    args = parser.parse_args()
    run_benchmark(
        db_path=args.db,
        dry_run=args.dry_run,
        output_path=args.output,
        delay_seconds=args.delay,
    )


if __name__ == "__main__":
    main()
