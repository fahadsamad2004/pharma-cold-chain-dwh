-- Summary tables for the IER dashboards. Rebuilt in full after every load (derived data; the facts
-- hold the history). Business rules (proposed assumptions, see docs/assumptions.md):
--   avg daily demand (ADU) = mean packs shipped per day over the trailing 28 days
--   days of cover          = on-hand packs / ADU
--   Stocked out            = on hand 0 while there was demand in the last 28 days
--   At risk                = days of cover < safety-stock days (dim_medicine)
--   Overstock              = days of cover > 2 x (safety stock + review cycle + manufacturing lead time)
--   Healthy                = in between;  No demand = stock but no shipments in 28 days
--   Suggested reorder qty  = ADU x (safety stock + review cycle + lead time) - on hand (when At risk / Stocked out)

-- ---------------------------------------------------------------- 1. stock position, warehouse x medicine x day
CREATE OR REPLACE TABLE agg_stock_position_daily AS
WITH daily AS (
    SELECT f.snapshot_date, w.warehouse_id, m.medicine_id,
           sum(f.closing_qty) AS on_hand, sum(f.available_qty) AS available, sum(f.shipped_qty) AS shipped,
           sum(f.received_qty) AS received, sum(f.expired_qty) AS expired, sum(f.closing_value_usd) AS on_hand_value_usd
    FROM fact_inventory_snapshot f
    JOIN dim_warehouse w ON w.warehouse_key = f.warehouse_key
    JOIN dim_medicine m ON m.medicine_key = f.medicine_key
    GROUP BY ALL),
span AS (SELECT warehouse_id, medicine_id, min(snapshot_date) AS first_day FROM daily GROUP BY ALL),
cal AS (SELECT CAST(d AS DATE) AS snapshot_date FROM generate_series(
            (SELECT min(snapshot_date) FROM daily), (SELECT max(snapshot_date) FROM daily), INTERVAL 1 DAY) t(d)),
grid AS (SELECT c.snapshot_date, s.warehouse_id, s.medicine_id FROM span s JOIN cal c ON c.snapshot_date >= s.first_day),
filled AS (
    SELECT g.*, COALESCE(d.on_hand, 0) AS on_hand, COALESCE(d.available, 0) AS available,
           COALESCE(d.shipped, 0) AS shipped, COALESCE(d.received, 0) AS received, COALESCE(d.expired, 0) AS expired,
           COALESCE(d.on_hand_value_usd, 0) AS on_hand_value_usd,
           avg(COALESCE(d.shipped, 0)) OVER (PARTITION BY g.warehouse_id, g.medicine_id ORDER BY g.snapshot_date
                                             ROWS BETWEEN 27 PRECEDING AND CURRENT ROW) AS adu
    FROM grid g LEFT JOIN daily d USING (snapshot_date, warehouse_id, medicine_id)),
cur_med AS (SELECT * FROM dim_medicine WHERE is_current AND medicine_key <> -1)
SELECT f.snapshot_date, f.warehouse_id, w.warehouse_name, w.region, f.medicine_id, cm.generic_name,
       cm.disease_category, cm.cold_chain_flag,
       f.on_hand, f.available, f.shipped, f.received, f.expired, round(f.on_hand_value_usd, 2) AS on_hand_value_usd,
       round(f.adu, 2) AS adu, round(f.on_hand / NULLIF(f.adu, 0), 1) AS days_of_cover,
       cm.safety_stock_days, 2 * (cm.safety_stock_days + cm.reorder_review_cycle_days + cm.mfg_lead_time_days) AS max_cover_days,
       CASE WHEN f.on_hand = 0 AND f.adu > 0 THEN 'Stocked out'
            WHEN f.adu = 0 AND f.on_hand > 0 THEN 'No demand'
            WHEN f.adu = 0 THEN 'Inactive'
            WHEN f.on_hand / f.adu < cm.safety_stock_days THEN 'At risk'
            WHEN f.on_hand / f.adu > 2 * (cm.safety_stock_days + cm.reorder_review_cycle_days + cm.mfg_lead_time_days) THEN 'Overstock'
            ELSE 'Healthy' END AS stock_status,
       CASE WHEN f.adu > 0 AND f.on_hand / f.adu < cm.safety_stock_days
            THEN CAST(round(f.adu * (cm.safety_stock_days + cm.reorder_review_cycle_days + cm.mfg_lead_time_days) - f.on_hand) AS INTEGER)
            ELSE 0 END AS suggested_reorder_qty
