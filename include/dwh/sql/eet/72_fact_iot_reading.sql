-- fact_iot_reading: one row per sensor reading. Append-only and idempotent (anti-join on SensorReadingID).
-- DYNAMIC RANGE VALIDATION: every reading is checked against the limits of the MEDICINES that were really
-- there at that moment, not only the logger's configured range:
--   warehouse zone -> lots in that storage zone with stock on that day (fact_inventory_snapshot)
--   shipment       -> medicines on the shipment's lines (fact_inbound_delivery)
-- Strictest limits win (highest minimum, lowest maximum, lowest max humidity). A product_breach is a
-- reading outside those limits while product was present; a breach in an empty zone is not product exposure.
CREATE OR REPLACE TABLE stage_eet.new_readings AS
SELECT s.* FROM stage_eet.iot s
WHERE COALESCE(s.sourcestream, '') <> 'simulated_stream'
  AND NOT EXISTS (SELECT 1 FROM fact_iot_reading f WHERE f.sensor_reading_id = s.sensorreadingid)
QUALIFY row_number() OVER (PARTITION BY s.sensorreadingid ORDER BY s._loaded_at DESC) = 1;

CREATE OR REPLACE TEMP TABLE zone_limits AS
SELECT z.storage_zone_id, f.snapshot_date, max(m.storage_min_temp_c) AS pmin, min(m.storage_max_temp_c) AS pmax,
       min(m.max_humidity_pct) AS phum, count(*) AS lots, sum(f.closing_qty) AS packs
FROM fact_inventory_snapshot f
JOIN dim_storage_zone z ON z.zone_key = f.zone_key
JOIN dim_medicine m ON m.medicine_key = f.medicine_key
WHERE f.closing_qty > 0
  AND f.snapshot_date BETWEEN (SELECT min(TRY_CAST(eventtimestamputc AS TIMESTAMP))::DATE FROM stage_eet.new_readings)
                          AND (SELECT max(TRY_CAST(eventtimestamputc AS TIMESTAMP))::DATE FROM stage_eet.new_readings)
GROUP BY ALL;

CREATE OR REPLACE TEMP TABLE ship_limits AS
SELECT f.shipment_id, max(m.storage_min_temp_c) AS pmin, min(m.storage_max_temp_c) AS pmax,
       min(m.max_humidity_pct) AS phum, count(*) AS lots, sum(f.shipped_qty) AS packs
FROM fact_inbound_delivery f JOIN dim_medicine m ON m.medicine_key = f.medicine_key
GROUP BY 1;

INSERT INTO fact_iot_reading
WITH r AS (
    SELECT s.*, TRY_CAST(s.eventtimestamputc AS TIMESTAMP) AS ts, TRY_CAST(s.temperaturec AS DOUBLE) AS t,
           TRY_CAST(s.relativehumiditypct AS DOUBLE) AS h, TRY_CAST(s.storagemintempc AS DOUBLE) AS dmin,
           TRY_CAST(s.storagemaxtempc AS DOUBLE) AS dmax, TRY_CAST(s.maxhumiditypct AS DOUBLE) AS dhum,
           TRY_CAST(s.shockg AS DOUBLE) AS shock
    FROM stage_eet.new_readings s),
x AS (
    SELECT r.*, COALESCE(zl.pmin, sl.pmin) AS pmin, COALESCE(zl.pmax, sl.pmax) AS pmax, COALESCE(zl.phum, sl.phum) AS phum,
           COALESCE(zl.lots, sl.lots, 0) AS plots, COALESCE(zl.packs, sl.packs, 0) AS ppacks,
           CASE WHEN zl.storage_zone_id IS NOT NULL OR sl.shipment_id IS NOT NULL THEN 1 ELSE 0 END AS present
    FROM r
    LEFT JOIN zone_limits zl ON r.assettype = 'WarehouseZone' AND zl.storage_zone_id = r.storagezoneid AND zl.snapshot_date = r.ts::DATE
    LEFT JOIN ship_limits sl ON r.assettype = 'Shipment' AND sl.shipment_id = r.shipmentid)
