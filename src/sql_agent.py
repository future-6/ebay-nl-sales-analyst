"""Natural-language to read-only SQLite SQL agent powered by Gemini (google-genai)."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

import pandas as pd
from dotenv import load_dotenv

from src.ingest import DEFAULT_DB_PATH

MODEL_NAME = "gemini-3.5-flash-lite"

FORBIDDEN_KEYWORDS = {
    "DROP",
    "DELETE",
    "UPDATE",
    "INSERT",
    "ALTER",
    "PRAGMA",
    "CREATE",
    "TRUNCATE",
    "ATTACH",
    "DETACH",
    "VACUUM",
    "REINDEX",
    "EXEC",
    "EXECUTE",
    "GRANT",
    "REVOKE",
    "COMMIT",
    "ROLLBACK",
    "BEGIN",
    "SAVEPOINT",
    "RELEASE",
}


class SQLSafetyError(ValueError):
    """Raised when generated SQL violates read-only SELECT-only constraints."""


@dataclass
class AgentResult:
    """Result of executing a natural-language analytics query."""

    question: str
    sql: str
    df: pd.DataFrame
    answer: str
    attempts: int
    retries_used: int
    latency_seconds: float
    error_history: List[str] = field(default_factory=list)


def _strip_sql_fences(raw: str) -> str:
    text = raw.strip()
    fence_match = re.search(r"```(?:sql)?\s*(.*?)```", text, flags=re.IGNORECASE | re.DOTALL)
    if fence_match:
        return fence_match.group(1).strip()
    return text


def _strip_comments_and_literals(sql: str) -> str:
    """
    Replace SQL string literals ('...'), double-quoted identifiers ("..."),
    backtick identifiers (`...`), and SQL comments (--..., /*...*/) with spaces
    so keyword & semicolon validation only inspects SQL syntax tokens.
    """
    out: List[str] = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        # Line comment
        if ch == "-" and i + 1 < n and sql[i + 1] == "-":
            i += 2
            while i < n and sql[i] != "\n":
                i += 1
            out.append(" ")
        # Block comment
        elif ch == "/" and i + 1 < n and sql[i + 1] == "*":
            i += 2
            while i + 1 < n and not (sql[i] == "*" and sql[i + 1] == "/"):
                i += 1
            i += 2
            out.append(" ")
        # Single-quoted string literal
        elif ch == "'":
            out.append(" ")
            i += 1
            while i < n:
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
        # Double-quoted identifier
        elif ch == '"':
            out.append(" ")
            i += 1
            while i < n:
                if sql[i] == '"':
                    if i + 1 < n and sql[i + 1] == '"':
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
        # Backtick identifier
        elif ch == "`":
            out.append(" ")
            i += 1
            while i < n and sql[i] != "`":
                i += 1
            i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def validate_readonly_sql(sql: str) -> str:
    """
    Validate that SQL is a single read-only SELECT (or WITH ... SELECT) statement.
    Returns cleaned SQL without trailing semicolons, or raises SQLSafetyError.
    """
    cleaned = _strip_sql_fences(sql).strip()
    if not cleaned:
        raise SQLSafetyError("Empty SQL query generated.")

    unquoted = _strip_comments_and_literals(cleaned).strip()
    if not unquoted:
        raise SQLSafetyError("SQL query contains no executable tokens.")

    # Disallow multiple SQL statements; allow optional single trailing semicolon
    if ";" in unquoted:
        stripped_semi = unquoted.rstrip()
        if stripped_semi.endswith(";"):
            without_last = stripped_semi[:-1]
            if ";" in without_last:
                raise SQLSafetyError("Multiple SQL statements are not allowed.")
        else:
            raise SQLSafetyError("Multiple SQL statements are not allowed.")

    cleaned_no_semi = cleaned.rstrip().rstrip(";").strip()
    unquoted_no_semi = unquoted.rstrip().rstrip(";").strip()

    first_token_match = re.match(r"^\s*\(*\s*([A-Za-z_]+)", unquoted_no_semi)
    if not first_token_match:
        raise SQLSafetyError("Unable to determine SQL statement type.")

    first_kw = first_token_match.group(1).upper()
    if first_kw not in {"SELECT", "WITH"}:
        raise SQLSafetyError(f"Only SELECT queries are permitted (got '{first_kw}').")

    tokens = re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", unquoted_no_semi.upper())
    for tok in tokens:
        if tok in FORBIDDEN_KEYWORDS:
            raise SQLSafetyError(f"Forbidden SQL keyword detected: '{tok}'.")

    # Block REPLACE INTO / OR REPLACE while allowing SQLite's REPLACE(x, y, z) function
    if re.search(r"\b(?:OR\s+REPLACE|REPLACE\s+INTO)\b", unquoted_no_semi, flags=re.IGNORECASE):
        raise SQLSafetyError("Forbidden SQL statement 'REPLACE' detected.")

    return cleaned_no_semi


def get_schema_context(db_path: Union[str, Path] = DEFAULT_DB_PATH) -> str:
    """
    Extract SQLite table schema for `orders` and sample distinct values for key
    categorical columns to ground Gemini SQL generation.
    """
    path = Path(db_path)
    if not path.exists():
        raise FileNotFoundError(f"SQLite database not found at {path}")

    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
        cols_info = conn.execute("PRAGMA table_info(orders);").fetchall()
        if not cols_info:
            raise RuntimeError("Table 'orders' does not exist or has no columns.")

        row_count = conn.execute("SELECT COUNT(*) FROM orders;").fetchone()[0]
        min_date, max_date = conn.execute(
            'SELECT MIN("Sale Date"), MAX("Sale Date") FROM orders WHERE "Sale Date" IS NOT NULL;'
        ).fetchone()

        distinct_samples: Dict[str, List[str]] = {}
        for col in (
            "derived_category",
            "Shipping Service",
            "Sold Via Promoted Listings",
            "Ship To Country",
            "Payment Method",
        ):
            rows = conn.execute(
                f'SELECT DISTINCT "{col}" FROM orders '
                f'WHERE "{col}" IS NOT NULL AND TRIM("{col}") != "" '
                f'ORDER BY "{col}" LIMIT 25;'
            ).fetchall()
            distinct_samples[col] = [str(r[0]) for r in rows]

        top_states = [
            str(r[0])
            for r in conn.execute(
                'SELECT "Ship To State" FROM orders '
                'WHERE "Ship To State" != "" '
                'GROUP BY "Ship To State" ORDER BY COUNT(*) DESC LIMIT 15;'
            ).fetchall()
        ]

    schema_lines = [f'  "{row[1]}" {row[2]}' for row in cols_info]
    distinct_lines = [
        f'  - "{col}": {vals}' for col, vals in distinct_samples.items()
    ]
    distinct_lines.append(f'  - "Ship To State" (top values): {top_states}')

    context = (
        f"Table: orders (rows: {row_count}, Sale Date range: {min_date} to {max_date})\n"
        f"Primary Key: (\"Order Number\", \"Item Number\")\n"
        f"Columns:\n" + "\n".join(schema_lines) + "\n\n"
        f"Sample Distinct Values:\n" + "\n".join(distinct_lines) + "\n\n"
        "Important Business Definitions & SQLite Rules:\n"
        "- Always double-quote column names that contain spaces (e.g. \"Sold For\", \"Order Number\", \"Sale Date\").\n"
        "- Revenue definitions: `net_item_revenue` = \"Sold For\" + \"Shipping And Handling\" (use this for item/net sales revenue unless the user explicitly asks for gross total including tax, which is \"Total Price\").\n"
        "- Order count: Use `COUNT(DISTINCT \"Order Number\")` for total orders (one order can have multiple line items), and `SUM(\"Quantity\")` for units sold.\n"
        "- Dates are stored as ISO strings `YYYY-MM-DD` (e.g. '2026-12-15'). Use `strftime('%Y-%m', \"Sale Date\")` for monthly groupings.\n"
        "- \"last 12 months\" or \"past 12 months\" should be anchored to `MAX(\"Sale Date\")` in the table, e.g. `\"Sale Date\" >= date((SELECT MAX(\"Sale Date\") FROM orders), '-12 months')`.\n"
        "- Return ONLY a single read-only SQLite SELECT (or WITH ... SELECT) query."
    )
    return context


def execute_readonly_sql(
    sql: str,
    db_path: Union[str, Path] = DEFAULT_DB_PATH,
) -> pd.DataFrame:
    """Validate and execute a read-only SQL query against the SQLite database."""
    safe_sql = validate_readonly_sql(sql)
    path = Path(db_path)
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
        df = pd.read_sql_query(safe_sql, conn)
    return df


def _extract_sql_from_model_output(text: str) -> str:
    stripped = text.strip()
    try:
        payload = json.loads(stripped)
        if isinstance(payload, dict) and "sql" in payload:
            return str(payload["sql"]).strip()
    except json.JSONDecodeError:
        pass

    json_match = re.search(r"\{.*\}", stripped, flags=re.DOTALL)
    if json_match:
        try:
            payload = json.loads(json_match.group(0))
            if isinstance(payload, dict) and "sql" in payload:
                return str(payload["sql"]).strip()
        except json.JSONDecodeError:
            pass

    return _strip_sql_fences(stripped)


class SQLAgent:
    """Gemini-powered natural-language to SQLite SQL analyst with self-healing retries."""

    def __init__(
        self,
        db_path: Union[str, Path] = DEFAULT_DB_PATH,
        api_key: Optional[str] = None,
        model: str = MODEL_NAME,
        max_retries: int = 2,
    ) -> None:
        load_dotenv()
        self.db_path = Path(db_path)
        self.api_key = api_key or os.getenv("GEMINI_API_KEY", "").strip()
        self.model = model
        self.max_retries = max_retries
        self._client = None

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        if not self.api_key:
            raise RuntimeError(
                "GEMINI_API_KEY is not set. Add it to your .env file or environment variables."
            )
        from google import genai  # Lazy import so offline/dry-run tests don't require API key

        self._client = genai.Client(api_key=self.api_key)
        return self._client

    def _generate_sql_attempt(
        self,
        question: str,
        schema_context: str,
        prior_sql: Optional[str] = None,
        prior_error: Optional[str] = None,
    ) -> str:
        from google.genai import types

        client = self._get_client()

        system_instruction = (
            "You are an expert eBay e-commerce data analyst and SQLite SQL engineer. "
            "Translate the user's business question into a single accurate, read-only SQLite SELECT query.\n"
            "Respond strictly as JSON with a single key: {\"sql\": \"...\"}."
        )

        if prior_sql and prior_error:
            user_prompt = (
                f"{schema_context}\n\n"
                f"User Question: {question}\n\n"
                f"Your previous SQL query failed:\n```sql\n{prior_sql}\n```\n\n"
                f"Error message:\n{prior_error}\n\n"
                "Fix the SQL query so it executes cleanly in SQLite, obeys all read-only rules "
                "(SELECT only), and accurately answers the question. Return JSON {\"sql\": \"...\"}."
            )
        else:
            user_prompt = (
                f"{schema_context}\n\n"
                f"User Question: {question}\n\n"
                "Generate the SQLite SELECT query to answer this question. "
                "Return JSON {\"sql\": \"...\"}."
            )

        response = client.models.generate_content(
            model=self.model,
            contents=user_prompt,
            config=types.GenerateContentConfig(
                system_instruction=system_instruction,
                temperature=0.0,
                response_mime_type="application/json",
            ),
        )
        raw_text = response.text or ""
        return _extract_sql_from_model_output(raw_text)

    def _summarize_answer(self, question: str, sql: str, df: pd.DataFrame) -> str:
        if df.empty:
            return "The query executed successfully, but no matching records were found."

        try:
            from google.genai import types

            client = self._get_client()
            preview = df.head(25).to_csv(index=False)
            prompt = (
                f"Question: {question}\n\n"
                f"SQL Executed:\n{sql}\n\n"
                f"Query Results (first {min(len(df), 25)} of {len(df)} rows):\n{preview}\n\n"
                "Provide a concise, accurate business summary (2-4 sentences) answering the question "
                "using ONLY the numbers and facts in the query results. Format currency as $X,XXX.XX."
            )
            response = client.models.generate_content(
                model=self.model,
                contents=prompt,
                config=types.GenerateContentConfig(temperature=0.2),
            )
            if response.text and response.text.strip():
                return response.text.strip()
        except Exception:
            pass

        # Deterministic fallback summary
        if len(df) == 1 and len(df.columns) == 1:
            val = df.iloc[0, 0]
            return f"Result ({df.columns[0]}): **{val}**"
        return f"Returned **{len(df)}** rows across **{len(df.columns)}** columns."

    def ask(self, question: str, include_answer: bool = True) -> AgentResult:
        """
        Translate a natural-language question into SQL, validate & execute it with
        self-healing retries (up to max_retries), and optionally synthesize an NL answer.
        """
        start_time = time.perf_counter()
        schema_context = get_schema_context(self.db_path)

        last_sql = ""
        last_error: Optional[str] = None
        error_history: List[str] = []

        for attempt in range(1, self.max_retries + 2):
            candidate_sql = self._generate_sql_attempt(
                question=question,
                schema_context=schema_context,
                prior_sql=last_sql if last_error else None,
                prior_error=last_error,
            )
            last_sql = candidate_sql

            try:
                safe_sql = validate_readonly_sql(candidate_sql)
                df = execute_readonly_sql(safe_sql, db_path=self.db_path)
                answer = self._summarize_answer(question, safe_sql, df) if include_answer else ""
                latency = time.perf_counter() - start_time
                return AgentResult(
                    question=question,
                    sql=safe_sql,
                    df=df,
                    answer=answer,
                    attempts=attempt,
                    retries_used=attempt - 1,
                    latency_seconds=round(latency, 3),
                    error_history=error_history,
                )
            except (SQLSafetyError, sqlite3.Error, pd.errors.DatabaseError, ValueError) as exc:
                root_exc = exc.__cause__ if exc.__cause__ is not None else exc
                last_error = f"{type(root_exc).__name__}: {root_exc}"
                error_history.append(last_error)

        latency = time.perf_counter() - start_time
        raise RuntimeError(
            f"Failed to generate valid executable SQL after {self.max_retries + 1} attempts "
            f"({latency:.2f}s). Last error: {last_error}"
        )
