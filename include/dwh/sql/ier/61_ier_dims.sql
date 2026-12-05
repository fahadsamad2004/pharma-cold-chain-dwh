-- SCD Type 1 dimensions of the IER mart, derived from the staged files 02 / 03 / 04.
-- ---------------------------------------------------------------- dim_warehouse
CREATE OR REPLACE TEMP TABLE src_wh AS
WITH snap AS (
    SELECT warehouseid AS warehouse_id, arg_max(warehousegln, snapshotdate) AS warehouse_gln,
           arg_max(warehousename, snapshotdate) AS warehouse_name,
           CAST(TRY_CAST(arg_max(warehousetotalcapacitypacks, snapshotdate) AS DOUBLE) AS BIGINT) AS cap,
           bool_or(storagecondition = '2-8 C') AS has_cold
    FROM stage_ier.warehouse WHERE warehouseid IS NOT NULL GROUP BY 1),
dlv AS (
    SELECT destinationwarehouseid AS warehouse_id, arg_max(destinationwarehousegln, dispatchdate) AS gln,
           arg_max(destinationwarehousename, dispatchdate) AS name, arg_max(destinationcity, dispatchdate) AS city,
           arg_max(destinationstate, dispatchdate) AS state, arg_max(destinationcountrycode, dispatchdate) AS cc
    FROM stage_ier.delivery WHERE destinationwarehouseid IS NOT NULL GROUP BY 1)
SELECT COALESCE(s.warehouse_id, d.warehouse_id) AS warehouse_id,
       COALESCE(s.warehouse_gln, d.gln) AS warehouse_gln, COALESCE(s.warehouse_name, d.name) AS warehouse_name,
       trim(replace(replace(COALESCE(s.warehouse_name, d.name), 'Distribution Center', ''), 'Cold Chain Hub', '')) AS region,
       d.city, d.state, d.cc AS country_code, s.cap AS total_capacity_packs,
       COALESCE(s.warehouse_name, d.name) ILIKE '%cold chain%' AS is_cold_chain_hub
FROM snap s FULL OUTER JOIN dlv d ON d.warehouse_id = s.warehouse_id;

UPDATE dim_warehouse w SET warehouse_gln = COALESCE(s.warehouse_gln, w.warehouse_gln),
       warehouse_name = COALESCE(s.warehouse_name, w.warehouse_name), region = COALESCE(s.region, w.region),
       city = COALESCE(s.city, w.city), state = COALESCE(s.state, w.state),
       country_code = COALESCE(s.country_code, w.country_code),
       total_capacity_packs = COALESCE(s.total_capacity_packs, w.total_capacity_packs),
       is_cold_chain_hub = s.is_cold_chain_hub, updated_at = current_timestamp
FROM src_wh s WHERE w.warehouse_id = s.warehouse_id;
INSERT INTO dim_warehouse (warehouse_key, warehouse_id, warehouse_gln, warehouse_name, region, city, state,
       country_code, total_capacity_packs, is_cold_chain_hub)
SELECT nextval('seq_warehouse'), warehouse_id, warehouse_gln, warehouse_name, region, city, state, country_code,
       total_capacity_packs, is_cold_chain_hub
FROM src_wh s WHERE NOT EXISTS (SELECT 1 FROM dim_warehouse w WHERE w.warehouse_id = s.warehouse_id)
ORDER BY warehouse_id;

-- ---------------------------------------------------------------- dim_plant (origin of shipments + batches)
CREATE OR REPLACE TEMP TABLE src_plant AS
SELECT plant_id, max(plant_gln) AS plant_gln, max(plant_name) AS plant_name FROM (
    SELECT originplantid AS plant_id, originplantgln AS plant_gln, originplantname AS plant_name FROM stage_ier.delivery
    UNION ALL SELECT plantid, NULL, NULL FROM stage_ier.manufacturing) WHERE plant_id IS NOT NULL GROUP BY 1;
UPDATE dim_plant p SET plant_gln = COALESCE(s.plant_gln, p.plant_gln), plant_name = COALESCE(s.plant_name, p.plant_name),
       updated_at = current_timestamp FROM src_plant s WHERE p.plant_id = s.plant_id;
INSERT INTO dim_plant (plant_key, plant_id, plant_gln, plant_name)
SELECT nextval('seq_plant'), plant_id, plant_gln, COALESCE(plant_name, 'Plant ' || plant_id) FROM src_plant s
WHERE NOT EXISTS (SELECT 1 FROM dim_plant p WHERE p.plant_id = s.plant_id) ORDER BY plant_id;

-- ---------------------------------------------------------------- dim_carrier
INSERT INTO dim_carrier (carrier_key, carrier_id, carrier_name)
SELECT nextval('seq_carrier'), carrierid, carrier_name FROM (
    SELECT carrierid, arg_max(carriername, dispatchdate) AS carrier_name FROM stage_ier.delivery
    WHERE carrierid IS NOT NULL GROUP BY 1) s
