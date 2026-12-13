# Project assumptions

**Data and files**
1. The 7 historical files are loaded as CSV (a 208 MB sales file is impractical as .xlsx). Every *generated* refresh file is written as `.xlsx`, so the "Excel file" requirement is met and the loader proves it reads both formats.
2. Staging is a raw copy: all columns TEXT + audit columns (`_load_id`, `_loaded_at`, `_source_file`). Typing/casting happens in the transform so a bad value can never block a load.
3. Empty cells are NULL. Columns that are legitimately empty (e.g. `HospitalID` on 78% of sales, `PromotionCode` on 84%, `PrescriptionID` on 7%) are **not** validation failures.
4. Validation rules (reject the row, log the reason): non-null keys (sale id, medicine, pharmacy; demand id, hospital, medicine), price > 0, quantity > 0, parseable date within 2020-2030, non-negative demand quantities, no duplicate key inside a file. A schema mismatch (missing/extra column) or unknown file name fails the whole batch.
5. A load is "successful" if it finishes without an unhandled exception (spec definition). Rows rejected by validation are counted separately.
6. Re-delivering a file with a name that already loaded successfully is skipped (idempotent). Even if the same record arrives in another file, the fact load uses an anti-join on the natural key, so the warehouse never gets duplicates.

**Dimensional model**
7. `SalesChannel` in the source has only two values (Physical Pharmacy, Ecommerce). The spec's three-way split is derived: E-commerce if `SalesChannel = Ecommerce`; else Hospital if `PharmacyType = Hospital Pharmacy`; else Retail.
8. Non-hospital sales have no `HospitalID`; they point to the reserved member `hospital_key = -1` ("Not a hospital sale"). Every dimension has a -1 Unknown member.
9. `dim_medicine` is SCD Type 2. Tracked attributes: wholesale price, retail price, unit manufacturing cost, product status, primary supplier, primary plant. A medicine's first version is valid from 1900-01-01 so every historical sale finds a row. Facts are linked to the version valid **on the sale date** (point-in-time).
10. `dim_pharmacy` and `dim_hospital` are SCD Type 1 (overwrite). `dim_channel`, `dim_customer_segment`, `dim_promotion` are small static-ish dimensions. `dim_sales_junk` (payment method, payer type, prescription flag, return flag, sale status, e-commerce delivery status) and `dim_demand_status` are junk dimensions.
11. `dim_date` is one physical table used in three roles on `fact_sales` (sale / delivery / expiry date) via role-playing views.
12. `fact_sales` is a transaction fact (grain: one sales transaction). `fact_hospital_demand` is a periodic snapshot fact (grain: hospital x medicine x month). Hospital-level measures (disease cases, admissions, outpatient encounters) repeat on each medicine row, so they are not additive across medicines.
13. Aggregate tables are rebuilt in full from the facts after every load (they are derived, the facts hold the history).
14. "Top 10 per therapeutic class" is not meaningful (49 classes for 63 medicines, ~1-2 medicines each). We show top-10 overall plus fast/slow ranking inside each of the 7 disease categories. Only 3 of the 63 medicines are cold-chain; `cold_chain_flag` is carried in the results so BI can filter them.

**Generator (oversampling)**
15. Refresh 1 = January 2026, Refresh 2 = February 2026 (history ends Dec 2025, so the DWH keeps growing).
16. Sales volume: 2025 total (180,000) x last year's growth (+9.09%) = 196,364 projected for 2026, spread by number of days: 16,677 rows (Jan), 15,064 rows (Feb). The real history is very spiky around Dec/Jan; we deliberately smooth it so refresh files stay demo-sized.
17. Each new sale re-uses a real pharmacy / warehouse lot / batch / medicine combination from the previous 180 days whose batch still has >= 30 days of shelf life; date is uniform within the month; prices use the current master data; discount % by promotion code, 6% tax, COGS = wholesale price are formulas observed in the history; return and promotion rates are inherited from the sampled rows.
18. Hospital demand: exactly 756 rows per month (12 hospitals x 63 medicines). Values scale from the same month last year with the observed growth and ratios; opening stock = previous month's closing stock; closing = opening + received - dispensed - wastage (identity in the history).
19. Master data: 4 medicines per refresh get a 4-10% price rise and 2-5% cost rise, effective on the 1st of the month - this creates real SCD2 history.
20. Fixed random seed per refresh -> reproducible runs. Oversampling covers the Phase 1 sources (01, 05, 06); generators for 02, 03, 04 and 07 are added in the phases that use them.

