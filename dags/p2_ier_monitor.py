"""DAG P2-2 - IER ingestion monitor (every minute).
Same pattern as p1_ingest_monitor, but for the Phase 2 staging domains (manufacturing, delivery,
warehouse): when new loads are waiting and the landing folder has been quiet for a few seconds it
triggers p2_ier_transform. The two phases are monitored separately so a sales file never starts the
IER transform and a warehouse file never starts the sales transform."""
import pendulum
from airflow.decorators import dag
from airflow.operators.python import ShortCircuitOperator
from airflow.operators.trigger_dagrun import TriggerDagRunOperator

from common.db import log_failure

QUIET_SECONDS = 20


def _should_transform():
    from airflow.models import DagRun
    from airflow.utils.state import DagRunState

    from common.config import LANDING, PHASE2_DOMAINS
    from common.db import pg_conn

    for state in (DagRunState.RUNNING, DagRunState.QUEUED):
        if DagRun.find(dag_id="p2_ier_transform", state=state):
            print("an IER transform is already running/queued -> skip")
            return False
    if any(p.suffix.lower() in (".csv", ".xlsx") for p in LANDING.glob("*")):
        print("files still waiting in landing -> wait")
        return False
    conn = pg_conn()
    with conn, conn.cursor() as cur:
        cur.execute("""SELECT count(*), coalesce(extract(epoch FROM now() - max(finished_at)), 9999),
                              count(DISTINCT source_domain)
                       FROM ops.batch_load_log
                       WHERE status = 'success' AND NOT transformed AND source_domain = ANY(%s)""",
                    (list(PHASE2_DOMAINS),))
        pending, idle, domains = cur.fetchone()
        cur.execute("SELECT to_regclass('stg.warehouse') IS NOT NULL AND to_regclass('stg.manufacturing') IS NOT NULL "
                    "AND to_regclass('stg.delivery') IS NOT NULL")
        all_staged = cur.fetchone()[0]
    conn.close()
    print(f"pending IER loads={pending} ({domains} domains), seconds since last load={idle:.0f}, all 3 staged={all_staged}")
    return bool(pending) and idle >= QUIET_SECONDS and all_staged


@dag(dag_id="p2_ier_monitor", schedule="* * * * *", start_date=pendulum.datetime(2026, 1, 1, tz="UTC"),
     catchup=False, max_active_runs=1, default_args={"owner": "phase2", "retries": 0, "on_failure_callback": log_failure},
     tags=["phase2", "ier", "ingestion"], doc_md=__doc__)
def p2_ier_monitor():
    check = ShortCircuitOperator(task_id="check_new_ier_loads", python_callable=_should_transform)
    trigger = TriggerDagRunOperator(task_id="trigger_ier_transform", trigger_dag_id="p2_ier_transform",
                                    conf={"source": "p2_ier_monitor"}, wait_for_completion=False)
    check >> trigger


p2_ier_monitor()
