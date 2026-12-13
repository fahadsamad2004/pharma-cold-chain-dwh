-- fact_thermal_exposure_hourly: hourly thermal exposure per device (rebuilt from the reading fact).
-- exposure_min = minutes a medicine was outside ITS limits (a zone reading stands for 180 min, a transit reading
-- for 30 min); degree_minutes = degrees outside x minutes (the usual "thermal budget" measure).
CREATE OR REPLACE TABLE fact_thermal_exposure_hourly AS
SELECT date_trunc('hour', r.event_ts) AS hour_ts, r.event_date, r.event_date_key, r.event_hour,
       r.device_key, r.warehouse_key, r.zone_key, r.vehicle_key,
       count(*) AS readings, round(min(r.temperature_c), 2) AS min_temp_c, round(avg(r.temperature_c), 2) AS avg_temp_c,
       round(max(r.temperature_c), 2) AS max_temp_c, round(max(r.humidity_pct), 1) AS max_humidity_pct,
       max(r.product_present) AS product_present, max(r.product_packs) AS product_packs,
       sum(r.temp_breach) AS temp_breach_readings, sum(r.humidity_breach) AS humidity_breach_readings,
       sum(r.product_breach) AS product_breach_readings,
       sum(CASE WHEN r.temp_breach = 1 OR r.humidity_breach = 1 THEN r.interval_min ELSE 0 END) AS device_breach_min,
       sum(r.exposure_min) AS exposure_min, round(sum(r.degrees_outside * r.exposure_min), 1) AS degree_minutes,
       sum(r.door_open) AS door_open_readings, round(max(r.shock_g), 3) AS max_shock_g, sum(r.shock_event) AS shock_events,
       sum(CASE WHEN a.alert_severity = 'Critical' THEN 1 ELSE 0 END) AS critical_alerts,
       sum(r.late_arrival) AS late_readings, round(avg(r.latency_sec), 1) AS avg_latency_sec
FROM fact_iot_reading r LEFT JOIN dim_alert_status a ON a.alert_key = r.alert_key
GROUP BY ALL
ORDER BY 1, 5;

-- fact_lot_trace: accumulating snapshot, one row per warehouse lot = the full chain
--   plant/batch (02) -> shipment line + transit telemetry (03, 07) -> warehouse lot + storage telemetry (04, 07)
--   -> pharmacy sales (05). Rebuilt each run so late events (new sales, later snapshots) update the row.
CREATE OR REPLACE TABLE fact_lot_trace AS
WITH lot AS (
    SELECT f.warehouse_lot_id, any_value(f.batch_key) AS batch_key, any_value(f.medicine_key) AS medicine_key,
           any_value(f.warehouse_key) AS warehouse_key, any_value(f.zone_key) AS zone_key,
           any_value(f.inbound_shipment_id) AS shipment_id, any_value(f.inbound_shipment_line) AS shipment_line,
           min(f.snapshot_date) AS first_snapshot, max(f.snapshot_date) AS last_snapshot,
           sum(f.received_qty) AS received_packs, sum(f.shipped_qty) AS dispatched_packs, sum(f.expired_qty) AS expired_packs,
           sum(f.damaged_qty) AS damaged_packs, arg_max(f.closing_qty, f.snapshot_date) AS on_hand_packs,
           arg_max(f.closing_value_usd, f.snapshot_date) AS on_hand_value_usd
    FROM fact_inventory_snapshot f GROUP BY 1),
transit AS (
    SELECT v.shipment_id, count(*) AS transit_readings, sum(r.exposure_min) AS transit_exposure_min,
           sum(r.shock_event) AS transit_shock_events, round(max(r.temperature_c), 2) AS transit_max_temp_c
    FROM fact_iot_reading r JOIN dim_vehicle v ON v.vehicle_key = r.vehicle_key WHERE r.vehicle_key <> -1 GROUP BY 1),
storage AS (   -- zone readings on the days the lot had stock in that zone
    SELECT s.warehouse_lot_id, count(r.reading_key) AS storage_readings, sum(r.exposure_min) AS storage_exposure_min,
           round(max(r.temperature_c), 2) AS storage_max_temp_c
    FROM fact_inventory_snapshot s
    JOIN fact_iot_reading r ON r.zone_key = s.zone_key AND r.event_date = s.snapshot_date
    WHERE s.closing_qty > 0 OR s.received_qty > 0 GROUP BY 1),
sold AS (
    SELECT warehouse_lot_id, sum(qty_sold) AS sold_packs, count(DISTINCT pharmacy_key) AS pharmacies_reached,
           min(sale_timestamp_utc)::DATE AS first_sale, max(sale_timestamp_utc)::DATE AS last_sale
    FROM fact_sales WHERE warehouse_lot_id IS NOT NULL GROUP BY 1)
