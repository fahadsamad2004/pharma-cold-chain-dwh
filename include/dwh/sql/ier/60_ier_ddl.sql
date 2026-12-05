-- =====================================================================================
-- PHASE 2 - INVENTORY, EXPIRY & REPLENISHMENT (IER) DATA MART  (DuckDB). Safe to re-run.
-- Re-uses the CONFORMED dimensions of Phase 1: dim_date and dim_medicine (SCD Type 2).
-- Three facts share them, so together with Phase 1 the warehouse is a fact constellation:
--   fact_inventory_snapshot   periodic snapshot  (grain: warehouse lot x day)   <- file 04
--   fact_manufacturing_batch  accumulating snap. (grain: production batch)      <- file 02
--   fact_inbound_delivery     transaction        (grain: shipment line)         <- file 03
-- Conventions as Phase 1: *_key = surrogate key, -1 = Unknown member.
-- =====================================================================================
CREATE SCHEMA IF NOT EXISTS stage_ier;

CREATE SEQUENCE IF NOT EXISTS seq_warehouse START 1;
CREATE TABLE IF NOT EXISTS dim_warehouse (
    warehouse_key BIGINT, warehouse_id VARCHAR, warehouse_gln VARCHAR, warehouse_name VARCHAR,
    region VARCHAR, city VARCHAR, state VARCHAR, country_code VARCHAR, total_capacity_packs BIGINT,
    is_cold_chain_hub BOOLEAN, updated_at TIMESTAMP DEFAULT current_timestamp);

CREATE SEQUENCE IF NOT EXISTS seq_plant START 1;
CREATE TABLE IF NOT EXISTS dim_plant (
    plant_key BIGINT, plant_id VARCHAR, plant_gln VARCHAR, plant_name VARCHAR,
    updated_at TIMESTAMP DEFAULT current_timestamp);

CREATE SEQUENCE IF NOT EXISTS seq_carrier START 1;
CREATE TABLE IF NOT EXISTS dim_carrier (
    carrier_key BIGINT, carrier_id VARCHAR, carrier_name VARCHAR, updated_at TIMESTAMP DEFAULT current_timestamp);

CREATE SEQUENCE IF NOT EXISTS seq_zone START 1;
CREATE TABLE IF NOT EXISTS dim_storage_zone (
    zone_key BIGINT, storage_zone_id VARCHAR, warehouse_id VARCHAR, storage_condition VARCHAR,
    zone_type VARCHAR);

-- Batch dimension (SCD Type 1): one row per production batch. Holds the expiry date and the
-- batch's own cost per released pack, which values every lot of that batch.
CREATE SEQUENCE IF NOT EXISTS seq_batch START 1;
CREATE TABLE IF NOT EXISTS dim_batch (
    batch_key BIGINT, production_batch_id VARCHAR, manufacturing_order_id VARCHAR, medicine_id VARCHAR,
    plant_id VARCHAR, batch_status VARCHAR, quality_test_status VARCHAR, manufacturing_priority VARCHAR,
    demand_signal_source VARCHAR, release_date DATE, expiry_date DATE, shelf_life_days_at_release INTEGER,
    cost_per_released_pack_usd DOUBLE, deviation_flag VARCHAR, updated_at TIMESTAMP DEFAULT current_timestamp);

-- Junk dimension: the low-cardinality statuses/flags of a lot-day snapshot.
CREATE SEQUENCE IF NOT EXISTS seq_inv_status START 1;
CREATE TABLE IF NOT EXISTS dim_inventory_status (
    inv_status_key BIGINT, inventory_status VARCHAR, activity_status VARCHAR, stockout_flag VARCHAR,
    near_expiry_flag VARCHAR, fefo_compliance_flag VARCHAR, cycle_count_flag VARCHAR);

CREATE TABLE IF NOT EXISTS fact_inventory_snapshot (
    inventory_snapshot_key BIGINT, inventory_snapshot_id VARCHAR,
    snapshot_date DATE,                         -- partition column (monthly range partitions in Postgres)
    snapshot_date_key INTEGER, expiry_date_key INTEGER, warehouse_key BIGINT, medicine_key BIGINT,
    batch_key BIGINT, zone_key BIGINT, inv_status_key BIGINT,
    warehouse_lot_id VARCHAR, inbound_shipment_id VARCHAR, inbound_shipment_line INTEGER,   -- degenerate
    days_to_expiry INTEGER, opening_qty INTEGER, received_qty INTEGER, putaway_qty INTEGER,
    quarantine_qty INTEGER, available_qty INTEGER, reserved_qty INTEGER, picked_qty INTEGER,
    shipped_qty INTEGER, transfer_in_qty INTEGER, transfer_out_qty INTEGER, damaged_qty INTEGER,
    expired_qty INTEGER, adjustment_qty INTEGER, closing_qty INTEGER, cycle_count_variance INTEGER,
    dock_to_stock_hours DOUBLE, order_picking_accuracy_pct DOUBLE, allocated_bin_capacity INTEGER,
    unit_cost_usd DOUBLE, closing_value_usd DOUBLE, load_id VARCHAR, loaded_at TIMESTAMP DEFAULT current_timestamp);

