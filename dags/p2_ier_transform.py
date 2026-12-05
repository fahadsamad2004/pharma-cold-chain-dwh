"""DAG P2-3 - IER data mart: staging -> DuckDB dimensional model -> partitioned Parquet + Postgres mart.

extract_staging (stage_ier) -> IER dimensions (warehouse, plant, carrier, storage zone, batch, inventory
status junk) -> fact_inventory_snapshot -> fact_manufacturing_batch + fact_inbound_delivery ->
aggregates (stock position, expiry risk, FEFO) -> data-quality checks -> partition the snapshot fact by
SnapshotDate (Parquet) -> publish to Postgres (monthly range partitions) -> mark loads transformed ->
trigger the query-layer and storage-metrics DAGs (so the DE dashboards also see the new mart).
Tasks run one after another because DuckDB allows a single writer; conformed dim_date and dim_medicine
come from the Phase 1 transform (p1_transform)."""
from datetime import timedelta

import pendulum
from airflow.decorators import dag, task
from airflow.operators.trigger_dagrun import TriggerDagRunOperator

from common.db import log_failure

DAG_ID = "p2_ier_transform"
DEFAULT_ARGS = {"owner": "phase2", "retries": 2, "retry_delay": timedelta(seconds=30),
                "on_failure_callback": log_failure}


def _run(step, fn_name, context, read_only=False):
    """Open DuckDB, run one IER step, close it; the step is logged in ops.etl_step_log."""
    from common.db import logged_step
    from dwh import duck, ier
    with logged_step(context["run_id"], DAG_ID, step) as st:
        con = duck.connect(read_only=read_only)
        try:
            fn = getattr(ier, fn_name)
            st.rows = fn(con, context["run_id"]) if fn_name == "run_checks" else fn(con)
        finally:
            con.close()
    return st.rows


@dag(dag_id=DAG_ID, schedule=None, start_date=pendulum.datetime(2026, 1, 1, tz="UTC"), catchup=False,
     max_active_runs=1, default_args=DEFAULT_ARGS, tags=["phase2", "ier", "transform", "dwh"], doc_md=__doc__)
def p2_ier_transform():
    @task
    def extract_staging(**context):
        from common.db import logged_step
        from dwh import duck, ier
        loads = ier.pending_loads()
        with logged_step(context["run_id"], DAG_ID, "extract_staging") as st:
            con = duck.connect()
            try:
                st.rows = ier.extract_staging(con, loads)
            finally:
                con.close()
        return [l[0] for l in loads]

    @task
    def ier_dimensions(**context):
        return _run("ier_dimensions", "load_dims", context)

    @task
    def fact_inventory_snapshot(**context):
        return _run("fact_inventory_snapshot", "load_fact_inventory", context)

    @task
    def fact_batch_and_delivery(**context):
        return _run("fact_batch_and_delivery", "load_fact_batch_delivery", context)

    @task
    def ier_aggregates(**context):
        return _run("ier_aggregates", "build_aggregates", context)

    @task
    def ier_quality_checks(**context):
        return _run("ier_quality_checks", "run_checks", context)

    @task
    def partition_snapshot_parquet(**context):
        return _run("partition_snapshot_parquet", "export_partitioned_parquet", context, read_only=True)

    @task
    def publish_ier_mart(**context):
        return _run("publish_ier_mart", "publish", context, read_only=True)

    @task
    def mark_loads_transformed(load_ids):
        from dwh import ier
        return ier.mark_transformed(load_ids)

    trigger_queries = TriggerDagRunOperator(task_id="trigger_query_layer", trigger_dag_id="p1_query_layer",
                                            wait_for_completion=False)
    trigger_storage = TriggerDagRunOperator(task_id="trigger_storage_metrics", trigger_dag_id="p1_storage_metrics",
                                            wait_for_completion=False)

    loads = extract_staging()
    steps = [ier_dimensions(), fact_inventory_snapshot(), fact_batch_and_delivery(), ier_aggregates(),
             ier_quality_checks(), partition_snapshot_parquet(), publish_ier_mart()]
    loads >> steps[0]
    for a, b in zip(steps, steps[1:]):
        a >> b
    marked = mark_loads_transformed(loads)
    steps[-1] >> marked
    marked >> [trigger_queries, trigger_storage]


p2_ier_transform()
