"""Micro-batch ingestion of the IoT sensor stream (Phase 3).

The generator p3_generate_eet writes each month of sensor readings to the stream queue data/stream/ in
event-time order. Every run of DAG p3_iot_microbatch (schedule: every minute) takes the NEXT chunk of at
most MICROBATCH_ROWS readings from the oldest unfinished queue file, validates it and appends it to staging
(stg.iot). A per-file offset in ops.iot_stream_offset makes the stream resumable and exactly-once: a chunk is
inserted and its offset advanced in ONE transaction, so a crash never loads a chunk twice or skips one.

Validation per reading (rejected rows -> stg.rejected_rows with the reason):
  * the batch rules of domain 'iot' (required ids, unique SensorReadingID, valid event timestamp);
  * physical range: -40 <= TemperatureC <= 60, 0 <= RelativeHumidityPct <= 100 (sensor faults);
  * flag consistency (dynamic range validation at the edge): TemperatureBreachFlag must equal
    (TemperatureC outside [StorageMinTempC, StorageMaxTempC]); disagreeing readings are kept but counted
    as 'flag_mismatch' (the transform recomputes the flags against the MEDICINE limits anyway).

Every micro-batch is logged twice so both Data Engineering dashboards see it:
  ops.batch_load_log (domain 'iot', file 'stream:<file>#<n>')  -> batch ingestion dashboard + 'pending'
  ops.stream_metrics / ops.stream_run_log                      -> streaming ingestion dashboard
"""
import io
import json
import time
import uuid
from datetime import datetime, timezone

import pandas as pd

from common.config import DATA_DIR
from common.db import pg_conn
from ingestion.loader import _ensure_table
from ingestion.schemas import EXPECTED_COLUMNS
from ingestion.validate import validate

STREAM_DIR = DATA_DIR / "stream"
MICROBATCH_ROWS = 4000
DDL = """
CREATE TABLE IF NOT EXISTS ops.iot_stream_offset (
    file_name TEXT PRIMARY KEY, rows_total INTEGER, rows_done INTEGER DEFAULT 0, batches INTEGER DEFAULT 0,
    first_seen TIMESTAMPTZ DEFAULT now(), updated_at TIMESTAMPTZ DEFAULT now(), finished BOOLEAN DEFAULT FALSE);
"""


def _queue_files():
    STREAM_DIR.mkdir(parents=True, exist_ok=True)
    return sorted(p for p in STREAM_DIR.glob("*.csv"))


def _range_rules(df):
    t = pd.to_numeric(df["temperaturec"], errors="coerce")
    h = pd.to_numeric(df["relativehumiditypct"], errors="coerce")
    bad = ~t.between(-40, 60) | ~h.between(0, 100)
    lo = pd.to_numeric(df["storagemintempc"], errors="coerce")
    hi = pd.to_numeric(df["storagemaxtempc"], errors="coerce")
    expected = ((t < lo) | (t > hi)).map({True: "Y", False: "N"})
    mismatch = (expected != df["temperaturebreachflag"]) & ~bad
    return bad, mismatch


