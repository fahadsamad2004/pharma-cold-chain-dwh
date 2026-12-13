"""Phase 2 - Inventory, Expiry & Replenishment (IER) data mart.

Every function takes an open DuckDB connection and returns a row count, exactly like the Phase 1
steps in dwh/transform.py, so the Airflow DAG can log each step in ops.etl_step_log.

    extract (stage_ier) -> dims -> fact_inventory_snapshot -> fact_manufacturing_batch +
    fact_inbound_delivery -> aggregates -> data-quality checks -> partitioned Parquet export ->
    publish to Postgres (fact_inventory_snapshot as a RANGE-partitioned table by snapshot_date)
"""
import os
import shutil
import tempfile

from common.config import PARQUET_DIR, PHASE2_DOMAINS
from common.db import pg_conn
from dwh import extract
from dwh.duck import count, run_sql
from dwh.publish import _pg_type

DIMS = ["dim_warehouse", "dim_plant", "dim_carrier", "dim_storage_zone", "dim_batch", "dim_inventory_status"]
FACTS = ["fact_inventory_snapshot", "fact_manufacturing_batch", "fact_inbound_delivery"]
AGGS = ["agg_stock_position_daily", "agg_expiry_risk_daily", "agg_fefo_warehouse_month"]
PARTITIONED = "fact_inventory_snapshot"


# --------------------------------------------------------------------------- load steps
def pending_loads():
    return extract.pending_loads(PHASE2_DOMAINS)


def extract_staging(con, loads):
    return sum(extract.extract_staging(con, loads, domains=PHASE2_DOMAINS, schema="stage_ier",
                                       ddl="ier/60_ier_ddl.sql").values())


def load_dims(con):
    before = sum(count(con, t) for t in DIMS)
    run_sql(con, "ier/61_ier_dims.sql")
    return sum(count(con, t) for t in DIMS) - before


def load_fact_inventory(con):
    before = count(con, "fact_inventory_snapshot")
    run_sql(con, "ier/62_fact_inventory.sql")
    return count(con, "fact_inventory_snapshot") - before


def load_fact_batch_delivery(con):
    before = count(con, "fact_manufacturing_batch") + count(con, "fact_inbound_delivery")
    run_sql(con, "ier/63_fact_batch_delivery.sql")
    return count(con, "fact_manufacturing_batch") + count(con, "fact_inbound_delivery") - before


def build_aggregates(con):
    run_sql(con, "ier/64_ier_aggregates.sql")
    return sum(count(con, t) for t in AGGS)


# --------------------------------------------------------------------------- data quality
def _check(results, name, expected, actual, passed, details=""):
    results.append((name, str(expected), str(actual), bool(passed), details))


def run_checks(con, run_id):
    """Reconciliation + integrity checks, written to ops.dq_check_log. Fails the task if any fails."""
    r = []
    for stg_tbl, fact, key in [("new_inventory", "fact_inventory_snapshot",
                                "f.inventory_snapshot_id = s.inventorysnapshotid"),
                               ("new_batches", "fact_manufacturing_batch",
                                "f.manufacturing_order_id = s.manufacturingorderid"),
                               ("new_deliveries", "fact_inbound_delivery",
                                "f.shipment_id = s.shipmentid AND f.shipment_line = "
                                "CAST(TRY_CAST(s.shipmentlinenumber AS DOUBLE) AS INTEGER)")]:
        n = con.execute(f"SELECT count(*) FROM stage_ier.{stg_tbl}").fetchone()[0]
        orphans = con.execute(f"SELECT count(*) FROM stage_ier.{stg_tbl} s WHERE NOT EXISTS "
                              f"(SELECT 1 FROM {fact} f WHERE {key})").fetchone()[0]
        _check(r, f"{fact}: staged rows without a fact row (orphans)", 0, orphans, orphans == 0,
               f"{n} new staged rows examined")
    bad = con.execute("""SELECT count(*) FROM fact_inventory_snapshot
                         WHERE warehouse_key = -1 OR medicine_key = -1 OR batch_key = -1""").fetchone()[0]
    _check(r, "fact_inventory_snapshot: rows pointing at an Unknown warehouse/medicine/batch", 0, bad, bad == 0)
    dup = con.execute("""SELECT count(*) FROM (SELECT warehouse_lot_id, snapshot_date FROM fact_inventory_snapshot
                         GROUP BY ALL HAVING count(*) > 1)""").fetchone()[0]
    _check(r, "fact_inventory_snapshot: more than one row per lot per day (grain)", 0, dup, dup == 0)
    neg = con.execute("SELECT count(*) FROM fact_inventory_snapshot WHERE closing_qty < 0 OR available_qty < 0").fetchone()[0]
    _check(r, "fact_inventory_snapshot: negative closing/available stock", 0, neg, neg == 0)
    # stock-flow identity, measured but tolerated (the source WMS has a few manual corrections)
    flow = con.execute("""SELECT round(100.0 * count(*) FILTER (WHERE closing_qty <> opening_qty + received_qty
                              - damaged_qty - shipped_qty - expired_qty + adjustment_qty + transfer_in_qty
                              - transfer_out_qty) / count(*), 2) FROM fact_inventory_snapshot""").fetchone()[0]
    _check(r, "fact_inventory_snapshot: % rows breaking opening+in-out=closing (warn above 5%)", "<= 5",
           flow, (flow or 0) <= 5, "informational: source corrections")
    pg = pg_conn()
    with pg.cursor() as cur:
        totals = {}
        for dom, expr in [("warehouse", "count(DISTINCT inventorysnapshotid)"),
                          ("manufacturing", "count(DISTINCT manufacturingorderid)"),
                          ("delivery", "count(DISTINCT (shipmentid, shipmentlinenumber))")]:
            cur.execute(f"SELECT {expr} FROM stg.{dom}")
            totals[dom] = cur.fetchone()[0]
    for dom, fact in [("warehouse", "fact_inventory_snapshot"), ("manufacturing", "fact_manufacturing_batch"),
                      ("delivery", "fact_inbound_delivery")]:
        n = count(con, fact)
        _check(r, f"TOTAL {dom}: distinct ids in staging vs rows in {fact}", totals[dom], n, totals[dom] == n)
    with pg, pg.cursor() as cur:
        for row in r:
            cur.execute("""INSERT INTO ops.dq_check_log (run_id, check_name, expected, actual, passed, details)
                           VALUES (%s,%s,%s,%s,%s,%s)""", (run_id, *row))
    pg.close()
    failed = [x for x in r if not x[3]]
    if failed:
        raise ValueError(f"{len(failed)} IER data-quality check(s) failed: " + "; ".join(x[0] for x in failed))
    return len(r)


