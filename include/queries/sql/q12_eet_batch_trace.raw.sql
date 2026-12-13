-- requires: fact_iot_reading
-- Recall question: for every batch with a cold-chain excursion, how many lots, warehouses, pharmacies and packs on hand?
WITH exp AS (SELECT s.warehouse_lot_id, sum(r.exposure_min) AS m
             FROM fact_inventory_snapshot s JOIN fact_iot_reading r ON r.zone_key = s.zone_key AND r.event_date = s.snapshot_date
             WHERE s.closing_qty > 0 GROUP BY 1 HAVING sum(r.exposure_min) > 0)
SELECT b.production_batch_id, count(DISTINCT f.warehouse_lot_id) AS lots, count(DISTINCT f.warehouse_key) AS warehouses,
       count(DISTINCT sa.pharmacy_key) AS pharmacies, max(e.m) AS exposure_min
FROM exp e JOIN fact_inventory_snapshot f ON f.warehouse_lot_id = e.warehouse_lot_id
JOIN dim_batch b ON b.batch_key = f.batch_key
LEFT JOIN fact_sales sa ON sa.warehouse_lot_id = f.warehouse_lot_id
GROUP BY 1 ORDER BY 5 DESC LIMIT 20;
