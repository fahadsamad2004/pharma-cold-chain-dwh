-- requires: fact_inventory_snapshot
SELECT warehouse_name, count(*) FILTER (WHERE stock_status = 'Stocked out') AS stocked_out,
       count(*) FILTER (WHERE stock_status = 'At risk') AS at_risk
FROM agg_stock_position_daily
WHERE snapshot_date = (SELECT max(snapshot_date) FROM agg_stock_position_daily)
GROUP BY 1 ORDER BY 1;
