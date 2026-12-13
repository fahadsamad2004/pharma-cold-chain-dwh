-- requires: fact_iot_reading
SELECT production_batch_id, count(*) AS lots, count(DISTINCT warehouse_key) AS warehouses, sum(pharmacies_reached) AS pharmacies,
       max(storage_exposure_min) AS exposure_min
FROM fact_lot_trace WHERE storage_exposure_min > 0 GROUP BY 1 ORDER BY 5 DESC LIMIT 20;
