-- =====================================================================================
-- PHASE 3 - END-TO-END TRACEABILITY & COLD-CHAIN (EET) DATA MART (DuckDB). Safe to re-run.
-- Conformed dimensions re-used from Phases 1-2: dim_date, dim_medicine (SCD2), dim_warehouse,
-- dim_storage_zone, dim_batch, dim_plant, dim_carrier; conformed facts read for traceability:
-- fact_inbound_delivery, fact_inventory_snapshot (Phase 2) and fact_sales (Phase 1).
-- New:  dim_device, dim_vehicle, dim_alert_status (junk)
--       fact_iot_reading             transaction fact      (grain: one sensor reading)  <- file 07
--       fact_thermal_exposure_hourly periodic snapshot     (grain: device x hour)
--       fact_lot_trace               accumulating snapshot (grain: warehouse lot, batch -> sale)
-- =====================================================================================
CREATE SCHEMA IF NOT EXISTS stage_eet;

CREATE SEQUENCE IF NOT EXISTS seq_device START 1;
CREATE TABLE IF NOT EXISTS dim_device (
    device_key BIGINT, device_id VARCHAR, device_type VARCHAR, asset_type VARCHAR, source_stream VARCHAR,
    warehouse_id VARCHAR, storage_zone_id VARCHAR, shipment_id VARCHAR, reading_interval_min INTEGER,
    first_reading_ts TIMESTAMP, last_reading_ts TIMESTAMP, updated_at TIMESTAMP DEFAULT current_timestamp);

-- The source has no vehicle id: the in-transit "vehicle" is the shipment's conveyance (one GPS logger per
-- shipment), described by carrier, transport mode, lane and cold-chain requirement.
CREATE SEQUENCE IF NOT EXISTS seq_vehicle START 1;
CREATE TABLE IF NOT EXISTS dim_vehicle (
    vehicle_key BIGINT, shipment_id VARCHAR, sscc18 VARCHAR, carrier_id VARCHAR, carrier_name VARCHAR,
    transport_mode VARCHAR, cold_chain_required VARCHAR, origin_plant_id VARCHAR, destination_warehouse_id VARCHAR,
    lane VARCHAR, dispatch_date DATE, delivery_date DATE, transit_hours DOUBLE, shipment_lines INTEGER,
    updated_at TIMESTAMP DEFAULT current_timestamp);

CREATE SEQUENCE IF NOT EXISTS seq_alert START 1;
CREATE TABLE IF NOT EXISTS dim_alert_status (
    alert_key BIGINT, alert_severity VARCHAR, temperature_breach VARCHAR, humidity_breach VARCHAR,
    threshold_breach VARCHAR, door_open VARCHAR, reading_quality VARCHAR, late_arrival VARCHAR);

CREATE TABLE IF NOT EXISTS fact_iot_reading (
    reading_key BIGINT, sensor_reading_id VARCHAR,
    event_ts TIMESTAMP, event_date DATE,              -- partition column (monthly RANGE partitions in Postgres)
    event_date_key INTEGER, event_hour INTEGER,
    device_key BIGINT, warehouse_key BIGINT, zone_key BIGINT, vehicle_key BIGINT, alert_key BIGINT,
    ingestion_ts TIMESTAMP, latency_sec INTEGER, event_sequence INTEGER,
    temperature_c DOUBLE, humidity_pct DOUBLE, shock_g DOUBLE, battery_pct DOUBLE, signal_dbm INTEGER,
    latitude DOUBLE, longitude DOUBLE, door_open INTEGER,
    device_min_c DOUBLE, device_max_c DOUBLE, device_max_humidity DOUBLE,
    product_min_c DOUBLE, product_max_c DOUBLE, product_max_humidity DOUBLE,   -- strictest medicine limits present
    product_present INTEGER, product_lots INTEGER, product_packs INTEGER,
    temp_breach INTEGER, humidity_breach INTEGER, product_breach INTEGER, shock_event INTEGER,
    degrees_outside DOUBLE, interval_min INTEGER, exposure_min INTEGER,
    late_arrival INTEGER, valid_quality INTEGER, load_id VARCHAR, loaded_at TIMESTAMP DEFAULT current_timestamp);

INSERT INTO dim_device (device_key, device_id, device_type, asset_type)
SELECT -1, 'UNKNOWN', 'Unknown', 'Unknown' WHERE NOT EXISTS (SELECT 1 FROM dim_device WHERE device_key = -1);
INSERT INTO dim_vehicle (vehicle_key, shipment_id, carrier_name, transport_mode, lane)
SELECT -1, 'n/a (warehouse zone)', 'n/a', 'n/a', 'n/a' WHERE NOT EXISTS (SELECT 1 FROM dim_vehicle WHERE vehicle_key = -1);
INSERT INTO dim_alert_status (alert_key, alert_severity) SELECT -1, 'Unknown'
WHERE NOT EXISTS (SELECT 1 FROM dim_alert_status WHERE alert_key = -1);
