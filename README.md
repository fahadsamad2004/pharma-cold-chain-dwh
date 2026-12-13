# Pharma Cold-Chain Data Warehouse & BI Pipeline

An automated data-engineering pipeline for a pharmaceutical cold supply chain, built for the course
*Intelligent Data Architectures* (Fall 2026). Apache Airflow orchestrates ingestion, staging,
dimensional modelling, an analytical query layer and BI dashboards; every layer is monitored on its
own dashboard.

| Layer | Technology |
|---|---|
| Orchestration | Apache Airflow 2.10 (LocalExecutor) |
| Ingestion | Python REST API (Flask/gunicorn) + file-watcher (watchdog), micro-batch stream simulator |
| Staging / ODS and metrics | PostgreSQL 16 (`stg`, `ops`, `mart` schemas) |
| Data mart (star schema) | DuckDB 1.1 |
| BI and observability | Grafana 11 |
| Packaging | Docker Compose |

## Project status

| Phase | Scope | Status |
|---|---|---|
| **Phase 1 - Sales & Demand Intelligence** | Milestone 1: generator, ingestion (batch + stream), staging, star schema, query layer, 4 observability dashboards, design workbook | **Complete** |
| | Milestone 2: 3 BI dashboards on the published marts, live refresh demo | **Complete** |
| **Phase 2 - Inventory, Expiry & Replenishment** | Milestone 3: IER generator (02/03/04), IER data mart (3 facts, partitioned snapshot fact), 3 IER BI dashboards, 2 refreshes | **Complete** |
| **Phase 3 - Traceability & Cold-Chain Performance** | Milestone 4: IoT generator + every-minute micro-batch stream, EET mart (reading fact partitioned by event date, hourly thermal exposure, lot trace), 3 EET BI dashboards, 2 refreshes | **Complete** |
| Bonus - Enterprise fact constellation | Unify the three marts | Planned |

## Architecture

```
 generator DAG --.xlsx--> data/landing/ --file-watcher--> ingestion API --> Postgres  stg.*   (staging / ODS)
                                                                 |  every load logged -> ops.batch_load_log
 stream DAG --micro-batches (1/s)-------------------------------> stg.iot, ops.stream_metrics
                                                                 v
   p1_ingest_monitor (every minute) -> new loads waiting? -> triggers
                                                                 v
   p1_transform:  extract -> dims (SCD2) -> facts -> aggregates -> data-quality checks -> publish -> mark loads done
                                   DuckDB star schema                      Postgres mart.* (BI)
                              \-> p1_query_layer (timed queries)   \-> p1_storage_metrics (rows, MB, coverage)
   Grafana: 4 observability dashboards read the ops.* tables
```

## Quick start

Requirements: Docker Desktop (4 GB+ RAM allotted), 10 GB free disk. Works on macOS, Linux and Windows.

```bash
# 1. place 01_master_data.csv, 05_pharmacy_sales_data.csv and 06_hospital_demand_data.csv in data/raw/
make up        # build and start all services (first run: several minutes)
make seed      # drop the historical files into data/landing/  (watch: make logs)
make verify    # reconcile staging vs warehouse
```

| Service | URL | Login |
|---|---|---|
| Airflow | http://localhost:8080 | admin / admin |
| Grafana | http://localhost:3000 | admin / admin |
| Ingestion API | http://localhost:8000/health | - |

- **Refresh the warehouse:** Airflow -> `p1_generate_data` -> *Trigger DAG w/ config* -> `{"refresh_no": 1}` (then `2`).
  New files land as `.xlsx`, are ingested automatically and flow through to the warehouse and dashboards.
- **Run the stream:** `make stream` (or trigger `p1_stream_ingest`; parameters `duration_sec`, `rate_eps`).
- **Reset everything:** `make reset`.

## Repository layout

