-- requires: fact_iot_reading
SELECT z.storage_zone_id, sum(h.readings) AS readings, sum(h.product_breach_readings) AS product_breaches, sum(h.exposure_min) AS exposure_min
FROM fact_thermal_exposure_hourly h JOIN dim_storage_zone z ON z.zone_key = h.zone_key
WHERE h.zone_key <> -1 AND h.event_date >= (SELECT date_trunc('month', max(event_date)) FROM fact_thermal_exposure_hourly WHERE zone_key <> -1)
GROUP BY 1 ORDER BY 4 DESC, 1;
