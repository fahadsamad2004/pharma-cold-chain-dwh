"""DAG P3-3 - EET data mart: IoT staging -> DuckDB dimensional model -> partitioned Parquet + Postgres mart.

extract_staging (stage_eet) -> EET dimensions (device, vehicle = shipment conveyance, alert junk; conformed storage
zone extended) -> fact_iot_reading with DYNAMIC RANGE VALIDATION (each reading checked against the limits of the
medicines actually present) -> hourly thermal exposure + lot traceability (batch -> shipment -> lot -> sales) +
carrier aggregates -> data-quality checks -> partition the reading fact by event date (Parquet) -> publish to
Postgres (monthly range partitions) -> mark loads transformed -> trigger the query-layer and storage DAGs.
Triggered by p3_iot_microbatch; needs the Phase 1 (sales) and Phase 2 (inventory) marts in the same DuckDB file."""
from datetime import timedelta

import pendulum
from airflow.decorators import dag, task
from airflow.operators.trigger_dagrun import TriggerDagRunOperator

from common.db import log_failure

DAG_ID = "p3_eet_transform"
DEFAULT_ARGS = {"owner": "phase3", "retries": 2, "retry_delay": timedelta(seconds=30),
                "on_failure_callback": log_failure}


def _run(step, fn_name, context, read_only=False):
    """Open DuckDB, run one EET step, close it; the step is logged in ops.etl_step_log."""
    from common.db import logged_step
    from dwh import duck, eet
    with logged_step(context["run_id"], DAG_ID, step) as st:
        con = duck.connect(read_only=read_only)
        try:
            fn = getattr(eet, fn_name)
            st.rows = fn(con, context["run_id"]) if fn_name == "run_checks" else fn(con)
        finally:
            con.close()
    return st.rows


@dag(dag_id=DAG_ID, schedule=None, start_date=pendulum.datetime(2026, 1, 1, tz="UTC"), catchup=False,
     max_active_runs=1, default_args=DEFAULT_ARGS, tags=["phase3", "eet", "transform", "dwh"], doc_md=__doc__)
def p3_eet_transform():
    @task
    def extract_staging(**context):
        from common.db import logged_step
        from dwh import duck, eet
        loads = eet.pending_loads()
        with logged_step(context["run_id"], DAG_ID, "extract_staging") as st:
            con = duck.connect()
            try:
                st.rows = eet.extract_staging(con, loads)
            finally:
                con.close()
        return [l[0] for l in loads]

    @task
    def eet_dimensions(**context):
        return _run("eet_dimensions", "load_dims", context)

    @task
    def fact_iot_reading(**context):
        """Includes the dynamic range validation against the medicines present in the zone / on the shipment."""
        return _run("fact_iot_reading", "load_fact_readings", context)

    @task
    def thermal_exposure_and_trace(**context):
        return _run("thermal_exposure_and_trace", "build_exposure_and_trace", context)

    @task
    def eet_quality_checks(**context):
        return _run("eet_quality_checks", "run_checks", context)

    @task
    def partition_reading_parquet(**context):
        return _run("partition_reading_parquet", "export_partitioned_parquet", context, read_only=True)

    @task
    def publish_eet_mart(**context):
        return _run("publish_eet_mart", "publish", context, read_only=True)

    @task
    def mark_loads_transformed(load_ids):
        from dwh import eet
        return eet.mark_transformed(load_ids)

    trigger_queries = TriggerDagRunOperator(task_id="trigger_query_layer", trigger_dag_id="p1_query_layer",
                                            wait_for_completion=False)
    trigger_storage = TriggerDagRunOperator(task_id="trigger_storage_metrics", trigger_dag_id="p1_storage_metrics",
                                            wait_for_completion=False)

    loads = extract_staging()
    steps = [eet_dimensions(), fact_iot_reading(), thermal_exposure_and_trace(), eet_quality_checks(),
             partition_reading_parquet(), publish_eet_mart()]
    loads >> steps[0]
    for a, b in zip(steps, steps[1:]):
        a >> b
    marked = mark_loads_transformed(loads)
    steps[-1] >> marked
    marked >> [trigger_queries, trigger_storage]


p3_eet_transform()