```
dags/                  Airflow DAGs (thin; logic lives in include/)
  p1_generate_data       data oversampling
  p1_ingest_monitor      detects newly loaded files, triggers the transform
  p1_transform           staging -> star schema -> quality checks -> publish
  p1_query_layer         timed dashboard queries and optimisation benchmark
  p1_storage_metrics     row counts, storage footprint, date coverage
  p1_stream_ingest       streaming-ingestion simulation
  p2_generate_ier        IER oversampling (files 02, 03, 04; refresh 1 = Jan 2026, 2 = Feb 2026)
  p2_ier_monitor         detects new IER loads, triggers the IER transform
  p2_ier_transform       IER mart: dims -> 3 facts -> aggregates -> checks -> partitioned publish
  p3_generate_eet        IoT oversampling (file 07) into the stream queue data/stream/
  p3_iot_microbatch      every minute: next <= 4,000 readings -> validation -> stg.iot -> triggers the EET transform
  p3_eet_transform       EET mart: devices, vehicles -> reading fact (dynamic range validation) -> hourly exposure, lot trace -> checks -> partitioned publish
include/
  common/                configuration, DB helpers, step logging
  generator/             oversampling script
  ingestion/             schemas, validation, loader, REST API, file-watcher
  streaming/             stream simulator
  dwh/                   DuckDB star schema: DDL, dimension and fact loads, quality checks, publish
  queries/               analytical queries (raw / optimised / partitioned variants) and runner
  metrics/               storage metrics
  sql/init/              Postgres schemas and ops tables
grafana/                 datasource, provisioning and dashboard JSON (generated by build_dashboards.py)
scripts/                 verification and helper scripts
excel/                   DWH design workbook (Phase 1)
docs/                    reports and documentation
```

## Group members