**Storage / query layer**
21. Storage footprint: Postgres via `pg_total_relation_size` / `pg_database_size`, DuckDB via `os.path.getsize` of the database file. Date coverage = distinct year-months present vs months expected from 2023-01 (Jan 2023 holds only 3 sales rows - the history is partial for that month).
22. Query time is measured with `time.perf_counter()` around each execution. Daily query count and error rate come from the automated dashboard-refresh and benchmark runs (queries a BI tool sends directly are not counted unless it is pointed at the wrapper).
23. DuckDB is already fast on 500k rows: raw-vs-summary-table gains are large for the big scans (3-7x) but negligible for the tiny hospital queries; Parquet partitioning shows no gain at this size. We report the measured numbers as they are. DuckDB is columnar, so we rely on summary tables, insert ordering (zone maps) and partitioning rather than B-tree indexes.
24. DuckDB allows one writer, so transform tasks run sequentially and marts are published to Postgres schema `mart` for BI tools.
25. **Streaming ingestion** is simulated with one micro-batch per second (default 40 events/s, 60 s window). Events follow the schema of source file 07 (IoT) and are written to `stg.iot`. Each event carries a creation timestamp 0.05-2.5 s in the past (simulated gateway delay); latency = DB-insert time - event time. About 1.5% of events are deliberately malformed (null key, null device, unparseable timestamp) to exercise the malformed-record counter. Throughput = events ingested / length of the tick window. In Phase 3 the same mechanism will replay the real IoT file.

## Phase 2 - Inventory, Expiry & Replenishment (IER) mart (Milestone 3)

**Data and generator**
26. IER sources are files 02 (manufacturing), 03 (plant -> warehouse deliveries) and 04 (daily warehouse lot snapshots). Their history ends 2025-12-31, so IER refresh 1 = January 2026 and refresh 2 = February 2026 (DAG `p2_generate_ier`, independent of the Phase 1 refresh numbers).
27. Batches per month = average releases of the last 12 months (about 16); each new batch copies a recent real batch (dates shifted, quantities +-5%, costs scaled). Every batch is shipped in full (true for 100% of the history), split over warehouses like its template; one shipment per destination; damage/short ratios and on-time flags come from the template (history OTIF 89%).
28. Warehouse snapshots are simulated day by day: demand per warehouse x medicine = mean daily packs shipped in the last 120 days x lognormal noise; picking follows FEFO; FEFO is broken at each warehouse's historical rate (about 3.6% of pick days); 2 days quarantine on arrival; status Near expiry at <= 180 days (the rule found in the data); a lot is written off as Expired on its expiry date and leaves the snapshot when Depleted. The 35 history deliveries of Jan 2026 that had no lot yet become lots in refresh 1.
29. Fixed seed per refresh: the same refresh always produces the same rows, so the numbers in the report can be reproduced.

**Dimensional model**
30. Conformed dimensions: `dim_date` and `dim_medicine` (SCD2) are shared with Phase 1 -> together the facts form a fact constellation. Inventory rows link to the medicine version valid on the snapshot date; on an SCD2 boundary day the newer version wins.
31. `fact_inventory_snapshot` is a periodic snapshot (grain: warehouse lot x day). Stock quantities are semi-additive: they add across lots/warehouses/medicines but never across days (we use the latest day or month-end). Flows (received, shipped, expired, damaged) are fully additive.
32. `fact_manufacturing_batch` is an accumulating snapshot (one row per batch with its milestone dates); `fact_inbound_delivery` is a transaction fact (one row per shipment line).
33. Stock value = closing packs x the batch's own cost per released pack (`dim_batch`); fallback = medicine standard unit cost. "Financial value at risk" is valued at cost, not at selling price.
34. `dim_warehouse`, `dim_batch`, `dim_plant`, `dim_carrier`, `dim_storage_zone` are SCD Type 1; `dim_inventory_status` is a junk dimension of the six status/flag columns. City/state of a warehouse comes from the delivery file (file 04 has none).
35. Partitioning: the snapshot fact is partitioned by SnapshotDate - monthly RANGE partitions in Postgres (`mart.fact_inventory_snapshot_YYYY_MM`) and year=/month= Parquet folders in DuckDB's export.

