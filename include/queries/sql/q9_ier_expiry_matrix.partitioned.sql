-- requires: fact_inventory_snapshot
-- Same query on the SnapshotDate-partitioned Parquet copy: only the latest month's files are read.
WITH f AS (SELECT * FROM read_parquet('{parquet_dir}/fact_inventory_snapshot/*/*/*.parquet', hive_partitioning = true)
           WHERE year = (SELECT max(year) FROM read_parquet('{parquet_dir}/fact_inventory_snapshot/*/*/*.parquet', hive_partitioning = true)))
SELECT w.warehouse_name,
       round(sum(f.closing_value_usd) FILTER (WHERE f.days_to_expiry BETWEEN 1 AND 30), 2) AS d0_30,
       round(sum(f.closing_value_usd) FILTER (WHERE f.days_to_expiry BETWEEN 31 AND 60), 2) AS d31_60,
       round(sum(f.closing_value_usd) FILTER (WHERE f.days_to_expiry BETWEEN 61 AND 90), 2) AS d61_90
FROM f JOIN dim_warehouse w ON w.warehouse_key = f.warehouse_key
WHERE f.snapshot_date = (SELECT max(snapshot_date) FROM f)
GROUP BY 1 ORDER BY 1;
