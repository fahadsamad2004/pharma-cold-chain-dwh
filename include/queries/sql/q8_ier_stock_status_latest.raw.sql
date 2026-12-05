-- requires: fact_inventory_snapshot
-- Stock status per warehouse on the latest snapshot day, straight from the lot-level snapshot fact.
WITH d AS (SELECT f.snapshot_date, w.warehouse_name, m.medicine_id, max(m.safety_stock_days) AS ss,
                  sum(f.closing_qty) AS on_hand, sum(f.shipped_qty) AS shipped
           FROM fact_inventory_snapshot f JOIN dim_warehouse w ON w.warehouse_key = f.warehouse_key
           JOIN dim_medicine m ON m.medicine_key = f.medicine_key
           WHERE f.snapshot_date > (SELECT max(snapshot_date) - 28 FROM fact_inventory_snapshot)
           GROUP BY ALL),
a AS (SELECT warehouse_name, medicine_id, max(ss) AS ss, sum(shipped) / 28.0 AS adu,
             sum(on_hand) FILTER (WHERE snapshot_date = (SELECT max(snapshot_date) FROM d)) AS on_hand
      FROM d GROUP BY ALL)
SELECT warehouse_name, count(*) FILTER (WHERE COALESCE(on_hand, 0) = 0 AND adu > 0) AS stocked_out,
       count(*) FILTER (WHERE on_hand > 0 AND adu > 0 AND on_hand / adu < ss) AS at_risk
FROM a GROUP BY 1 ORDER BY 1;