WHERE NOT EXISTS (SELECT 1 FROM dim_carrier c WHERE c.carrier_id = s.carrierid) ORDER BY carrierid;

-- ---------------------------------------------------------------- dim_storage_zone
INSERT INTO dim_storage_zone (zone_key, storage_zone_id, warehouse_id, storage_condition, zone_type)
SELECT nextval('seq_zone'), storagezoneid, warehouseid, storagecondition,
       CASE WHEN storagezoneid LIKE '%-COLD-%' THEN 'Cold room (2-8 C)' ELSE 'Ambient (15-25 C)' END
FROM (SELECT DISTINCT storagezoneid, warehouseid, storagecondition FROM stage_ier.warehouse
      WHERE storagezoneid IS NOT NULL) s
WHERE NOT EXISTS (SELECT 1 FROM dim_storage_zone z WHERE z.storage_zone_id = s.storagezoneid)
ORDER BY storagezoneid;

-- ---------------------------------------------------------------- dim_batch (from file 02; lots/shipments of
-- a batch that is not in file 02 get a minimal row so nothing is lost)
CREATE OR REPLACE TEMP TABLE src_batch AS
SELECT productionbatchid AS production_batch_id, manufacturingorderid AS manufacturing_order_id,
       medicineid AS medicine_id, plantid AS plant_id, batchstatus AS batch_status,
       qualityteststatus AS quality_test_status, manufacturingpriority AS manufacturing_priority,
       demandsignalsource AS demand_signal_source, TRY_CAST(batchreleasedate AS DATE) AS release_date,
       TRY_CAST(expirydate AS DATE) AS expiry_date,
       date_diff('day', TRY_CAST(batchreleasedate AS DATE), TRY_CAST(expirydate AS DATE)) AS shelf_life_days_at_release,
       TRY_CAST(costperreleasedpackusd AS DOUBLE) AS cost_per_released_pack_usd, deviationflag AS deviation_flag
FROM stage_ier.manufacturing WHERE productionbatchid IS NOT NULL
QUALIFY row_number() OVER (PARTITION BY productionbatchid ORDER BY _loaded_at DESC) = 1;
UPDATE dim_batch b SET manufacturing_order_id = s.manufacturing_order_id, medicine_id = s.medicine_id,
       plant_id = s.plant_id, batch_status = s.batch_status, quality_test_status = s.quality_test_status,
       manufacturing_priority = s.manufacturing_priority, demand_signal_source = s.demand_signal_source,
       release_date = s.release_date, expiry_date = s.expiry_date,
       shelf_life_days_at_release = s.shelf_life_days_at_release,
       cost_per_released_pack_usd = s.cost_per_released_pack_usd, deviation_flag = s.deviation_flag,
       updated_at = current_timestamp
FROM src_batch s WHERE b.production_batch_id = s.production_batch_id;
INSERT INTO dim_batch (batch_key, production_batch_id, manufacturing_order_id, medicine_id, plant_id, batch_status,
       quality_test_status, manufacturing_priority, demand_signal_source, release_date, expiry_date,
       shelf_life_days_at_release, cost_per_released_pack_usd, deviation_flag)
SELECT nextval('seq_batch'), * FROM src_batch s
WHERE NOT EXISTS (SELECT 1 FROM dim_batch b WHERE b.production_batch_id = s.production_batch_id)
ORDER BY release_date, production_batch_id;
INSERT INTO dim_batch (batch_key, production_batch_id, medicine_id, batch_status, expiry_date)
SELECT nextval('seq_batch'), productionbatchid, any_value(medicineid), 'Not in manufacturing file',
       max(TRY_CAST(batchexpirydate AS DATE))
FROM stage_ier.warehouse w
WHERE productionbatchid IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM dim_batch b WHERE b.production_batch_id = w.productionbatchid)
GROUP BY productionbatchid;

-- ---------------------------------------------------------------- dim_inventory_status (junk)
INSERT INTO dim_inventory_status (inv_status_key, inventory_status, activity_status, stockout_flag,
       near_expiry_flag, fefo_compliance_flag, cycle_count_flag)
SELECT nextval('seq_inv_status'), * FROM (
    SELECT DISTINCT inventorystatus, warehouseactivitystatus, stockoutflag, nearexpiryflag,
           fefocomplianceflag, cyclecountperformedflag FROM stage_ier.warehouse) s
WHERE NOT EXISTS (SELECT 1 FROM dim_inventory_status d
    WHERE d.inventory_status IS NOT DISTINCT FROM s.inventorystatus
      AND d.activity_status IS NOT DISTINCT FROM s.warehouseactivitystatus
      AND d.stockout_flag IS NOT DISTINCT FROM s.stockoutflag
      AND d.near_expiry_flag IS NOT DISTINCT FROM s.nearexpiryflag
      AND d.fefo_compliance_flag IS NOT DISTINCT FROM s.fefocomplianceflag
      AND d.cycle_count_flag IS NOT DISTINCT FROM s.cyclecountperformedflag)
ORDER BY ALL;
