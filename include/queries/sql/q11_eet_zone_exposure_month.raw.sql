-- requires: fact_iot_reading
-- Product exposure minutes per warehouse zone in the latest month, straight from the reading-level fact.
SELECT z.storage_zone_id, count(*) AS readings, sum(r.product_breach) AS product_breaches, sum(r.exposure_min) AS exposure_min
FROM fact_iot_reading r JOIN dim_storage_zone z ON z.zone_key = r.zone_key
WHERE r.zone_key <> -1 AND r.event_date >= (SELECT date_trunc('month', max(event_date)) FROM fact_iot_reading WHERE zone_key <> -1)
GROUP BY 1 ORDER BY 4 DESC, 1;
