from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Iterable


BASE_DIR = Path(__file__).resolve().parent
BASIC_DB_PATH = BASE_DIR / "i_stock_basic.db"
QUOTE_DB_PATH = BASE_DIR / "m_5min_data.db"


def connect_readonly(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def load_stock_records(
    basic_db_path: Path = BASIC_DB_PATH,
    quote_db_path: Path = QUOTE_DB_PATH,
) -> list[dict]:
    """Load listed stocks and append quote-only symbols with an explicit source."""
    with connect_readonly(basic_db_path) as connection:
        records = [
            dict(row)
            for row in connection.execute(
                """
                SELECT ts_code, symbol, name, fullname, area, industry,
                       market, exchange, list_status
                FROM i_stock_basic
                ORDER BY ts_code
                """
            )
        ]

    known_codes = {record["ts_code"] for record in records}
    with connect_readonly(quote_db_path) as connection:
        quote_only = connection.execute(
            """
            SELECT q.ts_code, TRIM(REPLACE(q.name, ' ', '')) AS name
            FROM m_5min q
            JOIN (
                SELECT ts_code, MAX(time) AS max_time
                FROM m_5min
                GROUP BY ts_code
            ) latest
              ON latest.ts_code = q.ts_code AND latest.max_time = q.time
            ORDER BY q.ts_code
            """
        ).fetchall()

    for row in quote_only:
        if row["ts_code"] in known_codes:
            continue
        symbol, _, exchange_suffix = row["ts_code"].partition(".")
        records.append(
            {
                "ts_code": row["ts_code"],
                "symbol": symbol,
                "name": row["name"].strip(),
                "fullname": "",
                "area": "",
                "industry": "",
                "market": "",
                "exchange": exchange_suffix,
                "list_status": "",
                "source": "quote_only",
            }
        )

    for record in records:
        record.setdefault("source", "stock_basic")
    return records


def get_latest_quotes(
    ts_codes: Iterable[str],
    quote_db_path: Path = QUOTE_DB_PATH,
) -> dict[str, dict]:
    """Return the maximum-time snapshot for each requested stock."""
    results: dict[str, dict] = {}
    with connect_readonly(quote_db_path) as connection:
        for ts_code in dict.fromkeys(ts_codes):
            row = connection.execute(
                """
                SELECT time, ts_code, TRIM(REPLACE(name, ' ', '')) AS name,
                       pre_close, high, open, low, close, vol, amount
                FROM m_5min
                WHERE ts_code = ?
                ORDER BY time DESC
                LIMIT 1
                """,
                (ts_code,),
            ).fetchone()
            if row is not None:
                results[ts_code] = dict(row)
    return results

