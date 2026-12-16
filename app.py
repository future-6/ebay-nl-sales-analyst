"""Streamlit UI for eBay NL Sales Analyst."""

from __future__ import annotations

import hashlib
import os
import sqlite3
from pathlib import Path
from typing import Dict, Optional

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

from scripts.generate_demo_csv import DEFAULT_OUTPUT_PATH as DEMO_CSV_PATH
from scripts.generate_demo_csv import generate_demo_csv
from src.ingest import DEFAULT_DB_PATH, IngestStats, get_row_count, ingest_csv
from src.sql_agent import AgentResult, SQLAgent

load_dotenv()

SAMPLE_QUESTIONS = [
    "Which derived category generated the highest revenue?",
    "Compare revenue and order volume from Promoted Listings vs. organic sales",
    "Top 10 SKUs by total revenue",
    "Monthly revenue trend over the last 12 months",
    "Top 5 states by order volume",
]


def ensure_database_initialized(
    db_path: Path = DEFAULT_DB_PATH,
    demo_csv_path: Path = DEMO_CSV_PATH,
) -> Optional[IngestStats]:
    """Generate demo CSV and seed SQLite if the orders table is currently empty."""
    if get_row_count(db_path) > 0:
        return None
    if not demo_csv_path.exists():
        generate_demo_csv(output_path=demo_csv_path, num_rows=500, seed=42)
    return ingest_csv(demo_csv_path, db_path=db_path)


def fetch_kpis(db_path: Path = DEFAULT_DB_PATH) -> Dict[str, float]:
    """Query top-level KPI metrics from SQLite."""
    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as conn:
        row = conn.execute(
            """
            SELECT
                COALESCE(SUM("Total Price"), 0.0) AS gross_revenue,
                COALESCE(SUM(net_item_revenue), 0.0) AS net_revenue,
                COUNT(DISTINCT "Order Number") AS total_orders,
                COALESCE(SUM("Quantity"), 0) AS units_sold,
                COALESCE(
                    SUM(CASE WHEN "Sold Via Promoted Listings" = 'Yes' THEN "Total Price" ELSE 0.0 END),
                    0.0
                ) AS promoted_revenue,
                COUNT(DISTINCT CASE WHEN "Sold Via Promoted Listings" = 'Yes' THEN "Order Number" END) AS promoted_orders,
                MIN("Sale Date") AS min_date,
                MAX("Sale Date") AS max_date
            FROM orders;
            """
        ).fetchone()

    gross_rev, net_rev, total_orders, units_sold, promo_rev, promo_orders, min_dt, max_dt = row
    promo_rev_share = (promo_rev / gross_rev * 100.0) if gross_rev else 0.0
    promo_order_share = (promo_orders / total_orders * 100.0) if total_orders else 0.0

    return {
        "gross_revenue": float(gross_rev),
        "net_revenue": float(net_rev),
        "total_orders": int(total_orders),
        "units_sold": int(units_sold),
        "promoted_revenue_share": float(promo_rev_share),
        "promoted_order_share": float(promo_order_share),
        "min_date": min_dt or "N/A",
        "max_date": max_dt or "N/A",
    }


def render_results_chart(df: pd.DataFrame) -> None:
    """Render an interactive chart when query results are well-suited for visualization."""
    if df.empty or len(df) < 2 or len(df.columns) < 2:
        return

    numeric_cols = df.select_dtypes(include=["number"]).columns.tolist()
    non_numeric_cols = [c for c in df.columns if c not in numeric_cols]
    if not numeric_cols or not non_numeric_cols:
        return

    x_col = non_numeric_cols[0]
    y_col = numeric_cols[0]
    if df[x_col].nunique() < 2 or len(df) > 36:
        return

    chart_df = df[[x_col, y_col]].copy().set_index(x_col)
    x_lower = x_col.lower()
    if any(tok in x_lower for tok in ("month", "date", "week", "year")):
        st.line_chart(chart_df, use_container_width=True)
    else:
        st.bar_chart(chart_df, use_container_width=True)