SELECT l.warehouse_lot_id, l.batch_key, l.medicine_key, l.warehouse_key, l.zone_key,
       COALESCE(v.vehicle_key, -1) AS vehicle_key, l.shipment_id, l.shipment_line, b.production_batch_id,
       b.release_date, v.dispatch_date, v.delivery_date, l.first_snapshot, l.last_snapshot, s.first_sale, s.last_sale,
       l.received_packs, l.dispatched_packs, l.expired_packs, l.damaged_packs, l.on_hand_packs,
       round(l.on_hand_value_usd, 2) AS on_hand_value_usd,
       COALESCE(s.sold_packs, 0) AS sold_packs, COALESCE(s.pharmacies_reached, 0) AS pharmacies_reached,
       COALESCE(t.transit_readings, 0) AS transit_readings, COALESCE(t.transit_exposure_min, 0) AS transit_exposure_min,
       COALESCE(t.transit_shock_events, 0) AS transit_shock_events, t.transit_max_temp_c,
       COALESCE(st.storage_readings, 0) AS storage_readings, COALESCE(st.storage_exposure_min, 0) AS storage_exposure_min,
       st.storage_max_temp_c,
       CASE WHEN b.batch_key IS NOT NULL AND b.batch_key <> -1 AND b.release_date IS NOT NULL THEN 1 ELSE 0 END AS has_batch,
       CASE WHEN v.vehicle_key IS NOT NULL THEN 1 ELSE 0 END AS has_shipment,
       CASE WHEN COALESCE(t.transit_readings, 0) > 0 THEN 1 ELSE 0 END AS has_transit_iot,
       CASE WHEN COALESCE(st.storage_readings, 0) > 0 THEN 1 ELSE 0 END AS has_storage_iot,
       CASE WHEN s.sold_packs IS NOT NULL THEN 1 ELSE 0 END AS has_sales,
       CASE WHEN COALESCE(t.transit_exposure_min, 0) + COALESCE(st.storage_exposure_min, 0) > 0 THEN 'Exposed - QA review'
            WHEN COALESCE(t.transit_shock_events, 0) > 0 THEN 'Shock in transit - inspect'
            ELSE 'No excursion recorded' END AS cold_chain_status
FROM lot l
LEFT JOIN dim_batch b ON b.batch_key = l.batch_key
LEFT JOIN dim_vehicle v ON v.shipment_id = l.shipment_id
LEFT JOIN transit t ON t.shipment_id = l.shipment_id
LEFT JOIN storage st ON st.warehouse_lot_id = l.warehouse_lot_id
LEFT JOIN sold s ON s.warehouse_lot_id = l.warehouse_lot_id
ORDER BY l.first_snapshot, l.warehouse_lot_id;

-- agg_carrier_month: carrier performance per month of delivery (OTIF, freight efficiency, in-transit telemetry)
CREATE OR REPLACE TABLE agg_carrier_month AS
WITH tel AS (
    SELECT r.vehicle_key, sum(r.exposure_min) AS exposure_min, sum(r.shock_event) AS shock_events, count(*) AS readings
    FROM fact_iot_reading r WHERE r.vehicle_key <> -1 GROUP BY 1)
SELECT CAST(date_trunc('month', TRY_STRPTIME(CAST(f.actual_delivery_date_key AS VARCHAR), '%Y%m%d')) AS DATE) AS month_start,
       c.carrier_name, f.transport_mode,
       count(*) AS lines, count(DISTINCT f.shipment_id) AS shipments, sum(f.shipped_qty) AS shipped_packs,
       sum(f.on_time) AS on_time_lines, sum(f.in_full) AS in_full_lines, sum(f.otif) AS otif_lines,
       round(sum(f.freight_cost_usd), 2) AS freight_usd, round(sum(f.distance_miles), 0) AS distance_miles,
       round(avg(f.transit_hours), 1) AS avg_transit_h,
       sum(tl.exposure_min) AS transit_exposure_min, sum(tl.shock_events) AS shock_events,
       count(DISTINCT CASE WHEN tl.readings > 0 THEN f.shipment_id END) AS shipments_with_logger
FROM fact_inbound_delivery f
JOIN dim_carrier c ON c.carrier_key = f.carrier_key
LEFT JOIN dim_vehicle v ON v.shipment_id = f.shipment_id
LEFT JOIN tel tl
       ON tl.vehicle_key = v.vehicle_key AND f.shipment_line = 1        -- count a shipment's telemetry once
WHERE f.actual_delivery_date_key > 0
GROUP BY ALL
ORDER BY 1, 2, 3;
