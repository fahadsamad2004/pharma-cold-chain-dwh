# Shortcuts (if `make` is not installed, run the docker compose commands directly).
up:        ## build + start everything (first run takes a few minutes)
	docker compose up airflow-init
	docker compose up -d --build
down:      ## stop (keeps your data)
	docker compose down
reset:     ## stop and DELETE all database data (fresh start)
	docker compose down -v
	rm -f warehouse/*.duckdb warehouse/*.wal
	rm -rf warehouse/parquet data/generated/*.csv data/generated/*.json
seed:      ## drop the 3 Phase-1 historical files into the landing folder
	cp data/raw/01_master_data.csv data/raw/05_pharmacy_sales_data.csv data/raw/06_hospital_demand_data.csv data/landing/
seed-ier:  ## drop the 3 Phase-2 (IER) historical files into the landing folder
	cp data/raw/02_manufacturing_data.csv data/raw/03_manufacturer_delivery_data.csv data/raw/04_warehouse_data.csv data/landing/
ier-refresh1: ## IER refresh 1 (January 2026)
	docker compose exec airflow-scheduler airflow dags trigger p2_generate_ier -c '{"refresh_no": 1}'
ier-refresh2: ## IER refresh 2 (February 2026)
	docker compose exec airflow-scheduler airflow dags trigger p2_generate_ier -c '{"refresh_no": 2}'
seed-eet:  ## drop the Phase-3 IoT history file into the landing folder (needs the IER mart first)
	cp data/raw/07_iot_streaming_data.csv data/landing/
eet-refresh1: ## EET refresh 1 (January 2026) - streamed by p3_iot_microbatch every minute
	docker compose exec airflow-scheduler airflow dags trigger p3_generate_eet -c '{"refresh_no": 1}'
eet-refresh2: ## EET refresh 2 (February 2026)
	docker compose exec airflow-scheduler airflow dags trigger p3_generate_eet -c '{"refresh_no": 2}'
logs:      ## follow watcher + API logs
	docker compose logs -f watcher ingest-api
verify:    ## print reconciliation numbers (staging vs warehouse)
	docker compose exec airflow-scheduler python /opt/airflow/scripts/verify_phase1.py
stream:    ## run a 60-second streaming-ingestion simulation (40 events/s)
	docker compose exec airflow-scheduler airflow dags trigger p1_stream_ingest
