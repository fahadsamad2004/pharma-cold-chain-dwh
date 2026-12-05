"""DAG P2-1 - Data oversampling for the Inventory, Expiry & Replenishment (IER) mart.
Trigger manually with refresh_no = 1 (Jan 2026) or 2 (Feb 2026) - the IER history ends 2025-12-31.
Generates one month of new records for source files 02 (manufacturing batches), 03 (plant -> warehouse
deliveries) and 04 (daily warehouse lot snapshots) and drops them as .xlsx into data/landing/.
From there the normal pipeline takes over: file-watcher -> ingestion API -> staging -> p2_ier_monitor
-> p2_ier_transform -> mart -> Grafana."""
from datetime import timedelta

import pendulum
from airflow.decorators import dag, task
from airflow.models.param import Param

from common.db import log_failure

DEFAULT_ARGS = {"owner": "phase2", "retries": 1, "retry_delay": timedelta(seconds=20),
                "on_failure_callback": log_failure}


@dag(dag_id="p2_generate_ier", schedule=None, start_date=pendulum.datetime(2026, 1, 1, tz="UTC"),
     catchup=False, max_active_runs=1, default_args=DEFAULT_ARGS, tags=["phase2", "ier", "generator"],
     params={"refresh_no": Param(1, type="integer", minimum=1, maximum=12,
                                 description="1 = Jan 2026, 2 = Feb 2026 (IER history ends Dec 2025)")},
     doc_md=__doc__)
def p2_generate_ier():
    @task
    def plan(**context):
        from generator import generate
        return generate.plan(int(context["params"]["refresh_no"]))

    @task
    def generate_batches_and_deliveries(p):
        """02 + 03 together: every new delivery line must point at a new batch."""
        from generator import generate_ier
        return generate_ier.generate_manufacturing_and_delivery(p["refresh_no"])

    @task
    def generate_warehouse_snapshots(p, _supply):
        """04 needs this month's deliveries (new lots arrive on their delivery date)."""
        from generator import generate_ier
        return generate_ier.generate_warehouse(p["refresh_no"])

    @task
    def log_generation_stats(p, supply, warehouse, **context):
        from generator import generate
        return generate.log_generation(context["run_id"], p["refresh_no"], supply + [warehouse])

    p = plan()
    s = generate_batches_and_deliveries(p)
    w = generate_warehouse_snapshots(p, s)
    log_generation_stats(p, s, w)


p2_generate_ier()
