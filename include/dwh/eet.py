"""Phase 3 - End-to-End Traceability & Cold-Chain (EET) data mart.

Same step contract as dwh/ier.py: every function takes an open DuckDB connection and returns a row count, so the
Airflow DAG logs each step in ops.etl_step_log.

    extract (stage_eet) -> dims (device, vehicle, alert junk) -> fact_iot_reading (dynamic range validation against
    the medicines present) -> hourly thermal exposure + lot trace + carrier aggregates -> data-quality checks ->
    partitioned Parquet export -> publish to Postgres (fact_iot_reading RANGE-partitioned by event month)
"""
import shutil

from common.config import PARQUET_DIR
from common.db import pg_conn
from dwh import extract
from dwh.duck import count, run_sql
from dwh.ier import _check, mark_transformed, publish_tables  # noqa: F401  (mark_transformed re-exported)

EET_DOMAINS = ("iot",)
DIMS = ["dim_device", "dim_vehicle", "dim_alert_status", "dim_storage_zone"]   # zone: conformed, extended here
FACTS = ["fact_iot_reading", "fact_thermal_exposure_hourly", "fact_lot_trace"]
AGGS = ["agg_carrier_month"]
PARTITIONED = {"fact_iot_reading": "event_date"}


def pending_loads():
    return extract.pending_loads(EET_DOMAINS)


def extract_staging(con, loads):
    return sum(extract.extract_staging(con, loads, domains=EET_DOMAINS, schema="stage_eet",
                                       ddl="eet/70_eet_ddl.sql").values())


def _requires_phase2(con):
    n = con.execute("SELECT count(*) FROM information_schema.tables WHERE table_name IN "
                    "('fact_inventory_snapshot', 'fact_inbound_delivery', 'dim_storage_zone')").fetchone()[0]
    if n < 3:
        raise RuntimeError("The EET mart needs the Phase 2 (IER) mart first: run make seed-ier / p2_ier_transform.")


def load_dims(con):
    _requires_phase2(con)
    before = sum(count(con, t) for t in DIMS)
    run_sql(con, "eet/71_eet_dims.sql")
    return sum(count(con, t) for t in DIMS) - before


def load_fact_readings(con):
    before = count(con, "fact_iot_reading")
    run_sql(con, "eet/72_fact_iot_reading.sql")
    return count(con, "fact_iot_reading") - before


def build_exposure_and_trace(con):
    run_sql(con, "eet/73_eet_exposure.sql")
    return sum(count(con, t) for t in ["fact_thermal_exposure_hourly", "fact_lot_trace", "agg_carrier_month"])


def run_checks(con, run_id):
    r = []
    n_new = con.execute("SELECT count(*) FROM stage_eet.new_readings").fetchone()[0]
    orphans = con.execute("""SELECT count(*) FROM stage_eet.new_readings s WHERE NOT EXISTS
                             (SELECT 1 FROM fact_iot_reading f WHERE f.sensor_reading_id = s.sensorreadingid)""").fetchone()[0]
    _check(r, "fact_iot_reading: staged readings without a fact row (orphans)", 0, orphans, orphans == 0,
           f"{n_new} new readings examined")
    dup = con.execute("SELECT count(*) - count(DISTINCT sensor_reading_id) FROM fact_iot_reading").fetchone()[0]
    _check(r, "fact_iot_reading: duplicate SensorReadingID (grain)", 0, dup, dup == 0)
    unk = con.execute("SELECT count(*) FROM fact_iot_reading WHERE device_key = -1 OR alert_key = -1").fetchone()[0]
    _check(r, "fact_iot_reading: readings with Unknown device or alert status", 0, unk, unk == 0)
    lost = con.execute("""SELECT count(*) FROM fact_iot_reading f JOIN dim_device d USING (device_key)
                          WHERE (d.asset_type = 'Shipment' AND f.vehicle_key = -1)
                             OR (d.asset_type = 'WarehouseZone' AND f.zone_key = -1)""").fetchone()[0]
    _check(r, "fact_iot_reading: shipment readings without vehicle / zone readings without zone", 0, lost, lost == 0)
    # dynamic range validation: the source breach flag must agree with the limits we recompute
    mism = con.execute("""SELECT count(*) FROM fact_iot_reading f JOIN dim_alert_status a USING (alert_key)
                          WHERE (f.temp_breach = 1) <> (a.temperature_breach = 'Y')""").fetchone()[0]
    _check(r, "dynamic range validation: source TemperatureBreachFlag vs recomputed breach (mismatches)", 0, mism, mism == 0)
    pb, db = con.execute("SELECT sum(product_breach), sum(temp_breach + humidity_breach) FROM fact_iot_reading").fetchone()
    _check(r, "dynamic range validation: product-relevant breaches vs device breaches (informational)", "<= device",
           f"{pb} of {db}", True, "breaches in empty zones are not product exposure")
    hrs = con.execute("SELECT sum(readings) FROM fact_thermal_exposure_hourly").fetchone()[0]
    tot = count(con, "fact_iot_reading")
    _check(r, "fact_thermal_exposure_hourly: readings reconcile with the reading fact", tot, hrs, tot == hrs)
    lots = con.execute("SELECT count(DISTINCT warehouse_lot_id) FROM fact_inventory_snapshot").fetchone()[0]
    tl = count(con, "fact_lot_trace")
    _check(r, "fact_lot_trace: one row per warehouse lot", lots, tl, lots == tl)
    pg = pg_conn()
    with pg.cursor() as cur:
        cur.execute("SELECT count(DISTINCT sensorreadingid) FROM stg.iot WHERE COALESCE(sourcestream, '') <> 'simulated_stream' "
                    "AND _load_id IN (SELECT load_id FROM ops.batch_load_log WHERE status = 'success')")
        staged = cur.fetchone()[0]
    _check(r, "TOTAL iot: distinct readings in staging vs rows in fact_iot_reading", staged, tot, staged == tot)
    with pg, pg.cursor() as cur:
        for row in r:
            cur.execute("""INSERT INTO ops.dq_check_log (run_id, check_name, expected, actual, passed, details)
                           VALUES (%s,%s,%s,%s,%s,%s)""", (run_id, *row))
    pg.close()
    failed = [x for x in r if not x[3]]
    if failed:
        raise ValueError(f"{len(failed)} EET data-quality check(s) failed: " + "; ".join(x[0] for x in failed))
    return len(r)


def export_partitioned_parquet(con):
    """Partition the reading fact by event date: Parquet files in year=/month= folders."""
    target = PARQUET_DIR / "fact_iot_reading"
    shutil.rmtree(target, ignore_errors=True)
    PARQUET_DIR.mkdir(parents=True, exist_ok=True)
    con.execute(f"""COPY (SELECT *, year(event_date) AS year, month(event_date) AS month FROM fact_iot_reading)
                    TO '{target}' (FORMAT parquet, PARTITION_BY (year, month))""")
    return sum(1 for _ in target.rglob("*.parquet"))


def publish(con):
    return publish_tables(con, DIMS + FACTS + AGGS, PARTITIONED)
