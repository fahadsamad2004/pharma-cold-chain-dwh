-- requires: fact_inventory_snapshot
-- Near-expiry risk matrix (value by warehouse x 30/60/90-day bucket) on the latest day.
SELECT w.warehouse_name,
       round(sum(f.closing_value_usd) FILTER (WHERE f.days_to_expiry BETWEEN 1 AND 30), 2) AS d0_30,
       round(sum(f.closing_value_usd) FILTER (WHERE f.days_to_expiry BETWEEN 31 AND 60), 2) AS d31_60,
       round(sum(f.closing_value_usd) FILTER (WHERE f.days_to_expiry BETWEEN 61 AND 90), 2) AS d61_90
FROM fact_inventory_snapshot f JOIN dim_warehouse w ON w.warehouse_key = f.warehouse_key
WHERE f.snapshot_date = (SELECT max(snapshot_date) FROM fact_inventory_snapshot)
GROUP BY 1 ORDER BY 1;