# --------------------------------------------------------------------------- partitioning + publish
def export_partitioned_parquet(con):
    """Partition the snapshot fact by SnapshotDate: Parquet files in year=/month= folders."""
    target = PARQUET_DIR / "fact_inventory_snapshot"
    shutil.rmtree(target, ignore_errors=True)
    PARQUET_DIR.mkdir(parents=True, exist_ok=True)
    con.execute(f"""COPY (SELECT *, year(snapshot_date) AS year, month(snapshot_date) AS month
                          FROM fact_inventory_snapshot)
                    TO '{target}' (FORMAT parquet, PARTITION_BY (year, month))""")
    return sum(1 for _ in target.rglob("*.parquet"))


def publish(con):
    """Full refresh of the IER tables in Postgres schema `mart` (one transaction per table).
    fact_inventory_snapshot becomes a RANGE-partitioned table with one partition per month, so the
    dashboards' 'latest snapshot' queries only touch one small partition (partition pruning)."""
    return publish_tables(con, DIMS + FACTS + AGGS + ["dim_snapshot_date"], {PARTITIONED: "snapshot_date"})


def publish_tables(con, tables, partitioned):
    """Copy DuckDB tables to Postgres mart.*; tables in `partitioned` ({table: date column}) become
    RANGE-partitioned by month. Shared by the IER (Phase 2) and EET (Phase 3) marts."""
    pg = pg_conn()
    total = 0
    for t in tables:
        cols = con.execute(f"DESCRIBE {t}").fetchall()
        ddl = ", ".join(f'"{c[0]}" {_pg_type(c[1])}' for c in cols)
        fd, path = tempfile.mkstemp(suffix=".csv")
        os.close(fd)
        try:
            con.execute(f"COPY (SELECT * FROM {t}) TO '{path}' (FORMAT csv, HEADER false)")
            with pg, pg.cursor() as cur:
                cur.execute(f"DROP TABLE IF EXISTS mart.{t} CASCADE")
                if t in partitioned:
                    pcol = partitioned[t]
                    cur.execute(f"CREATE TABLE mart.{t} ({ddl}) PARTITION BY RANGE ({pcol})")
                    months = con.execute(f"""SELECT DISTINCT CAST(date_trunc('month', {pcol}) AS DATE)
                                             FROM {t} WHERE {pcol} IS NOT NULL ORDER BY 1""").fetchall()
                    for (m,) in months:
                        name = f"{t}_{m.strftime('%Y_%m')}"
                        cur.execute(f"""CREATE TABLE mart.{name} PARTITION OF mart.{t}
                                        FOR VALUES FROM ('{m}') TO ('{m}'::date + interval '1 month')""")
                    cur.execute(f"CREATE INDEX ON mart.{t} ({pcol})")
                else:
                    cur.execute(f"CREATE TABLE mart.{t} ({ddl})")
                with open(path) as fh:
                    cur.copy_expert(f"COPY mart.{t} FROM STDIN WITH (FORMAT csv)", fh)
                for dcol in ("snapshot_date", "event_date"):
                    if t.startswith(("agg_", "fact_thermal")) and dcol in [c[0] for c in cols]:
                        cur.execute(f"CREATE INDEX ON mart.{t} ({dcol})")
                cur.execute(f"SELECT count(*) FROM mart.{t}")
                total += cur.fetchone()[0]
        finally:
            os.remove(path)
    pg.close()
    return total


def mark_transformed(load_ids):
    if not load_ids:
        return 0
    conn = pg_conn()
    with conn, conn.cursor() as cur:
        cur.execute("UPDATE ops.batch_load_log SET transformed = TRUE, transformed_at = now() "
                    "WHERE load_id = ANY(%s)", (load_ids,))
    conn.close()
    return len(load_ids)
