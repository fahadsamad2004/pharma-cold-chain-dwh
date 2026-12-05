-- requires: fact_inventory_snapshot
SELECT warehouse_name,
       sum(value_usd) FILTER (WHERE expiry_bucket = '1 0-30 days') AS d0_30,
       sum(value_usd) FILTER (WHERE expiry_bucket = '2 31-60 days') AS d31_60,
       sum(value_usd) FILTER (WHERE expiry_bucket = '3 61-90 days') AS d61_90
FROM agg_expiry_risk_daily
WHERE snapshot_date = (SELECT max(snapshot_date) FROM agg_expiry_risk_daily)
GROUP BY 1 ORDER BY 1;