**Business rules / targets (proposed; the brief gives none)**
36. Average daily demand (ADU) = mean packs shipped per day over the trailing 28 days (days without stock count as 0). Days of cover = packs on hand / ADU.
37. Stocked out = 0 packs on hand while ADU > 0. At risk = days of cover < the medicine's safety-stock days. Overstock = days of cover > 2 x (safety stock + review cycle + manufacturing lead time), i.e. more than two replenishment cycles. Suggested reorder = ADU x (safety stock + review cycle + lead time) - on hand. Transfer is suggested when another warehouse's overstock of the same medicine is larger than the need.
38. Expiry buckets 0-30 / 31-60 / 61-90 / 91-180 / >180 days; "below minimum remaining shelf life" uses `MinimumRemainingShelfLifeDays` of file 01.
39. FEFO compliance % = pick days (lot-days with packs shipped) flagged FEFOComplianceFlag = Y / all pick days. Targets: FEFO >= 98%, picking accuracy >= 99%, stocked-out lines 0, lines below safety stock <= 10, overstock <= 25% of stock value, value at risk 0-90 days < $5,000, inbound OTIF >= 95%.

## Phase 3 - End-to-End Traceability & Cold-Chain (EET) mart (Milestone 4)

**Data, generator and streaming**
40. EET sources: file 07 (IoT readings) plus the conformed Phase 2 delivery and inventory facts (files 03, 04) and the Phase 1 sales fact (lot -> pharmacy). The IoT history ends 2025-12-31, so EET refresh 1 = January 2026 and refresh 2 = February 2026 (same months as the IER refreshes, which must run first because new shipments get their loggers from them).
41. Zone loggers (24, one per monitored zone, reading every 3 h) replay their own readings of the same month one year earlier with +-0.15 C / +-0.5 %RH noise, so seasonality, excursion frequency, door openings, shocks and late arrivals stay realistic. Shipment loggers (one per shipment, every 30 min from dispatch for the transit hours) replay a history trip with the same temperature class, transport mode and transit hours, on the same lane when possible. IDs and sequence numbers continue the history; fixed seed per refresh.
42. Breach and alert rules recomputed by the generator are the ones found in the history (100% match on 293,425 readings): temperature breach = outside [StorageMinTempC, StorageMaxTempC]; humidity breach = above MaxHumidityPct; Critical = 3.0 C or more ABOVE the maximum, or shock >= 3.5 g; Warning = any other breach or shock >= 2.5 g; late arrival = latency > 300 s.
43. Streaming: a generated month goes to the stream queue `data/stream/`, not to landing. `p3_iot_microbatch` runs every minute (the brief asks for 1-5 minutes) and loads at most 4,000 readings per run, so a month (about 8,500-12,000 readings) streams in 3 micro-batches. The 2023-2025 history file is batch-loaded once through landing like the other files.
44. The streaming simulator of Milestone 1 (`p1_stream_ingest`) writes synthetic test events (`SourceStream = simulated_stream`) into the same staging table; the EET mart excludes them.

**Model**
45. Dynamic range validation: each reading is checked against the strictest limits of the medicines actually present - lots with stock in that zone on that day (inventory snapshot) or the medicines on the shipment's lines. A breach in a zone without stock is a device/facility alert, not product exposure. Exposure minutes: a zone reading stands for 180 min, a transit reading for 30 min.
46. The source has no vehicle identifier: `dim_vehicle` is the shipment's conveyance (one GPS logger per shipment) with carrier, transport mode, lane and cold-chain requirement. `dim_device` holds the 24 zone loggers and the shipment loggers. The conformed `dim_storage_zone` is extended with the cold rooms of WH001-WH005, which have loggers but never hold stock in file 04.
47. `fact_iot_reading` (transaction, grain = reading) is partitioned by event date (monthly RANGE partitions in Postgres, year/month Parquet). `fact_thermal_exposure_hourly` aggregates it to device x hour. `fact_lot_trace` is an accumulating snapshot per warehouse lot linking batch, shipment, transit and storage telemetry and pharmacy sales.
48. A lot is "traceable end to end" when it has a released batch, a shipment line, transit logger readings and zone logger readings during its storage. "Exposed - QA review" = any exposure minute in transit or storage; "Shock in transit - inspect" = a shock >= 2.5 g without exposure.
49. Targets (proposed): product exposure 0 h (act at 24 h per period), stock in monitored zones 100%, late readings <= 2%, OTIF >= 95%, on time and in full >= 97%, traceable lots 100%. Lane action: shift volume below 85% OTIF, renegotiate at 85-95%, judged only with at least 3 lines.
