"""DAG P3-2 - High-frequency IoT micro-batch ingestion (schedule: every minute).

1. ingest_next_microbatch: the next <= 4,000 readings of the stream queue (data/stream/) are validated (ids,
   timestamps, physical range, breach-flag consistency) and appended to stg.iot; the file offset advances in the
   same transaction (exactly-once). Logged to ops.batch_load_log and ops.stream_metrics (both DE dashboards).
2. check_new_iot_data: continue only if IoT loads are waiting (micro-batches or the batch-loaded history file),
   the landing folder is quiet and no EET transform is running.
3. trigger_eet_transform -> p3_eet_transform, so the mart and the dashboards follow the stream every minute."""
from datetime import timedelta

import pendulum
from airflow.decorators import dag, task
from airflow.operators.python import ShortCircuitOperator
from airflow.operators.trigger_dagrun import TriggerDagRunOperator

from common.db import log_failure


def _should_transform():
    from airflow.models import DagRun
    from airflow.utils.state import DagRunState

    from common.config import LANDING
    from common.db import pg_conn

    for state in (DagRunState.RUNNING, DagRunState.QUEUED):
        if DagRun.find(dag_id="p3_eet_transform", state=state):
            print("an EET transform is already running/queued -> skip (the next tick will catch up)")
            return False
    if any(p.name.startswith("07_") for p in LANDING.glob("*")):
        print("an IoT file is still waiting in landing -> wait")
        return False
    conn = pg_conn()
    with conn, conn.cursor() as cur:
        cur.execute("""SELECT count(*) FROM ops.batch_load_log
                       WHERE status = 'success' AND NOT transformed AND source_domain = 'iot'""")
        pending = cur.fetchone()[0]
        cur.execute("SELECT to_regclass('mart.fact_inventory_snapshot') IS NOT NULL")
        phase2 = cur.fetchone()[0]
    conn.close()
    print(f"pending IoT loads={pending}, Phase 2 mart present={phase2}")
    return bool(pending) and phase2


@dag(dag_id="p3_iot_microbatch", schedule="* * * * *", start_date=pendulum.datetime(2026, 1, 1, tz="UTC"),
     catchup=False, max_active_runs=1, tags=["phase3", "eet", "streaming"], doc_md=__doc__,
     default_args={"owner": "phase3", "retries": 0, "on_failure_callback": log_failure,
                   "execution_timeout": timedelta(minutes=5)})
def p3_iot_microbatch():
    @task
    def ingest_next_microbatch(**context):
        from streaming import microbatch
        return microbatch.ingest_next_microbatch(context["run_id"])

    check = ShortCircuitOperator(task_id="check_new_iot_data", python_callable=_should_transform)
    trigger = TriggerDagRunOperator(task_id="trigger_eet_transform", trigger_dag_id="p3_eet_transform",
                                    conf={"source": "p3_iot_microbatch"}, wait_for_completion=False)
    ingest_next_microbatch() >> check >> trigger


p3_iot_microbatch()
