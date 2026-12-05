-- requires: fact_inventory_snapshot
SELECT month_start AS month, warehouse_name, fefo_compliance_pct AS fefo_pct
FROM agg_fefo_warehouse_month ORDER BY 1, 2;
