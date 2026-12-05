"""DuckDB connection + helpers. DuckDB allows ONE writer process at a time, so every
Airflow task opens the file, does its work and closes it again."""
import time
from pathlib import Path

import duckdb

from common.config import DUCKDB_PATH

SQL_DIR = Path(__file__).parent / "sql"


def connect(read_only=False, wait_seconds=600):
    """Open the warehouse file. If another DAG (e.g. the Phase 1 transform) holds the single
    writer lock, wait and retry instead of failing - the Phase 1 and Phase 2 transforms can be
    triggered at the same time."""
    Path(DUCKDB_PATH).parent.mkdir(parents=True, exist_ok=True)
    deadline = time.time() + wait_seconds
    while True:
        try:
            return duckdb.connect(DUCKDB_PATH, read_only=read_only)
        except duckdb.IOException as exc:
            if "lock" not in str(exc).lower() or time.time() > deadline:
                raise
            print("DuckDB file is locked by another process - waiting 10 s")
            time.sleep(10)


def run_sql(con, filename, params=None):
    """Run a .sql file from include/dwh/sql (may hold several statements)."""
    sql = (SQL_DIR / filename).read_text()
    return con.execute(sql, params) if params is not None else con.execute(sql)


def count(con, table):
    return con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
