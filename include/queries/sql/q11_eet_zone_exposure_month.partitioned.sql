-- requires: fact_iot_reading
-- Same question on the event-date-partitioned Parquet copy: only the latest year's files are read.
WITH r AS (SELECT * FROM read_parquet('{parquet_dir}/fact_iot_reading/*/*/*.parquet', hive_partitioning = true)
           WHERE year = (SELECT max(year) FROM read_parquet('{parquet_dir}/fact_iot_reading/*/*/*.parquet', hive_partitioning = true)))
SELECT z.storage_zone_id, count(*) AS readings, sum(r.product_breach) AS product_breaches, sum(r.exposure_min) AS exposure_min
FROM r JOIN dim_storage_zone z ON z.zone_key = r.zone_key
WHERE r.zone_key <> -1 AND r.event_date >= (SELECT date_trunc('month', max(event_date)) FROM r WHERE zone_key <> -1)
GROUP BY 1 ORDER BY 4 DESC, 1;
