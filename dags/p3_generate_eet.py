"""DAG P3-1 - Data oversampling for the End-to-End Traceability (EET) mart: IoT sensor stream (file 07).
Trigger manually with refresh_no = 1 (Jan 2026) or 2 (Feb 2026); run the IER refresh of the same month first,
because the new shipments' loggers follow the shipments created by p2_generate_ier.
The month of readings is written to the stream queue data/stream/ (not to landing): p3_iot_microbatch picks it
up in micro-batches every minute -> stg.iot -> p3_eet_transform -> mart -> Grafana."""
from datetime import timedelta

import pendulum
from airflow.decorators import dag, task
from airflow.models.param import Param

from common.db import log_failure


@dag(dag_id="p3_generate_eet", schedule=None, start_date=pendulum.datetime(2026, 1, 1, tz="UTC"),
     catchup=False, max_active_runs=1, tags=["phase3", "eet", "generator"], doc_md=__doc__,
     default_args={"owner": "phase3", "retries": 1, "retry_delay": timedelta(seconds=20), "on_failure_callback": log_failure},
     params={"refresh_no": Param(1, type="integer", minimum=1, maximum=12,
                                 description="1 = Jan 2026, 2 = Feb 2026 (IoT history ends Dec 2025)")})
def p3_generate_eet():
    @task
    def plan(**context):
        from generator import generate
        return generate.plan(int(context["params"]["refresh_no"]))

    @task
    def generate_sensor_stream(p):
        """Zone loggers replay the same month a year earlier; shipment loggers follow this month's shipments."""
        from generator import generate_eet
        return generate_eet.generate_iot(p["refresh_no"])

    @task
    def log_generation_stats(p, result, **context):
        from generator import generate
        return generate.log_generation(context["run_id"], p["refresh_no"], [result])

    p = plan()
    log_generation_stats(p, generate_sensor_stream(p))


p3_generate_eet()
