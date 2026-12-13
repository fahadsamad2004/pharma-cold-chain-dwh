-- ---------------------------------------------------------------- dim_device (SCD1, first/last seen widen)
CREATE OR REPLACE TEMP TABLE src_dev AS
SELECT deviceid AS device_id, any_value(devicetype) AS device_type, any_value(assettype) AS asset_type,
       any_value(sourcestream) AS source_stream, any_value(warehouseid) AS warehouse_id,
       any_value(storagezoneid) AS storage_zone_id, any_value(shipmentid) AS shipment_id,
       CASE WHEN any_value(assettype) = 'Shipment' THEN 30 ELSE 180 END AS reading_interval_min,
       min(TRY_CAST(eventtimestamputc AS TIMESTAMP)) AS first_ts, max(TRY_CAST(eventtimestamputc AS TIMESTAMP)) AS last_ts
FROM stage_eet.iot WHERE deviceid IS NOT NULL AND COALESCE(sourcestream, '') <> 'simulated_stream' GROUP BY 1;
UPDATE dim_device d SET last_reading_ts = greatest(d.last_reading_ts, s.last_ts),
       first_reading_ts = least(d.first_reading_ts, s.first_ts), updated_at = current_timestamp
FROM src_dev s WHERE d.device_id = s.device_id;
INSERT INTO dim_device (device_key, device_id, device_type, asset_type, source_stream, warehouse_id, storage_zone_id,
       shipment_id, reading_interval_min, first_reading_ts, last_reading_ts)
SELECT nextval('seq_device'), * FROM src_dev s
WHERE NOT EXISTS (SELECT 1 FROM dim_device d WHERE d.device_id = s.device_id) ORDER BY device_id;

-- ---------------------------------------------------------------- conformed dim_storage_zone (Phase 2) extended:
-- the IoT file monitors cold rooms in every warehouse, but file 04 only ever stores cold-chain stock at WH006,
-- so cold rooms WH001-WH005 are new zone members (they never hold stock - important for exposure analysis).
INSERT INTO dim_storage_zone (zone_key, storage_zone_id, warehouse_id, storage_condition, zone_type)
SELECT nextval('seq_zone'), storagezoneid, any_value(warehouseid),
       CASE WHEN any_value(storagemaxtempc) = '8' THEN '2-8 C' ELSE '15-25 C' END,
       CASE WHEN storagezoneid LIKE '%-COLD-%' THEN 'Cold room (2-8 C)' ELSE 'Ambient (15-25 C)' END
FROM stage_eet.iot s
WHERE assettype = 'WarehouseZone' AND storagezoneid IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM dim_storage_zone z WHERE z.storage_zone_id = s.storagezoneid)
GROUP BY storagezoneid ORDER BY storagezoneid;

-- ---------------------------------------------------------------- dim_vehicle (one per shipment, from the
-- conformed Phase 2 delivery fact; refreshed for every shipment so late deliveries update their dates)
CREATE OR REPLACE TEMP TABLE src_veh AS
SELECT f.shipment_id, any_value(f.sscc18) AS sscc18, any_value(c.carrier_id) AS carrier_id,
       any_value(c.carrier_name) AS carrier_name, any_value(f.transport_mode) AS transport_mode,
       max(f.cold_chain_required) AS cold_chain_required, any_value(p.plant_id) AS origin_plant_id,
       any_value(w.warehouse_id) AS destination_warehouse_id,
       any_value(p.plant_id) || ' -> ' || any_value(w.region) AS lane,
       min(strptime(CAST(f.dispatch_date_key AS VARCHAR), '%Y%m%d'))::DATE AS dispatch_date,
       max(TRY_STRPTIME(CAST(f.actual_delivery_date_key AS VARCHAR), '%Y%m%d'))::DATE AS delivery_date,
       max(f.transit_hours) AS transit_hours, count(*) AS shipment_lines
FROM fact_inbound_delivery f
LEFT JOIN dim_carrier c ON c.carrier_key = f.carrier_key
LEFT JOIN dim_plant p ON p.plant_key = f.plant_key
LEFT JOIN dim_warehouse w ON w.warehouse_key = f.warehouse_key
GROUP BY f.shipment_id;
UPDATE dim_vehicle v SET sscc18 = s.sscc18, carrier_id = s.carrier_id, carrier_name = s.carrier_name,
       transport_mode = s.transport_mode, cold_chain_required = s.cold_chain_required, origin_plant_id = s.origin_plant_id,
       destination_warehouse_id = s.destination_warehouse_id, lane = s.lane, dispatch_date = s.dispatch_date,
       delivery_date = s.delivery_date, transit_hours = s.transit_hours, shipment_lines = s.shipment_lines,
       updated_at = current_timestamp
FROM src_veh s WHERE v.shipment_id = s.shipment_id;
INSERT INTO dim_vehicle (vehicle_key, shipment_id, sscc18, carrier_id, carrier_name, transport_mode, cold_chain_required,
       origin_plant_id, destination_warehouse_id, lane, dispatch_date, delivery_date, transit_hours, shipment_lines)
SELECT nextval('seq_vehicle'), * FROM src_veh s
WHERE NOT EXISTS (SELECT 1 FROM dim_vehicle v WHERE v.shipment_id = s.shipment_id) ORDER BY dispatch_date, shipment_id;

-- ---------------------------------------------------------------- dim_alert_status (junk)
INSERT INTO dim_alert_status (alert_key, alert_severity, temperature_breach, humidity_breach, threshold_breach,
       door_open, reading_quality, late_arrival)
SELECT nextval('seq_alert'), * FROM (
    SELECT DISTINCT alertseverity, temperaturebreachflag, humiditybreachflag, thresholdbreachflag, dooropenflag,
           readingquality, latearrivalflag FROM stage_eet.iot) s
WHERE NOT EXISTS (SELECT 1 FROM dim_alert_status a
    WHERE a.alert_severity IS NOT DISTINCT FROM s.alertseverity AND a.temperature_breach IS NOT DISTINCT FROM s.temperaturebreachflag
      AND a.humidity_breach IS NOT DISTINCT FROM s.humiditybreachflag AND a.threshold_breach IS NOT DISTINCT FROM s.thresholdbreachflag
      AND a.door_open IS NOT DISTINCT FROM s.dooropenflag AND a.reading_quality IS NOT DISTINCT FROM s.readingquality
      AND a.late_arrival IS NOT DISTINCT FROM s.latearrivalflag)
ORDER BY ALL;
