"""eBay Orders CSV ingestion, PII stripping, cleaning, and idempotent SQLite upsert."""

from __future__ import annotations

import csv
import io
import os
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, BinaryIO, Dict, Iterable, List, Optional, Sequence, TextIO, Tuple, Union

import pandas as pd

from src.schema import (
    CATEGORY_RULES,
    CURRENCY_COLUMNS,
    DATE_COLUMNS,
    INTEGER_COLUMNS,
    NUMERIC_RATE_COLUMNS,
    PII_COLUMNS,
    STORED_COLUMNS,
    get_sqlite_column_types,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = Path(os.getenv("EBAY_ANALYST_DB_PATH", str(PROJECT_ROOT / "data" / "ebay_sales.db")))

DATE_FORMATS: Tuple[str, ...] = (
    "%b-%d-%y",
    "%b-%d-%Y",
    "%Y-%m-%d",
    "%m/%d/%Y",
    "%m/%d/%y",
    "%b %d, %Y",
    "%B %d, %Y",
    "%b-%d-%y %H:%M:%S",
    "%b-%d-%Y %H:%M:%S",
    "%Y-%m-%d %H:%M:%S",
    "%m/%d/%Y %H:%M:%S",
)

TZ_SUFFIX_RE = re.compile(r"\s+(?:PST|PDT|MST|MDT|CST|CDT|EST|EDT|UTC|GMT)$", re.IGNORECASE)


@dataclass
class IngestStats:
    """Summary statistics from a CSV ingestion run."""

    rows_processed: int
    rows_added: int
    rows_updated: int
    total_rows_in_db: int
    pii_columns_stripped: List[str]


def _quote_ident(name: str) -> str:
    escaped = name.replace('"', '""')
    return f'"{escaped}"'


def _read_text_from_source(source: Union[str, Path, bytes, BinaryIO, TextIO]) -> str:
    if isinstance(source, (str, Path)):
        raw = Path(source).read_bytes()
    elif isinstance(source, bytes):
        raw = source
    else:
        if hasattr(source, "seek"):
            try:
                source.seek(0)
            except Exception:
                pass
        data = source.read()
        if isinstance(data, bytes):
            raw = data
        elif isinstance(data, str):
            return data.lstrip("\ufeff")
        else:
            raise TypeError(f"Unsupported CSV source payload type: {type(data)!r}")

    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(encoding).lstrip("\ufeff")
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace").lstrip("\ufeff")


def clean_currency(value: Any) -> float:
    """Parse an eBay currency string like '$1,234.56' or '($5.00)' into a float."""
    if value is None:
        return 0.0
    text = str(value).strip()
    if not text or text in {"--", "N/A", "na", "NaN", "nan", "None"}:
        return 0.0

    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative = True
        text = text[1:-1].strip()

    cleaned = re.sub(r"[^0-9.\-]", "", text)
    if not cleaned or cleaned in {"-", ".", "-."}:
        return 0.0
    try:
        amount = float(cleaned)
    except ValueError:
        return 0.0
    return round(-abs(amount) if negative else amount, 2)


def clean_rate(value: Any) -> float:
    """Parse a tax rate string like '8.25%' into a float."""
    if value is None:
        return 0.0
    text = str(value).strip().rstrip("%").strip()
    if not text or text in {"--", "N/A", "nan", "None"}:
        return 0.0
    try:
        return float(text)
    except ValueError:
        return 0.0


def clean_integer(value: Any) -> int:
    """Parse an integer field such as Quantity or Sales Record Number."""
    if value is None:
        return 0
    text = str(value).strip().replace(",", "")
    if not text or text in {"--", "N/A", "nan", "None"}:
        return 0
    try:
        return int(float(text))
    except ValueError:
        return 0


def parse_date_iso(value: Any) -> Optional[str]:
    """Parse an eBay date string into ISO YYYY-MM-DD format, or None if empty."""
    if value is None:
        return None
    text = str(value).strip()
    if not text or text in {"--", "N/A", "nan", "None"}:
        return None

    text = TZ_SUFFIX_RE.sub("", text).strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue

    parsed = pd.to_datetime(text, errors="coerce")
    if pd.isna(parsed):
        return None
    return parsed.strftime("%Y-%m-%d")


def derive_category(item_title: str, custom_label: str = "") -> str:
    """Derive a normalized product category from Item Title and Custom Label SKU."""
    sku_upper = (custom_label or "").strip().upper()
    title_lower = (item_title or "").strip().lower()
    combined = f"{title_lower} {sku_upper.lower()}"

    # 1. Check SKU prefix tokens (e.g. APP-JKT-001, FTW-SNK-101)
    sku_tokens = [tok for tok in re.split(r"[-_\s/]+", sku_upper) if tok]
    for category, sku_prefixes, _ in CATEGORY_RULES:
        if any(tok in sku_prefixes for tok in sku_tokens):
            return category

    # 2. Check keyword matches in title + SKU
    for category, _, keywords in CATEGORY_RULES:
        for kw in keywords:
            if re.search(rf"\b{re.escape(kw)}\b", combined):
                return category

    return "Other"


def parse_ebay_csv(source: Union[str, Path, bytes, BinaryIO, TextIO]) -> Tuple[pd.DataFrame, List[str]]:
    """
    Parse an eBay Orders Report CSV, locating the header row starting with
    'Sales Record Number', stripping PII, cleaning values, and adding derived columns.

    Returns (cleaned_dataframe, list_of_stripped_pii_columns).
    """
    text = _read_text_from_source(source)
    reader = csv.reader(io.StringIO(text))

    header: Optional[List[str]] = None
    raw_rows: List[List[str]] = []

    for row in reader:
        if header is None:
            if row and row[0].strip() == "Sales Record Number":
                header = [col.strip() for col in row]
            continue

        if not row or all(cell.strip() == "" for cell in row):
            continue
        # Normalize row length to match header (handles footer rows gracefully)
        if len(row) < len(header):
            row = row + [""] * (len(header) - len(row))
        elif len(row) > len(header):
            row = row[: len(header)]
        raw_rows.append(row)

    if header is None:
        raise ValueError("Could not locate header row starting with 'Sales Record Number'.")

    df = pd.DataFrame(raw_rows, columns=header)

    # Filter out footer/summary rows without valid Order Number and Item Number
    if "Order Number" not in df.columns or "Item Number" not in df.columns:
        raise ValueError("CSV is missing required 'Order Number' or 'Item Number' columns.")

    df["Order Number"] = df["Order Number"].astype(str).str.strip()
    df["Item Number"] = df["Item Number"].astype(str).str.strip()
    df = df[(df["Order Number"] != "") & (df["Item Number"] != "")].copy()

    # Strip PII columns immediately before any storage
    stripped_pii = [col for col in PII_COLUMNS if col in df.columns]
    df = df.drop(columns=stripped_pii, errors="ignore")

    # Ensure every expected stored raw column exists
    for col in STORED_COLUMNS:
        if col not in ("net_item_revenue", "derived_category") and col not in df.columns:
            df[col] = ""

    # Restrict strictly to STORED_COLUMNS (excluding computed ones until computed)
    raw_stored_cols = [c for c in STORED_COLUMNS if c not in ("net_item_revenue", "derived_category")]
    df = df[raw_stored_cols].copy()

    # Clean integer, currency, rate, and date columns
    for col in INTEGER_COLUMNS:
        if col in df.columns:
            df[col] = df[col].map(clean_integer)

    for col in CURRENCY_COLUMNS:
        if col in df.columns:
            df[col] = df[col].map(clean_currency)

    for col in NUMERIC_RATE_COLUMNS:
        if col in df.columns:
            df[col] = df[col].map(clean_rate)

    for col in DATE_COLUMNS:
        if col in df.columns:
            df[col] = df[col].map(parse_date_iso)

    # Trim whitespace on remaining text columns
    text_cols = [
        c
        for c in raw_stored_cols
        if c not in INTEGER_COLUMNS
        and c not in CURRENCY_COLUMNS
        and c not in NUMERIC_RATE_COLUMNS
        and c not in DATE_COLUMNS
    ]
    for col in text_cols:
        df[col] = df[col].fillna("").astype(str).str.strip()

    # Compute derived columns
    df["net_item_revenue"] = (df["Sold For"] + df["Shipping And Handling"]).round(2)
    df["derived_category"] = [
        derive_category(title, sku)
        for title, sku in zip(df["Item Title"], df["Custom Label"])
    ]

    # Deduplicate within the same upload batch on composite primary key
    df = df.drop_duplicates(subset=["Order Number", "Item Number"], keep="last").reset_index(drop=True)
    df = df[STORED_COLUMNS]

    return df, stripped_pii


def init_db(db_path: Union[str, Path] = DEFAULT_DB_PATH) -> Path:
    """Initialize the SQLite database and create the normalized orders table if needed."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    col_types = get_sqlite_column_types()
    col_defs: List[str] = []
    for col in STORED_COLUMNS:
        sql_type = col_types[col]
        if col in ("Order Number", "Item Number"):
            col_defs.append(f"{_quote_ident(col)} {sql_type} NOT NULL")
        else:
            col_defs.append(f"{_quote_ident(col)} {sql_type}")

    col_defs.append('PRIMARY KEY ("Order Number", "Item Number")')
    joined_defs = ",\n  ".join(col_defs)
    create_sql = f"CREATE TABLE IF NOT EXISTS orders (\n  {joined_defs}\n);"

    index_statements = [
        'CREATE INDEX IF NOT EXISTS idx_orders_sale_date ON orders ("Sale Date");',
        'CREATE INDEX IF NOT EXISTS idx_orders_category ON orders (derived_category);',
        'CREATE INDEX IF NOT EXISTS idx_orders_promoted ON orders ("Sold Via Promoted Listings");',
        'CREATE INDEX IF NOT EXISTS idx_orders_ship_state ON orders ("Ship To State");',
        'CREATE INDEX IF NOT EXISTS idx_orders_sku ON orders ("Custom Label");',
    ]

    with sqlite3.connect(path) as conn:
        conn.execute(create_sql)
        for idx_sql in index_statements:
            conn.execute(idx_sql)
        conn.commit()

    return path


def get_row_count(db_path: Union[str, Path] = DEFAULT_DB_PATH) -> int:
    """Return current number of rows in orders table (0 if DB/table does not exist)."""
    path = Path(db_path)
    if not path.exists():
        return 0
    try:
        with sqlite3.connect(path) as conn:
            cur = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='orders';"
            )
            if cur.fetchone() is None:
                return 0
            count = conn.execute("SELECT COUNT(*) FROM orders;").fetchone()[0]
            return int(count)
    except sqlite3.Error:
        return 0


def upsert_dataframe(
    df: pd.DataFrame,
    db_path: Union[str, Path] = DEFAULT_DB_PATH,
    pii_columns_stripped: Optional[List[str]] = None,
) -> IngestStats:
    """Idempotently upsert cleaned eBay order records into the orders SQLite table."""
    path = init_db(db_path)

    if df.empty:
        return IngestStats(
            rows_processed=0,
            rows_added=0,
            rows_updated=0,
            total_rows_in_db=get_row_count(path),
            pii_columns_stripped=pii_columns_stripped or [],
        )

    cols = list(STORED_COLUMNS)
    quoted_cols = ", ".join(_quote_ident(c) for c in cols)
    placeholders = ", ".join("?" for _ in cols)
    update_cols = [c for c in cols if c not in ("Order Number", "Item Number")]
    update_clause = ", ".join(f"{_quote_ident(c)} = excluded.{_quote_ident(c)}" for c in update_cols)

    upsert_sql = (
        f"INSERT INTO orders ({quoted_cols}) VALUES ({placeholders}) "
        f'ON CONFLICT("Order Number", "Item Number") DO UPDATE SET {update_clause};'
    )

    records: List[Tuple[Any, ...]] = []
    incoming_keys: List[Tuple[str, str]] = []
    for row in df[cols].itertuples(index=False, name=None):
        cleaned_row = tuple(None if (isinstance(v, float) and pd.isna(v)) else v for v in row)
        records.append(cleaned_row)
        order_idx = cols.index("Order Number")
        item_idx = cols.index("Item Number")
        incoming_keys.append((str(cleaned_row[order_idx]), str(cleaned_row[item_idx])))

    with sqlite3.connect(path) as conn:
        existing_keys = set(
            conn.execute('SELECT "Order Number", "Item Number" FROM orders;').fetchall()
        )
        rows_updated = sum(1 for k in incoming_keys if k in existing_keys)
        rows_added = len(incoming_keys) - rows_updated

        conn.executemany(upsert_sql, records)
        conn.commit()
        total_rows = int(conn.execute("SELECT COUNT(*) FROM orders;").fetchone()[0])

    return IngestStats(
        rows_processed=len(records),
        rows_added=rows_added,
        rows_updated=rows_updated,
        total_rows_in_db=total_rows,
        pii_columns_stripped=pii_columns_stripped or [],
    )


def ingest_csv(
    source: Union[str, Path, bytes, BinaryIO, TextIO],
    db_path: Union[str, Path] = DEFAULT_DB_PATH,
) -> IngestStats:
    """Parse an eBay Orders CSV and idempotently upsert its rows into SQLite."""
    df, stripped_pii = parse_ebay_csv(source)
    return upsert_dataframe(df, db_path=db_path, pii_columns_stripped=stripped_pii)