| Name | Student ID | GitHub |
|---|---|---|
| Fahad Samad | 28522 | [fahadsamad2004](https://github.com/fahadsamad2004) |
| Rafay Zafar | 29014 | _<GitHub profile link>_ |

## Milestone 1 submission contents (SDI DWH)

| # | Required item | Where |
|---|---|---|
| 1 | Project report (PDF, max 5 pages) | [Milestone.1.SDI.DWH.Report.pdf](Milestone.1.SDI.DWH.Report.pdf) |
| 2 | Excel files | [Milestone.1.SDI.DWH.Excel.xlsx](Milestone.1.SDI.DWH.Excel.xlsx) |
| 3 | Demo video (max 5 min) | [Milestone.1.SDI.DWH.Video.md](Milestone.1.SDI.DWH.Video.md) |
| 4 | All code (Airflow DAGs, ingestion, transform, queries, Grafana) | `dags/`, `include/`, `grafana/`, `scripts/`, `docker-compose.yml` |
| 5 | Oversampled data + data dictionary | [oversampled_data/](oversampled_data/) ([dictionary](oversampled_data/data_dictionary.xlsx)) |

## Milestone 2 submission contents (BI layer and refresh)

| # | Required item | Where |
|---|---|---|
| 1 | Project report with assumptions and dashboard stories (PDF) | [Milestone.2.SDI.BI.Report.pdf](Milestone.2.SDI.BI.Report.pdf) |
| 2 | Excel file (DWH sheets + one BI.Dynamics sheet per dashboard) | [Milestone.2.SDI.BI.Excel.xlsx](Milestone.2.SDI.BI.Excel.xlsx) |
| 3 | Demo video | [Milestone.2.SDI.BI.Video.md](Milestone.2.SDI.BI.Video.md) |
| 4 | BI dashboards (Grafana JSON) and their generator | `grafana/dashboards/5_*, 6_*, 7_*`, [`grafana/build_bi_dashboards.py`](grafana/build_bi_dashboards.py) |
| 5 | Dashboard sketches and design notes | [docs/milestone2/](docs/milestone2/) |

The three BI dashboards (tag `pharma-bi`): BI 1 Hospital Forecast vs Actual and Unfulfilled Demand, BI 2 Channel Revenue Split and Gross Margin, BI 3 Fast vs Slow Moving Medicines. They read `mart.*` and refresh every minute; regenerate the JSON with `python grafana/build_bi_dashboards.py`.

## Milestone 3 submission contents (Phase 2: IER DWH + BI)

| # | Required item | Where |
|---|---|---|
| 1 | Project report (PDF, max 5 pages): DE dashboards, problems and solutions, approach | [Milestone.3.Report.pdf](Milestone.3.Report.pdf) |
| 2 | Excel files | [Milestone.3.IER.DWH.Excel.xlsx](Milestone.3.IER.DWH.Excel.xlsx), [Milestone.3.IER.BI.Excel.xlsx](Milestone.3.IER.BI.Excel.xlsx) |
| 3 | Demo video (DWH + BI, refreshed twice, max 5 min) | [Milestone.3.IER.DWH.BI.Video.md](Milestone.3.IER.DWH.BI.Video.md) |
| 4 | All code | `dags/p2_*.py`, `include/generator/generate_ier.py`, `include/dwh/ier.py`, `include/dwh/sql/ier/`, `include/queries/sql/q8-q10*`, `grafana/build_ier_dashboards.py`, `grafana/dashboards/8_*, 9_*, 10_*` |
| 5 | Diagrams and wireframes | [docs/milestone3/](docs/milestone3/) |

**Run Phase 2:** `make seed-ier` (loads the 2023-2025 IER history; `p2_ier_monitor` starts `p2_ier_transform` automatically), then `make ier-refresh1` and `make ier-refresh2` (or trigger `p2_generate_ier` in the Airflow UI with `{"refresh_no": 1}` and `{"refresh_no": 2}`). Dashboards (tag `pharma-ier`): IER 1 Stockout vs Overstock, IER 2 Near-Expiry Risk Matrix, IER 3 FEFO Compliance; regenerate with `python grafana/build_ier_dashboards.py`.

## Milestone 4 submission contents (Phase 3: EET DWH + BI)

| # | Required item | Where |
|---|---|---|
| 1 | Project report (PDF, max 5 pages): DE dashboards, problems and solutions, approach | [Milestone.4.Report.pdf](Milestone.4.Report.pdf) |
| 2 | Excel files | [Milestone.4.EET.DWH.Excel.xlsx](Milestone.4.EET.DWH.Excel.xlsx), [Milestone.4.EET.BI.Excel.xlsx](Milestone.4.EET.BI.Excel.xlsx) |
| 3 | Demo video (DWH + BI, refreshed twice, max 5 min) | [Milestone.4.EET.DWH.BI.Video.md](Milestone.4.EET.DWH.BI.Video.md) |
| 4 | All code | `dags/p3_*.py`, `include/generator/generate_eet.py`, `include/streaming/microbatch.py`, `include/dwh/eet.py`, `include/dwh/sql/eet/`, `include/queries/sql/q11-q12*`, `grafana/build_eet_dashboards.py`, `grafana/dashboards/11_*, 12_*, 13_*` |

**Run Phase 3:** `make seed-eet` (batch-loads the 2023-2025 IoT history; `p3_iot_microbatch` starts `p3_eet_transform` within a minute), then `make eet-refresh1` and `make eet-refresh2` (or trigger `p3_generate_eet` with `{"refresh_no": 1}` / `{"refresh_no": 2}`); each month streams in 3 micro-batches. Dashboards (tag `pharma-eet`): EET 1 Excursion Heatmap, EET 2 Carrier OTIF & Freight, EET 3 Traceability & Recall.

## Documentation

- [Milestone 1 report](docs/milestone1_report.md) - what each layer does, how it was built, dashboard explanations
- [Project assumptions](docs/assumptions.md)
- [Data generation methodology (PDF)](docs/reports/data_generation_report.pdf)
- [DWH design workbook (Excel)](Milestone.1.SDI.DWH.Excel.xlsx)

## Data

The seven source CSV files are provided by the course and are **not** stored in this repository
(the sales file is 208 MB). Place them in `data/raw/` as described above.

## Demo

Milestone 1 demo video: see [Milestone.1.SDI.DWH.Video.md](Milestone.1.SDI.DWH.Video.md)  
Milestone 2 demo video: see [Milestone.2.SDI.BI.Video.md](Milestone.2.SDI.BI.Video.md)  
Milestone 3 demo video: see [Milestone.3.IER.DWH.BI.Video.md](Milestone.3.IER.DWH.BI.Video.md)