def ingest_next_microbatch(run_id="manual"):
    """Load the next chunk of the stream queue. Returns a summary dict (rows 0 when the queue is empty)."""
    conn = pg_conn()
    with conn, conn.cursor() as cur:
        cur.execute(DDL)
        _ensure_table(cur, "iot", EXPECTED_COLUMNS["iot"])
        for f in _queue_files():                     # register new queue files
            cur.execute("INSERT INTO ops.iot_stream_offset (file_name, rows_total) VALUES (%s, %s) "
                        "ON CONFLICT (file_name) DO NOTHING", (f.name, sum(1 for _ in open(f)) - 1))
        cur.execute("SELECT file_name, rows_total, rows_done, batches FROM ops.iot_stream_offset "
                    "WHERE NOT finished ORDER BY file_name LIMIT 1")
        nxt = cur.fetchone()
    if not nxt:
        conn.close()
        return {"rows": 0, "status": "queue empty"}
    file_name, total, done, batches = nxt
    path = STREAM_DIR / file_name
    t0 = time.time()
    started = datetime.now(timezone.utc)
    df = pd.read_csv(path, dtype=str, keep_default_na=False, na_values=[""], skiprows=range(1, done + 1),
                     nrows=MICROBATCH_ROWS)
    df.columns = [c.lower() for c in df.columns]
    batch_no = batches + 1
    load_id = f"mb-{file_name[:-4]}-{batch_no:03d}-{uuid.uuid4().hex[:4]}"
    ok, reasons = validate("iot", df, set())
    bad_range, mismatch = _range_rules(df)
    for idx in df.index[bad_range & ok]:
        reasons[idx] = "physically impossible temperature/humidity (sensor fault)"
    ok = ok & ~bad_range
    good, bad = df[ok], df[~ok]
    with conn, conn.cursor() as cur:                 # one transaction: rows + offset + logs
        if len(good):
            g = good.assign(_load_id=load_id, _source_file=f"stream:{file_name}")
            buf = io.StringIO()
            g.to_csv(buf, index=False, header=False)
            buf.seek(0)
            col_list = ", ".join(f'"{c}"' for c in g.columns)
            cur.copy_expert(f"COPY stg.iot ({col_list}) FROM STDIN WITH (FORMAT csv)", buf)
        for idx, row in bad.iterrows():
            cur.execute("INSERT INTO stg.rejected_rows(load_id, source_domain, reason, row_data) VALUES (%s,%s,%s,%s)",
                        (load_id, "iot", reasons.get(idx, "invalid"), json.dumps(row.dropna().to_dict())))
        new_done = done + len(df)
        cur.execute("UPDATE ops.iot_stream_offset SET rows_done = %s, batches = %s, updated_at = now(), "
                    "finished = %s WHERE file_name = %s", (new_done, batch_no, new_done >= total, file_name))
        secs = max(time.time() - t0, 0.001)
        lat = pd.to_numeric(good["datalatencyseconds"], errors="coerce")
        cur.execute("""INSERT INTO ops.batch_load_log (load_id, file_name, source_domain, file_size_mb, started_at,
                       finished_at, duration_sec, rows_read, rows_loaded, rows_rejected, status, error, triggered_by)
                       VALUES (%s,%s,'iot',%s,%s,now(),%s,%s,%s,%s,'success',NULL,%s)""",
                    (load_id, f"stream:{file_name}#{batch_no}", round(len(df) * 260 / 1e6, 3), started,
                     round(secs, 3), len(df), len(good), len(bad), f"p3_iot_microbatch {run_id}"))
        cur.execute("""INSERT INTO ops.stream_metrics (window_id, tick_no, events_in, events_ok, events_bad, tick_sec,
                       throughput_eps, avg_latency_sec, max_latency_sec) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (load_id, batch_no, len(df), len(good), len(bad), round(secs, 3), round(len(good) / secs, 1),
                     float(lat.mean()) if len(lat) else None, float(lat.max()) if len(lat) else None))
        cur.execute("""INSERT INTO ops.stream_run_log VALUES (%s,%s,now(),%s,%s,%s,%s,%s,'success',NULL)""",
                    (load_id, started, round(secs, 2), len(df), len(good), len(bad), round(len(good) / secs, 1)))
    conn.close()
    return {"load_id": load_id, "file": file_name, "batch_no": batch_no, "rows": len(df), "loaded": len(good),
            "rejected": len(bad), "flag_mismatch": int(mismatch.sum()), "rows_done": new_done, "rows_total": total,
            "event_time_from": str(df["eventtimestamputc"].min()), "event_time_to": str(df["eventtimestamputc"].max()),
            "status": "success"}


def stream_progress():
    conn = pg_conn()
    with conn, conn.cursor() as cur:
        cur.execute(DDL)
        cur.execute("SELECT file_name, rows_done, rows_total, finished FROM ops.iot_stream_offset ORDER BY file_name")
        rows = cur.fetchall()
    conn.close()
    return rows
