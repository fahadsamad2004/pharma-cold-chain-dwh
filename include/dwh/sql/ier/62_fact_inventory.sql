-- fact_inventory_snapshot: periodic snapshot, grain = one warehouse lot on one day.
-- Append-only + idempotent (anti-join on InventorySnapshotID); duplicates in staging -> latest load wins.
CREATE OR REPLACE TABLE stage_ier.new_inventory AS
SELECT s.* FROM stage_ier.warehouse s
WHERE NOT EXISTS (SELECT 1 FROM fact_inventory_snapshot f WHERE f.inventory_snapshot_id = s.inventorysnapshotid)
QUALIFY row_number() OVER (PARTITION BY s.inventorysnapshotid ORDER BY s._loaded_at DESC) = 1;

INSERT INTO fact_inventory_snapshot
SELECT (SELECT COALESCE(max(inventory_snapshot_key), 0) FROM fact_inventory_snapshot)
         + row_number() OVER (ORDER BY TRY_CAST(s.snapshotdate AS DATE), s.inventorysnapshotid),
       s.inventorysnapshotid,
       TRY_CAST(s.snapshotdate AS DATE),
       CAST(strftime(TRY_CAST(s.snapshotdate AS DATE), '%Y%m%d') AS INTEGER),
       COALESCE(CAST(strftime(TRY_CAST(s.batchexpirydate AS DATE), '%Y%m%d') AS INTEGER), -1),
       COALESCE(w.warehouse_key, -1), COALESCE(m.medicine_key, -1), COALESCE(b.batch_key, -1),
       COALESCE(z.zone_key, -1), COALESCE(st.inv_status_key, -1),
       s.warehouselotid, s.inboundshipmentid, CAST(TRY_CAST(s.inboundshipmentlinenumber AS DOUBLE) AS INTEGER),
       CAST(TRY_CAST(s.daystoexpiry AS DOUBLE) AS INTEGER),
       CAST(TRY_CAST(s.openingquantitypacks AS DOUBLE) AS INTEGER), CAST(TRY_CAST(s.receivedquantitypacks AS DOUBLE) AS INTEGER),
       CAST(TRY_CAST(s.putawayquantitypacks AS DOUBLE) AS INTEGER), CAST(TRY_CAST(s.quarantinequantitypacks AS DOUBLE) AS INTEGER),
       CAST(TRY_CAST(s.availablequantitypacks AS DOUBLE) AS INTEGER), CAST(TRY_CAST(s.reservedquantitypacks AS DOUBLE) AS INTEGER),
       CAST(TRY_CAST(s.pickedquantitypacks AS DOUBLE) AS INTEGER), CAST(TRY_CAST(s.shippedquantitypacks AS DOUBLE) AS INTEGER),
       CAST(TRY_CAST(s.transferinquantitypacks AS DOUBLE) AS INTEGER), CAST(TRY_CAST(s.transferoutquantitypacks AS DOUBLE) AS INTEGER),
       CAST(TRY_CAST(s.damagedquantitypacks AS DOUBLE) AS INTEGER), CAST(TRY_CAST(s.expiredquantitypacks AS DOUBLE) AS INTEGER),
       CAST(TRY_CAST(s.adjustmentquantitypacks AS DOUBLE) AS INTEGER), CAST(TRY_CAST(s.closingquantitypacks AS DOUBLE) AS INTEGER),
       CAST(TRY_CAST(s.cyclecountvariancepacks AS DOUBLE) AS INTEGER),
       TRY_CAST(s.docktostockhours AS DOUBLE), TRY_CAST(s.orderpickingaccuracypct AS DOUBLE),
       CAST(TRY_CAST(s.allocatedbincapacitypacks AS DOUBLE) AS INTEGER),
       -- unit cost = the batch's own cost per released pack; fallback = medicine standard cost
       COALESCE(b.cost_per_released_pack_usd, m.unit_mfg_cost_usd),
       round(TRY_CAST(s.closingquantitypacks AS DOUBLE) * COALESCE(b.cost_per_released_pack_usd, m.unit_mfg_cost_usd), 2),
       s._load_id, current_timestamp
FROM stage_ier.new_inventory s
LEFT JOIN dim_warehouse w ON w.warehouse_id = s.warehouseid
LEFT JOIN dim_medicine m ON m.medicine_id = s.medicineid
                        AND TRY_CAST(s.snapshotdate AS DATE) BETWEEN m.valid_from AND m.valid_to
LEFT JOIN dim_batch b ON b.production_batch_id = s.productionbatchid
LEFT JOIN dim_storage_zone z ON z.storage_zone_id = s.storagezoneid
LEFT JOIN dim_inventory_status st
       ON st.inventory_status IS NOT DISTINCT FROM s.inventorystatus
      AND st.activity_status IS NOT DISTINCT FROM s.warehouseactivitystatus
      AND st.stockout_flag IS NOT DISTINCT FROM s.stockoutflag
      AND st.near_expiry_flag IS NOT DISTINCT FROM s.nearexpiryflag
      AND st.fefo_compliance_flag IS NOT DISTINCT FROM s.fefocomplianceflag
      AND st.cycle_count_flag IS NOT DISTINCT FROM s.cyclecountperformedflag
-- an SCD2 boundary day matches two medicine versions: keep the newer one
QUALIFY row_number() OVER (PARTITION BY s.inventorysnapshotid ORDER BY m.valid_from DESC NULLS LAST) = 1
ORDER BY 3, 2;