SELECT (SELECT COALESCE(max(reading_key), 0) FROM fact_iot_reading) + row_number() OVER (ORDER BY x.ts, x.sensorreadingid),
       x.sensorreadingid, x.ts, x.ts::DATE, CAST(strftime(x.ts, '%Y%m%d') AS INTEGER), hour(x.ts),
       COALESCE(d.device_key, -1),
       COALESCE(w.warehouse_key, wv.warehouse_key, -1), COALESCE(z.zone_key, -1), COALESCE(v.vehicle_key, -1),
       COALESCE(a.alert_key, -1),
       TRY_CAST(x.ingestiontimestamputc AS TIMESTAMP), CAST(TRY_CAST(x.datalatencyseconds AS DOUBLE) AS INTEGER),
       CAST(TRY_CAST(x.eventsequencenumber AS DOUBLE) AS INTEGER),
       x.t, x.h, x.shock, TRY_CAST(x.batterylevelpct AS DOUBLE), CAST(TRY_CAST(x.signalstrengthdbm AS DOUBLE) AS INTEGER),
       TRY_CAST(x.latitude AS DOUBLE), TRY_CAST(x.longitude AS DOUBLE), CASE WHEN x.dooropenflag = 'Y' THEN 1 ELSE 0 END,
       x.dmin, x.dmax, x.dhum, x.pmin, x.pmax, x.phum, x.present, x.plots, x.ppacks,
       CASE WHEN x.t < x.dmin OR x.t > x.dmax THEN 1 ELSE 0 END,
       CASE WHEN x.h > x.dhum THEN 1 ELSE 0 END,
       CASE WHEN x.present = 1 AND (x.t < x.pmin OR x.t > x.pmax OR x.h > x.phum) THEN 1 ELSE 0 END,
       CASE WHEN x.shock >= 2.5 THEN 1 ELSE 0 END,
       round(greatest(x.t - COALESCE(x.pmax, x.dmax), COALESCE(x.pmin, x.dmin) - x.t, 0), 2),
       CASE WHEN x.assettype = 'Shipment' THEN 30 ELSE 180 END,
       CASE WHEN x.present = 1 AND (x.t < x.pmin OR x.t > x.pmax OR x.h > x.phum)
            THEN CASE WHEN x.assettype = 'Shipment' THEN 30 ELSE 180 END ELSE 0 END,
       CASE WHEN x.latearrivalflag = 'Y' THEN 1 ELSE 0 END, CASE WHEN x.readingquality = 'Valid' THEN 1 ELSE 0 END,
       x._load_id, current_timestamp
FROM x
LEFT JOIN dim_device d ON d.device_id = x.deviceid
LEFT JOIN dim_warehouse w ON w.warehouse_id = x.warehouseid
LEFT JOIN dim_vehicle v ON v.shipment_id = x.shipmentid
LEFT JOIN dim_warehouse wv ON wv.warehouse_id = v.destination_warehouse_id
LEFT JOIN dim_storage_zone z ON z.storage_zone_id = x.storagezoneid
LEFT JOIN dim_alert_status a
       ON a.alert_severity IS NOT DISTINCT FROM x.alertseverity AND a.temperature_breach IS NOT DISTINCT FROM x.temperaturebreachflag
      AND a.humidity_breach IS NOT DISTINCT FROM x.humiditybreachflag AND a.threshold_breach IS NOT DISTINCT FROM x.thresholdbreachflag
      AND a.door_open IS NOT DISTINCT FROM x.dooropenflag AND a.reading_quality IS NOT DISTINCT FROM x.readingquality
      AND a.late_arrival IS NOT DISTINCT FROM x.latearrivalflag
ORDER BY x.ts, x.sensorreadingid;