CREATE TABLE IF NOT EXISTS fact_manufacturing_batch (
    batch_fact_key BIGINT, manufacturing_order_id VARCHAR, batch_key BIGINT, medicine_key BIGINT,
    plant_key BIGINT, order_date_key INTEGER, actual_start_date_key INTEGER, completion_date_key INTEGER,
    release_date_key INTEGER, expiry_date_key INTEGER, planning_run_type VARCHAR,
    planned_qty INTEGER, actual_qty INTEGER, rejected_qty INTEGER, released_qty INTEGER, yield_pct DOUBLE,
    planned_lead_time_days INTEGER, actual_lead_time_days INTEGER, order_to_release_days INTEGER,
    delay_days INTEGER, setup_hours DOUBLE, run_hours DOUBLE, downtime_hours DOUBLE,
    labor_cost_usd DOUBLE, material_cost_usd DOUBLE, overhead_cost_usd DOUBLE, total_cost_usd DOUBLE,
    cost_per_released_pack_usd DOUBLE, load_id VARCHAR, loaded_at TIMESTAMP DEFAULT current_timestamp);

CREATE TABLE IF NOT EXISTS fact_inbound_delivery (
    delivery_key BIGINT, shipment_id VARCHAR, shipment_line INTEGER, sscc18 VARCHAR,
    dispatch_date_key INTEGER, promised_date_key INTEGER, actual_delivery_date_key INTEGER,
    medicine_key BIGINT, batch_key BIGINT, plant_key BIGINT, warehouse_key BIGINT, carrier_key BIGINT,
    transport_mode VARCHAR, cold_chain_required VARCHAR, exception_reason VARCHAR,
    shipped_qty INTEGER, received_qty INTEGER, damaged_qty INTEGER, short_qty INTEGER,
    distance_miles DOUBLE, transit_hours DOUBLE, freight_cost_usd DOUBLE,
    on_time INTEGER, in_full INTEGER, otif INTEGER, temperature_excursion INTEGER,
    load_id VARCHAR, loaded_at TIMESTAMP DEFAULT current_timestamp);

-- Unknown members
INSERT INTO dim_warehouse (warehouse_key, warehouse_id, warehouse_name, region)
SELECT -1, 'UNKNOWN', 'Unknown', 'Unknown' WHERE NOT EXISTS (SELECT 1 FROM dim_warehouse WHERE warehouse_key = -1);
INSERT INTO dim_plant (plant_key, plant_id, plant_name)
SELECT -1, 'UNKNOWN', 'Unknown' WHERE NOT EXISTS (SELECT 1 FROM dim_plant WHERE plant_key = -1);
INSERT INTO dim_carrier (carrier_key, carrier_id, carrier_name)
SELECT -1, 'UNKNOWN', 'Unknown' WHERE NOT EXISTS (SELECT 1 FROM dim_carrier WHERE carrier_key = -1);
INSERT INTO dim_storage_zone (zone_key, storage_zone_id, zone_type)
SELECT -1, 'UNKNOWN', 'Unknown' WHERE NOT EXISTS (SELECT 1 FROM dim_storage_zone WHERE zone_key = -1);
INSERT INTO dim_batch (batch_key, production_batch_id, batch_status)
SELECT -1, 'UNKNOWN', 'Unknown' WHERE NOT EXISTS (SELECT 1 FROM dim_batch WHERE batch_key = -1);
INSERT INTO dim_inventory_status (inv_status_key, inventory_status, activity_status, stockout_flag,
       near_expiry_flag, fefo_compliance_flag, cycle_count_flag)
SELECT -1, 'Unknown', 'Unknown', 'Unknown', 'Unknown', 'Unknown', 'Unknown'
WHERE NOT EXISTS (SELECT 1 FROM dim_inventory_status WHERE inv_status_key = -1);

-- Role-playing view of the conformed date dimension
CREATE OR REPLACE VIEW dim_snapshot_date AS
  SELECT date_key AS snapshot_date_key, full_date AS snapshot_date, calendar_year AS snapshot_year,
         calendar_month AS snapshot_month, year_month AS snapshot_year_month FROM dim_date;
