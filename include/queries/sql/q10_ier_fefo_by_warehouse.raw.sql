-- requires: fact_inventory_snapshot
-- FEFO compliance % per warehouse and month (lot-days with a pick).
SELECT date_trunc('month', f.snapshot_date) AS month, w.warehouse_name,
       round(100.0 * count(*) FILTER (WHERE s.fefo_compliance_flag = 'Y') / count(*), 2) AS fefo_pct
FROM fact_inventory_snapshot f JOIN dim_warehouse w ON w.warehouse_key = f.warehouse_key
JOIN dim_inventory_status s ON s.inv_status_key = f.inv_status_key
WHERE f.shipped_qty > 0 GROUP BY 1, 2 ORDER BY 1, 2;
