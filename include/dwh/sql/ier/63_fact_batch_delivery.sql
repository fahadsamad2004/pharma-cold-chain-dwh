-- fact_manufacturing_batch: accumulating snapshot, grain = one production batch (manufacturing order).
CREATE OR REPLACE TABLE stage_ier.new_batches AS
SELECT s.* FROM stage_ier.manufacturing s
WHERE NOT EXISTS (SELECT 1 FROM fact_manufacturing_batch f WHERE f.manufacturing_order_id = s.manufacturingorderid)
QUALIFY row_number() OVER (PARTITION BY s.manufacturingorderid ORDER BY s._loaded_at DESC) = 1;

INSERT INTO fact_manufacturing_batch
SELECT (SELECT COALESCE(max(batch_fact_key), 0) FROM fact_manufacturing_batch)
         + row_number() OVER (ORDER BY TRY_CAST(s.orderdate AS DATE), s.manufacturingorderid),
       s.manufacturingorderid, COALESCE(b.batch_key, -1), COALESCE(m.medicine_key, -1), COALESCE(p.plant_key, -1),
       COALESCE(CAST(strftime(TRY_CAST(s.orderdate AS DATE), '%Y%m%d') AS INTEGER), -1),
       COALESCE(CAST(strftime(TRY_CAST(s.actualstartdate AS DATE), '%Y%m%d') AS INTEGER), -1),
       COALESCE(CAST(strftime(TRY_CAST(s.actualcompletiondate AS DATE), '%Y%m%d') AS INTEGER), -1),
       COALESCE(CAST(strftime(TRY_CAST(s.batchreleasedate AS DATE), '%Y%m%d') AS INTEGER), -1),
       COALESCE(CAST(strftime(TRY_CAST(s.expirydate AS DATE), '%Y%m%d') AS INTEGER), -1),
       s.planningruntype,
       CAST(TRY_CAST(s.plannedquantitypacks AS DOUBLE) AS INTEGER), CAST(TRY_CAST(s.actualquantitypacks AS DOUBLE) AS INTEGER),
       CAST(TRY_CAST(s.rejectedquantitypacks AS DOUBLE) AS INTEGER), CAST(TRY_CAST(s.releasedquantitypacks AS DOUBLE) AS INTEGER),
       TRY_CAST(s.yieldpct AS DOUBLE),
       CAST(TRY_CAST(s.manufacturingleadtimedays AS DOUBLE) AS INTEGER),
       date_diff('day', TRY_CAST(s.actualstartdate AS DATE), TRY_CAST(s.actualcompletiondate AS DATE)),
       date_diff('day', TRY_CAST(s.orderdate AS DATE), TRY_CAST(s.batchreleasedate AS DATE)),
       CAST(TRY_CAST(s.delaydays AS DOUBLE) AS INTEGER),
       TRY_CAST(s.setuphours AS DOUBLE), TRY_CAST(s.runhours AS DOUBLE), TRY_CAST(s.downtimehours AS DOUBLE),
       TRY_CAST(s.laborcostusd AS DOUBLE), TRY_CAST(s.materialcostusd AS DOUBLE), TRY_CAST(s.overheadcostusd AS DOUBLE),
       TRY_CAST(s.totalmanufacturingcostusd AS DOUBLE), TRY_CAST(s.costperreleasedpackusd AS DOUBLE),
       s._load_id, current_timestamp
FROM stage_ier.new_batches s
LEFT JOIN dim_batch b ON b.production_batch_id = s.productionbatchid
LEFT JOIN dim_plant p ON p.plant_id = s.plantid
LEFT JOIN dim_medicine m ON m.medicine_id = s.medicineid
                        AND TRY_CAST(s.orderdate AS DATE) BETWEEN m.valid_from AND m.valid_to
QUALIFY row_number() OVER (PARTITION BY s.manufacturingorderid ORDER BY m.valid_from DESC NULLS LAST) = 1;

-- fact_inbound_delivery: transaction fact, grain = one shipment line (ShipmentID + ShipmentLineNumber).
CREATE OR REPLACE TABLE stage_ier.new_deliveries AS
SELECT s.* FROM stage_ier.delivery s
WHERE NOT EXISTS (SELECT 1 FROM fact_inbound_delivery f WHERE f.shipment_id = s.shipmentid
                  AND f.shipment_line = CAST(TRY_CAST(s.shipmentlinenumber AS DOUBLE) AS INTEGER))
QUALIFY row_number() OVER (PARTITION BY s.shipmentid, s.shipmentlinenumber ORDER BY s._loaded_at DESC) = 1;

INSERT INTO fact_inbound_delivery
SELECT (SELECT COALESCE(max(delivery_key), 0) FROM fact_inbound_delivery)
         + row_number() OVER (ORDER BY TRY_CAST(s.dispatchdate AS DATE), s.shipmentid, s.shipmentlinenumber),
       s.shipmentid, CAST(TRY_CAST(s.shipmentlinenumber AS DOUBLE) AS INTEGER), s.sscc18,
       COALESCE(CAST(strftime(TRY_CAST(s.dispatchdate AS DATE), '%Y%m%d') AS INTEGER), -1),
       COALESCE(CAST(strftime(TRY_CAST(s.promiseddeliverydate AS DATE), '%Y%m%d') AS INTEGER), -1),
       COALESCE(CAST(strftime(TRY_CAST(s.actualdeliverydate AS DATE), '%Y%m%d') AS INTEGER), -1),
       COALESCE(m.medicine_key, -1), COALESCE(b.batch_key, -1), COALESCE(p.plant_key, -1),
       COALESCE(w.warehouse_key, -1), COALESCE(c.carrier_key, -1),
       s.transportmode, s.coldchainrequiredflag, s.deliveryexceptionreason,
       CAST(TRY_CAST(s.shippedquantitypacks AS DOUBLE) AS INTEGER), CAST(TRY_CAST(s.receivedquantitypacks AS DOUBLE) AS INTEGER),
       CAST(TRY_CAST(s.damagedquantitypacks AS DOUBLE) AS INTEGER), CAST(TRY_CAST(s.shortquantitypacks AS DOUBLE) AS INTEGER),
       TRY_CAST(s.distancemiles AS DOUBLE), TRY_CAST(s.transithours AS DOUBLE), TRY_CAST(s.freightcostusd AS DOUBLE),
       CASE WHEN s.ontimedeliveryflag = 'Y' THEN 1 ELSE 0 END, CASE WHEN s.infulldeliveryflag = 'Y' THEN 1 ELSE 0 END,
       CASE WHEN s.otifflag = 'Y' THEN 1 ELSE 0 END, CASE WHEN s.temperatureexcursionflag = 'Y' THEN 1 ELSE 0 END,
       s._load_id, current_timestamp
FROM stage_ier.new_deliveries s
LEFT JOIN dim_batch b ON b.production_batch_id = s.productionbatchid
LEFT JOIN dim_plant p ON p.plant_id = s.originplantid
LEFT JOIN dim_warehouse w ON w.warehouse_id = s.destinationwarehouseid
LEFT JOIN dim_carrier c ON c.carrier_id = s.carrierid
LEFT JOIN dim_medicine m ON m.medicine_id = s.medicineid
                        AND TRY_CAST(s.dispatchdate AS DATE) BETWEEN m.valid_from AND m.valid_to
QUALIFY row_number() OVER (PARTITION BY s.shipmentid, s.shipmentlinenumber ORDER BY m.valid_from DESC NULLS LAST) = 1;