FROM filled f
JOIN dim_warehouse w ON w.warehouse_id = f.warehouse_id
LEFT JOIN cur_med cm ON cm.medicine_id = f.medicine_id
WHERE f.on_hand > 0 OR f.adu > 0                 -- drop pairs that are long inactive
ORDER BY f.snapshot_date, f.warehouse_id, f.medicine_id;

-- ---------------------------------------------------------------- 2. expiry buckets, warehouse x medicine x day
CREATE OR REPLACE TABLE agg_expiry_risk_daily AS
SELECT f.snapshot_date, w.warehouse_id, w.warehouse_name, w.region, m.medicine_id, m.generic_name,
       m.disease_category, m.cold_chain_flag,
       CASE WHEN f.days_to_expiry <= 0 THEN '0 Expired'
            WHEN f.days_to_expiry <= 30 THEN '1 0-30 days'
            WHEN f.days_to_expiry <= 60 THEN '2 31-60 days'
            WHEN f.days_to_expiry <= 90 THEN '3 61-90 days'
            WHEN f.days_to_expiry <= 180 THEN '4 91-180 days'
            ELSE '5 >180 days' END AS expiry_bucket,
       count(*) AS lots, sum(f.closing_qty) AS packs, round(sum(f.closing_value_usd), 2) AS value_usd,
       sum(f.expired_qty) AS expired_packs,
       round(sum(f.expired_qty * f.unit_cost_usd), 2) AS expired_value_usd,
       -- stock that can no longer be sold to customers who require a minimum remaining shelf life (MRSL)
       sum(f.closing_qty) FILTER (WHERE f.days_to_expiry < m.min_remaining_shelf_life_days) AS below_mrsl_packs,
       round(sum(f.closing_value_usd) FILTER (WHERE f.days_to_expiry < m.min_remaining_shelf_life_days), 2) AS below_mrsl_value_usd,
       min(f.days_to_expiry) AS min_days_to_expiry
FROM fact_inventory_snapshot f
JOIN dim_warehouse w ON w.warehouse_key = f.warehouse_key
JOIN dim_medicine m ON m.medicine_key = f.medicine_key
GROUP BY ALL
ORDER BY 1, 2, 5;

-- ---------------------------------------------------------------- 3. FEFO / warehouse operations, warehouse x month
CREATE OR REPLACE TABLE agg_fefo_warehouse_month AS
SELECT CAST(date_trunc('month', f.snapshot_date) AS DATE) AS month_start, w.warehouse_id, w.warehouse_name, w.region,
       count(*) FILTER (WHERE f.shipped_qty > 0) AS picking_lot_days,
       count(*) FILTER (WHERE f.shipped_qty > 0 AND s.fefo_compliance_flag = 'N') AS non_fefo_lot_days,
       round(100.0 * count(*) FILTER (WHERE f.shipped_qty > 0 AND s.fefo_compliance_flag = 'Y')
             / NULLIF(count(*) FILTER (WHERE f.shipped_qty > 0), 0), 2) AS fefo_compliance_pct,
       sum(f.shipped_qty) AS shipped_packs,
       sum(f.shipped_qty) FILTER (WHERE s.fefo_compliance_flag = 'N') AS non_fefo_packs,
       round(avg(f.order_picking_accuracy_pct), 2) AS picking_accuracy_pct,
       round(avg(f.dock_to_stock_hours), 1) AS dock_to_stock_hours,
       count(*) FILTER (WHERE s.cycle_count_flag = 'Y') AS cycle_counts,
       sum(abs(f.cycle_count_variance)) AS cycle_count_abs_variance,
       sum(f.expired_qty) AS expired_packs, sum(f.damaged_qty) AS damaged_packs,
       max(f.snapshot_date) AS last_snapshot_date
FROM fact_inventory_snapshot f
JOIN dim_warehouse w ON w.warehouse_key = f.warehouse_key
JOIN dim_inventory_status s ON s.inv_status_key = f.inv_status_key
GROUP BY ALL
ORDER BY 1, 2;