def main() -> None:
    st.set_page_config(
        page_title="eBay NL Sales Analyst",
        page_icon="📊",
        layout="wide",
    )

    init_stats = ensure_database_initialized()
    if init_stats is not None:
        st.session_state["init_banner"] = (
            f"Initialized demo database with {init_stats.rows_added} synthetic eBay orders "
            f"(stripped {len(init_stats.pii_columns_stripped)} PII columns)."
        )

    # Sidebar: CSV upload & database status
    with st.sidebar:
        st.header("Data Ingestion")
        st.caption(
            "Upload any eBay Orders Report CSV. Buyer PII (names, emails, addresses, phones) "
            "is stripped automatically before storage."
        )
        uploaded_file = st.file_uploader(
            "Upload eBay Orders CSV",
            type=["csv"],
            help="Supports raw eBay Orders Report exports with top metadata rows.",
        )

        if uploaded_file is not None:
            file_bytes = uploaded_file.getvalue()
            file_hash = hashlib.sha256(file_bytes).hexdigest()
            if st.session_state.get("last_uploaded_hash") != file_hash:
                try:
                    stats = ingest_csv(file_bytes, db_path=DEFAULT_DB_PATH)
                    st.session_state["last_uploaded_hash"] = file_hash
                    st.session_state["last_ingest_stats"] = stats
                    st.session_state["last_ingest_name"] = uploaded_file.name
                except Exception as exc:
                    st.error(f"CSV ingestion failed: {exc}")

        if "last_ingest_stats" in st.session_state:
            s: IngestStats = st.session_state["last_ingest_stats"]
            fname = st.session_state.get("last_ingest_name", "uploaded.csv")
            st.success(f"Ingested **{fname}**")
            c1, c2 = st.columns(2)
            c1.metric("Rows Added", f"{s.rows_added:,}")
            c2.metric("Rows Updated", f"{s.rows_updated:,}")
            st.caption(
                f"Processed {s.rows_processed:,} rows | Total DB rows: {s.total_rows_in_db:,} | "
                f"PII stripped: {len(s.pii_columns_stripped)} cols"
            )

        st.divider()
        st.header("Configuration")
        env_key = os.getenv("GEMINI_API_KEY", "").strip()
        api_key_input = st.text_input(
            "Gemini API Key (optional override)",
            value="",
            type="password",
            help="Uses GEMINI_API_KEY from .env by default.",
        )
        effective_api_key = api_key_input.strip() or env_key
        if effective_api_key:
            st.caption("Gemini API key configured (`gemini-3.5-flash-lite`).")
        else:
            st.warning("Set `GEMINI_API_KEY` in `.env` or enter a key above to run NL queries.")

        kpis = fetch_kpis(DEFAULT_DB_PATH)
        st.divider()
        st.subheader("Database Summary")
        st.caption(f"SQLite rows: **{get_row_count(DEFAULT_DB_PATH):,}**")
        st.caption(f"Date range: **{kpis['min_date']}** to **{kpis['max_date']}**")

    # Main header
    st.title("eBay Natural-Language Sales Analyst")
    st.markdown(
        "Ask business questions about your eBay orders in plain English. "
        "Powered by **Gemini 3.5 Flash-Lite**, **SQLite**, and **read-only SQL verification**."
    )

    if "init_banner" in st.session_state:
        st.info(st.session_state.pop("init_banner"))

    # Top KPI cards
    k1, k2, k3, k4 = st.columns(4)
    k1.metric(
        "Total Gross Revenue",
        f"${kpis['gross_revenue']:,.2f}",
        help=f"Net item revenue (excl. tax): ${kpis['net_revenue']:,.2f}",
    )
    k2.metric("Total Orders", f"{kpis['total_orders']:,}")
    k3.metric("Units Sold", f"{kpis['units_sold']:,}")
    k4.metric(
        "Promoted Listings Share",
        f"{kpis['promoted_revenue_share']:.1f}%",
        help=f"{kpis['promoted_order_share']:.1f}% of distinct orders sold via Promoted Listings",
    )

    st.divider()

    # Sample questions
    st.subheader("Sample Questions")
    if "active_question" not in st.session_state:
        st.session_state["active_question"] = ""

    cols = st.columns(len(SAMPLE_QUESTIONS))
    for idx, sample_q in enumerate(SAMPLE_QUESTIONS):
        if cols[idx].button(sample_q, key=f"sample_q_{idx}", use_container_width=True):
            st.session_state["active_question"] = sample_q
            st.session_state["run_query_now"] = True

    with st.form("nl_query_form", clear_on_submit=False):
        question_input = st.text_input(
            "Ask a question about your eBay sales:",
            value=st.session_state.get("active_question", ""),
            placeholder="e.g., What is the average order value by shipping service?",
        )
        submitted = st.form_submit_button("Analyze", type="primary")

    if submitted:
        st.session_state["active_question"] = question_input.strip()
        st.session_state["run_query_now"] = True

    if st.session_state.pop("run_query_now", False):
        query_text = st.session_state.get("active_question", "").strip()
        if not query_text:
            st.warning("Please enter a question.")
        elif not effective_api_key:
            st.error(
                "Missing `GEMINI_API_KEY`. Add it to your `.env` file or enter it in the sidebar."
            )
        else:
            agent = SQLAgent(db_path=DEFAULT_DB_PATH, api_key=effective_api_key)
            with st.spinner("Translating question to SQL & querying SQLite..."):
                try:
                    result = agent.ask(query_text, include_answer=True)
                    st.session_state["last_result"] = result
                except Exception as exc:
                    st.error(f"Query failed: {exc}")

    last_result: Optional[AgentResult] = st.session_state.get("last_result")
    if last_result is not None:
        st.subheader("Answer")
        st.markdown(last_result.answer)
        st.caption(
            f"Completed in {last_result.latency_seconds:.2f}s "
            f"(attempts: {last_result.attempts}, retries: {last_result.retries_used})"
        )

        render_results_chart(last_result.df)

        st.subheader("Results Table")
        st.dataframe(last_result.df, use_container_width=True, hide_index=True)

        with st.expander("View Generated SQL"):
            st.code(last_result.sql, language="sql")


if __name__ == "__main__":
    main()
