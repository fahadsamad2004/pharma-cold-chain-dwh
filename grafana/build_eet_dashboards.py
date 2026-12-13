"""Generates the three Phase 3 (End-to-End Traceability & Cold-Chain) BI dashboards as Grafana JSON.

    python grafana/build_eet_dashboards.py

    eet-excursions  EET 1 - Live Temperature & Humidity Excursion Heatmap   (operational: monitor / act)
    eet-carrier     EET 2 - Carrier OTIF & Freight Cost Efficiency          (strategic: compare / decide)
    eet-trace       EET 3 - Batch Traceability & Recall Readiness           (analytical: trace / explain)

Same design rules as Phases 1-2 (Lecture 11): one audience and one decision per dashboard, header with purpose /
decision / audience, trust tiles, 4 KPI tiles with the target in the title and the KPI contract in the (i)
tooltip, 2 charts for 2 questions, an action table that says WHAT to do, a scorecard with the status in words,
detail one click away, max 3 filters applied to every panel, colour never the only carrier of meaning.
Targets are proposed assumptions (the brief gives none)."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import build_bi_dashboards as BI                               # noqa: E402
import build_dashboards as B                                   # noqa: E402
from build_dashboards import BLUE, GREEN, ORANGE, RED, PURPLE, OUT, _panel, _steps, kpi, bars, timeseries, table  # noqa: E402
from build_bi_dashboards import (OK, WATCH, ACT, NEUTRAL_BAR, qvar, cvar, info_stat, status_table,  # noqa: E402
                                 row_open, row_detail, header, set_axis)

TAG = "pharma-eet"
H = "mart.fact_thermal_exposure_hourly"
R = "mart.fact_iot_reading"
T = "mart.fact_lot_trace"
CM = "mart.agg_carrier_month"
GREY = "#9fa7b3"
BI.STATUS_COLORS.update({"✖ Product exposed": RED, "▲ Breach, no product": ORANGE, "✔ In range": GREEN,
                         "✖ Quarantine & QA review": RED, "▲ Recall check (sold)": ORANGE, "▲ Inspect (shock)": ORANGE,
                         "✔ No action": GREEN, "✖ Shift volume": RED, "▲ Renegotiate": ORANGE})


def freshness():
    return [
        info_stat("Data through", f"SELECT to_char(MAX(event_ts), 'DD Mon YYYY HH24:MI') AS \"data through\" FROM {R} "
                  "WHERE zone_key <> -1", (16, 0, 4, 4),
                  desc="Event time of the latest warehouse-zone reading in the published EET mart (UTC)."),
        info_stat("Pipeline last run", "SELECT to_char(MAX(started_at), 'DD Mon HH24:MI') AS \"last run\" FROM ops.etl_step_log "
                  "WHERE dag_id = 'p3_eet_transform'", (20, 0, 4, 4),
                  desc="Start of the latest p3_eet_transform run (server time). It runs after every IoT micro-batch."),
    ]


def total_kpi(title, sql, g, **kw):
    """KPI tile that shows the SUM over the selected time range (sparkline = the daily values)."""
    p = kpi(title, sql, g, **kw)
    p["options"]["reduceOptions"]["calcs"] = ["sum"]
    return p


def heatmap(title, sql, g, desc="", labels=("In range", "Breach, no product", "Product exposed")):
    """Status-history panel = heatmap of rows (zones / carriers) x time buckets; value 0/1/2 mapped to words."""
    colors = [GREEN, ORANGE, RED]
    mappings = [{"type": "value", "options": {str(i): {"text": labels[i], "color": colors[i], "index": i}
                                              for i in range(3)}}]
    return _panel("status-history", title, sql, g, desc=desc, fmt="time_series",
                  defaults={"color": {"mode": "fixed", "fixedColor": GREEN}, "mappings": mappings,
                            "thresholds": _steps((GREEN, None), (ORANGE, 1), (RED, 2)),
                            "custom": {"lineWidth": 0, "fillOpacity": 85}},
                  options={"showValue": "never", "rowHeight": 0.85, "colWidth": 0.95, "legend": {"showLegend": True,
                           "displayMode": "list", "placement": "bottom"}, "tooltip": {"mode": "single"}})


def eet_dashboard(uid, title, panels, desc, variables, t_from, t_to):
    d = BI.bi_dashboard(uid, title, panels, desc, variables)
    d["tags"] = [TAG]
    d["time"] = {"from": t_from, "to": t_to}
    return d


# ============================================================ EET 1  EXCURSION HEATMAP
B._id[0] = 0
F1 = "w.warehouse_name IN ($wh) AND z.zone_type IN ($ztype)"
JZ = (f"FROM {H} h JOIN mart.dim_storage_zone z ON z.zone_key = h.zone_key "
      "JOIN mart.dim_warehouse w ON w.warehouse_key = h.warehouse_key")
T1 = f"$__timeFilter(h.hour_ts) AND h.zone_key <> -1 AND {F1}"
vars_1 = [qvar("wh", "Warehouse", "SELECT DISTINCT warehouse_name FROM mart.dim_warehouse WHERE warehouse_key <> -1 ORDER BY 1"),
          cvar("ztype", "Zone type", "Ambient (15-25 C),Cold room (2-8 C)", "All")]
LATEST_Z = (f"SELECT DISTINCT ON (r.zone_key) r.zone_key, r.event_ts, r.temperature_c, r.humidity_pct, r.temp_breach, r.humidity_breach, "
            f"r.product_breach, r.product_present FROM {R} r WHERE r.zone_key <> -1 AND $__timeFilter(r.event_ts) "
            f"ORDER BY r.zone_key, r.event_ts DESC")
excursions = eet_dashboard("eet-excursions", "EET 1 - Live Temperature & Humidity Excursion Heatmap", [
    header("Which warehouse zones and in-transit loads are outside the allowed temperature / humidity range - and was product there?",
           "which zone or shipment to fix now and which lots to quarantine for QA review.",
           "cold-chain / QA manager and warehouse supervisors (operational dashboard: monitor, act). "
           "Every reading is checked against the limits of the medicines that were really in the zone or on the truck."),
    *freshness(),
    total_kpi("Product exposure hours (goal 0)",
              f"SELECT date_trunc('day', h.hour_ts) AS time, ROUND(SUM(h.exposure_min) / 60.0, 1) AS hours {JZ} WHERE {T1} GROUP BY 1 ORDER BY 1",
              (0, 4, 6, 6), unit="h", decimals=0, steps=_steps((GREEN, None), (ORANGE, 0.1), (RED, 24)),
              desc="Definition: minutes during which a reading was outside the strictest limits of the medicines present (a zone reading "
                   "covers 180 min, a transit reading 30 min) / 60. Unit: hours; grain: device x hour; tile = SUM over the selected "
                   "period. Target 0 (watch > 0, act >= 24 h). Exclusions: breaches in empty zones. Owner: QA; every micro-batch."),
    total_kpi("Device breaches with no product present",
              f"SELECT date_trunc('day', h.hour_ts) AS time, SUM(h.temp_breach_readings + h.humidity_breach_readings - h.product_breach_readings) "
              f"AS readings {JZ} WHERE {T1} GROUP BY 1 ORDER BY 1",
              (6, 4, 6, 6), unit="short", steps=_steps((BLUE, None)),
              desc="Definition: readings outside the logger's range in a zone that held no stock that day. Count, sum over the period. "
                   "Context: these alerts need a facility fix but no product action."),
    kpi("Stock in IoT-monitored zones (goal 100%)",
        "SELECT s.snapshot_date::timestamp AS time, ROUND((100.0 * SUM(s.closing_qty) FILTER (WHERE d.zid IS NOT NULL) "
        "/ NULLIF(SUM(s.closing_qty), 0))::numeric, 1) AS pct FROM mart.fact_inventory_snapshot s "
        "JOIN mart.dim_storage_zone z ON z.zone_key = s.zone_key JOIN mart.dim_warehouse w ON w.warehouse_key = s.warehouse_key "
        "LEFT JOIN (SELECT DISTINCT storage_zone_id AS zid FROM mart.dim_device WHERE asset_type = 'WarehouseZone') d ON d.zid = z.storage_zone_id "
        f"WHERE $__timeFilter(s.snapshot_date) AND {F1} "
        f"AND s.snapshot_date <= (SELECT MAX(event_date) FROM {R} WHERE zone_key <> -1) GROUP BY 1 ORDER BY 1",
        (12, 4, 6, 6), unit="percent", decimals=1, steps=_steps((RED, None), (ORANGE, 80), (GREEN, 100)),
        desc="Definition: packs on hand stored in a zone that has an IoT logger / all packs on hand x 100. Latest day. Target 100 "
             "(act < 80). Loggers only cover zones 01-02 of each warehouse; stock is spread over zones 01-12."),
    kpi("Late-arriving readings (goal <= 2%)",
        f"SELECT date_trunc('day', h.hour_ts) AS time, ROUND((100.0 * SUM(h.late_readings) / NULLIF(SUM(h.readings), 0))::numeric, 2) AS pct "
        f"{JZ} WHERE {T1} GROUP BY 1 ORDER BY 1",
        (18, 4, 6, 6), unit="percent", decimals=2, steps=_steps((GREEN, None), (ORANGE, 2), (RED, 5)),
        desc="Definition: readings that reached the gateway more than 300 s after the event (LateArrivalFlag) / all readings. "
             "Per day; tile = latest day. Target <= 2% (act > 5%). A trust indicator: late readings mean a 'live' view is behind."),

    row_open("Where and when were zones out of range?", 10),
    heatmap("Heatmap: warehouse zone x day (red = product exposed, orange = breach in an empty zone)",
            f"SELECT date_trunc('day', h.hour_ts) AS time, z.storage_zone_id AS metric, "
            f"MAX(CASE WHEN h.product_breach_readings > 0 THEN 2 WHEN h.temp_breach_readings + h.humidity_breach_readings > 0 THEN 1 ELSE 0 END) AS state "
            f"{JZ} WHERE {T1} GROUP BY 1, 2 ORDER BY 1, 2",
            (0, 11, 15, 12),
            desc="One row per monitored zone, one cell per day. The legend names the three states; hover for the zone and day. "
                 "Most orange cells are cold rooms at WH001-WH005, which never hold stock (all 2-8 C stock is at WH006)."),
    heatmap("In transit: carrier x day (red = temperature outside product limits, orange = shock >= 2.5 g)",
            f"SELECT date_trunc('day', h.hour_ts) AS time, v.carrier_name AS metric, "
            f"MAX(CASE WHEN h.product_breach_readings > 0 THEN 2 WHEN h.shock_events > 0 THEN 1 ELSE 0 END) AS state "
            f"FROM {H} h JOIN mart.dim_vehicle v ON v.vehicle_key = h.vehicle_key WHERE $__timeFilter(h.hour_ts) AND h.vehicle_key <> -1 "
            f"GROUP BY 1, 2 ORDER BY 1, 2",
            (15, 11, 9, 12), labels=("In range", "Shock event", "Temperature excursion"),
            desc="Loads on the road, one row per carrier. Days without a moving shipment are empty. Warehouse filters do not apply "
                 "(a truck is not in a warehouse zone)."),

    row_open("What do we do now?", 23),
    status_table("Act first: zone-days with product exposed (latest 14 days of data)",
                 f"SELECT to_char(h.event_date, 'YYYY-MM-DD') AS day, w.warehouse_name AS warehouse, z.storage_zone_id AS zone, SUM(h.product_breach_readings) AS readings_out, "
                 f"MAX(h.max_temp_c) AS max_temp_c, ROUND(SUM(h.exposure_min) / 60.0, 1) AS hours_exposed, MAX(h.product_packs) AS packs_present, "
                 f"CASE WHEN SUM(h.exposure_min) >= 180 THEN '✖ Quarantine & QA review' ELSE '▲ Breach, no product' END AS status "
                 f"{JZ} WHERE {T1} AND h.product_breach_readings > 0 "
                 f"AND h.event_date > (SELECT MAX(event_date) - 14 FROM {H} WHERE $__timeFilter(hour_ts) AND zone_key <> -1) "
                 f"GROUP BY 1, 2, 3 ORDER BY 1 DESC, 6 DESC LIMIT 15",
                 (0, 24, 14, 10),
                 desc="Every zone-day where stock was present while the reading was outside the medicines' limits. Action: put the lots of "
                      "that zone on QA hold (EET 3 lists them) and check the cooling unit."),
    status_table("Scorecard per warehouse (selected period)",
                 f"SELECT w.warehouse_name AS warehouse, SUM(h.readings) AS readings, SUM(h.temp_breach_readings + h.humidity_breach_readings) AS device_breaches, "
                 f"SUM(h.product_breach_readings) AS product_breaches, ROUND(SUM(h.exposure_min) / 60.0, 1) AS exposure_h, "
                 f"SUM(h.critical_alerts) AS critical, CASE WHEN SUM(h.exposure_min) = 0 THEN '{OK}' WHEN SUM(h.exposure_min) < 1440 THEN '{WATCH}' "
                 f"ELSE '{ACT}' END AS status {JZ} WHERE {T1} GROUP BY 1 ORDER BY 5 DESC",
                 (14, 24, 10, 10), desc="Status: 0 h exposure on target, under 24 h watch, 24 h or more act (proposed)."),

    row_detail("Detail (one click away): latest reading per zone, temperatures and shocks", 34, [
        status_table("Latest reading per zone (live view)",
                     f"WITH l AS ({LATEST_Z}) SELECT w.warehouse_name AS warehouse, z.storage_zone_id AS zone, to_char(l.event_ts, 'DD Mon HH24:MI') AS at, "
                     f"l.temperature_c AS temp_c, l.humidity_pct AS rh_pct, CASE WHEN l.product_present = 1 THEN 'yes' ELSE 'no' END AS stock, "
                     f"CASE WHEN l.product_breach = 1 THEN '✖ Product exposed' WHEN l.temp_breach + l.humidity_breach > 0 THEN '▲ Breach, no product' "
                     f"ELSE '✔ In range' END AS status FROM l JOIN mart.dim_storage_zone z ON z.zone_key = l.zone_key "
                     f"JOIN mart.dim_warehouse w ON w.warehouse_id = z.warehouse_id WHERE {F1} ORDER BY 7 DESC, 2",
                     (0, 35, 12, 10)),
        timeseries("Daily max temperature by zone type and warehouse (degrees C)",
                   f"SELECT date_trunc('day', h.hour_ts) AS time, w.region || ' ' || CASE WHEN z.zone_type LIKE 'Cold%' THEN 'cold' ELSE 'ambient' END AS metric, "
                   f"MAX(h.max_temp_c) AS temp {JZ} WHERE {T1} GROUP BY 1, 2 ORDER BY 1", (12, 35, 12, 10), unit="celsius"),
        status_table("Shock events in transit (selected period)",
                     f"SELECT v.shipment_id, v.carrier_name AS carrier, v.transport_mode AS mode, v.lane, SUM(h.shock_events) AS shocks, MAX(h.max_shock_g) AS max_g, "
                     f"CASE WHEN MAX(h.max_shock_g) >= 3.5 THEN '{ACT}' ELSE '{WATCH}' END AS status FROM {H} h JOIN mart.dim_vehicle v ON v.vehicle_key = h.vehicle_key "
                     f"WHERE $__timeFilter(h.hour_ts) AND h.shock_events > 0 GROUP BY 1, 2, 3, 4 ORDER BY 6 DESC LIMIT 15",
                     (0, 45, 24, 8), desc="Critical >= 3.5 g (rule found in the data): inspect the packs of those shipments at receipt."),
    ]),
], "Phase 3 EET BI 1: live temperature and humidity excursion heatmap for warehouse zones and in-transit loads.", vars_1,
    "2025-12-01T00:00:00.000Z", "2026-02-28T23:59:59.000Z")

# ============================================================ EET 2  CARRIER OTIF & FREIGHT
B._id[0] = 0
F2 = "carrier_name IN ($carrier) AND transport_mode IN ($mode)"
T2 = f"$__timeFilter(month_start) AND {F2}"
OTIF = "100.0 * SUM(otif_lines) / NULLIF(SUM(lines), 0)"
CPP = "SUM(freight_usd) / NULLIF(SUM(shipped_packs), 0)"
vars_2 = [qvar("carrier", "Carrier", f"SELECT DISTINCT carrier_name FROM {CM} ORDER BY 1"),
          qvar("mode", "Transport mode", f"SELECT DISTINCT transport_mode FROM {CM} ORDER BY 1")]
DF = ("FROM mart.fact_inbound_delivery f JOIN mart.dim_carrier c ON c.carrier_key = f.carrier_key "
      "JOIN mart.dim_vehicle v ON v.shipment_id = f.shipment_id")
TF = ("$__timeFilter(f.actual_delivery_date_key::text::date) AND f.actual_delivery_date_key > 0 "
      "AND c.carrier_name IN ($carrier) AND f.transport_mode IN ($mode)")
carrier = eet_dashboard("eet-carrier", "EET 2 - Carrier OTIF & Freight Cost Efficiency", [
    header("Which carriers deliver on time and in full, at what freight cost - and which lanes should move to another carrier?",
           "where to shift volume or renegotiate rates at the next carrier review.",
           "logistics / procurement manager (strategic dashboard: compare, decide). OTIF = on time AND in full, per shipment line."),
    info_stat("Data through", f"SELECT to_char(MAX(to_date(actual_delivery_date_key::text, 'YYYYMMDD')), 'DD Mon YYYY') AS \"data through\" "
              "FROM mart.fact_inbound_delivery WHERE actual_delivery_date_key > 0", (16, 0, 4, 4),
              desc="Latest actual delivery date in the conformed delivery fact (Phase 2 mart). Shipments dispatched late in a month arrive early in the next one, so this can be a few days past the IoT data."),
    freshness()[1],
    kpi("OTIF (goal >= 95%)", f"SELECT month_start::timestamp AS time, ROUND(({OTIF})::numeric, 1) AS pct FROM {CM} WHERE {T2} GROUP BY 1 ORDER BY 1",
        (0, 4, 6, 6), unit="percent", decimals=1, steps=_steps((RED, None), (ORANGE, 90), (GREEN, 95)),
        desc="Definition: shipment lines delivered on or before the promised date AND with received = shipped (OTIFFlag) / all lines x 100. "
             "Grain: line; per month of actual delivery; tile = latest month. Target >= 95 (act < 90). Owner: logistics."),
    kpi("On time (goal >= 97%)", f"SELECT month_start::timestamp AS time, ROUND((100.0 * SUM(on_time_lines) / NULLIF(SUM(lines), 0))::numeric, 1) AS pct "
        f"FROM {CM} WHERE {T2} GROUP BY 1 ORDER BY 1", (6, 4, 6, 6), unit="percent", decimals=1,
        steps=_steps((RED, None), (ORANGE, 92), (GREEN, 97)),
        desc="Definition: lines with OnTimeDeliveryFlag = Y / all lines. Per month. Target >= 97 (act < 92)."),
    kpi("In full (goal >= 97%)", f"SELECT month_start::timestamp AS time, ROUND((100.0 * SUM(in_full_lines) / NULLIF(SUM(lines), 0))::numeric, 1) AS pct "
        f"FROM {CM} WHERE {T2} GROUP BY 1 ORDER BY 1", (12, 4, 6, 6), unit="percent", decimals=1,
        steps=_steps((RED, None), (ORANGE, 92), (GREEN, 97)),
        desc="Definition: lines with no damaged or short packs / all lines. Per month. Target >= 97 (act < 92)."),
    kpi("Freight cost per pack", f"SELECT month_start::timestamp AS time, ROUND(({CPP})::numeric, 3) AS usd FROM {CM} WHERE {T2} GROUP BY 1 ORDER BY 1",
        (18, 4, 6, 6), unit="currencyUSD", decimals=3, steps=_steps((BLUE, None)),
        desc="Definition: freight cost USD / packs shipped. Per month. Context, not a target: compare it with the service level "
             "(air costs about 3x road)."),

    row_open("Who performs, and at what price?", 10),
    bars("OTIF % by carrier (selected period, worst first)",
         f"SELECT carrier_name AS carrier, ROUND(({OTIF})::numeric, 1) AS \"OTIF %\" FROM {CM} WHERE {T2} GROUP BY 1 ORDER BY 2",
         (0, 11, 12, 9), "carrier", horizontal=True, unit="percent", colors={"OTIF %": NEUTRAL_BAR},
         desc="Sorted bars from zero; the 95% goal is in the title and the scorecard."),
    bars("Freight cost per pack by carrier (USD, cheapest first)",
         f"SELECT carrier_name AS carrier, ROUND(({CPP})::numeric, 3) AS \"USD per pack\" FROM {CM} WHERE {T2} GROUP BY 1 ORDER BY 2",
         (12, 11, 12, 9), "carrier", horizontal=True, unit="currencyUSD", colors={"USD per pack": NEUTRAL_BAR},
         desc="Read together with the left chart: a carrier that is both expensive and late is the first to lose volume."),

    row_open("Which lanes to act on?", 20),
    status_table("Act first: carrier x lane with the lowest OTIF (selected period, >= 3 lines)",
                 f"SELECT c.carrier_name AS carrier, v.lane, f.transport_mode AS mode, COUNT(*) AS lines, "
                 f"ROUND((100.0 * AVG(f.otif))::numeric, 1) AS otif_pct, SUM(1 - f.on_time) AS late_lines, SUM(f.damaged_qty + f.short_qty) AS damaged_short, "
                 f"ROUND((SUM(f.freight_cost_usd) / NULLIF(SUM(f.shipped_qty), 0))::numeric, 3) AS usd_per_pack, "
                 f"CASE WHEN AVG(f.otif) < 0.85 THEN '✖ Shift volume' WHEN AVG(f.otif) < 0.95 THEN '▲ Renegotiate' ELSE '{OK}' END AS status "
                 f"{DF} WHERE {TF} GROUP BY 1, 2, 3 HAVING COUNT(*) >= 3 ORDER BY 5, 4 DESC LIMIT 15",
                 (0, 21, 14, 10),
                 desc="Shift volume when OTIF < 85% on the lane; renegotiate (service credits) when 85-95%. Lanes with fewer than 3 "
                      "lines are not judged."),
    status_table("Carrier scorecard (selected period)",
                 f"SELECT carrier_name AS carrier, SUM(lines) AS lines, ROUND(({OTIF})::numeric, 1) AS otif_pct, "
                 f"ROUND((100.0 * SUM(on_time_lines) / NULLIF(SUM(lines), 0))::numeric, 1) AS on_time_pct, "
                 f"ROUND((100.0 * SUM(in_full_lines) / NULLIF(SUM(lines), 0))::numeric, 1) AS in_full_pct, ROUND(({CPP})::numeric, 3) AS usd_pack, "
                 f"SUM(shock_events) AS shocks, CASE WHEN {OTIF} >= 95 THEN '{OK}' WHEN {OTIF} >= 90 THEN '{WATCH}' ELSE '{ACT}' END AS status "
                 f"FROM {CM} WHERE {T2} GROUP BY 1 ORDER BY 3",
                 (14, 21, 10, 10), desc="Shocks = in-transit readings >= 2.5 g from the shipment loggers (IoT)."),

    row_detail("Detail (one click away): OTIF trend, exceptions and transit time", 31, [
        set_axis(timeseries("OTIF % per carrier per month",
                            f"SELECT month_start::timestamp AS time, carrier_name AS metric, ROUND(({OTIF})::numeric, 1) AS pct FROM {CM} "
                            f"WHERE {T2} GROUP BY 1, 2 ORDER BY 1", (0, 32, 12, 8), unit="percent"), 50, 100),
        status_table("Delivery exceptions by reason (selected period)",
                     f"SELECT COALESCE(NULLIF(f.exception_reason, ''), 'none') AS reason, COUNT(*) AS lines, SUM(1 - f.otif) AS not_otif, "
                     f"SUM(f.damaged_qty) AS damaged, SUM(f.short_qty) AS short {DF} WHERE {TF} GROUP BY 1 ORDER BY 2 DESC",
                     (12, 32, 12, 8)),
        table("Transit time and cost by transport mode",
              f"SELECT f.transport_mode AS mode, COUNT(*) AS lines, ROUND(AVG(f.transit_hours)::numeric, 1) AS avg_transit_h, "
              f"ROUND((SUM(f.freight_cost_usd) / NULLIF(SUM(f.distance_miles), 0))::numeric, 2) AS usd_per_mile, "
              f"ROUND((SUM(f.freight_cost_usd) / NULLIF(SUM(f.shipped_qty), 0))::numeric, 3) AS usd_per_pack, "
              f"ROUND((100.0 * AVG(f.otif))::numeric, 1) AS otif_pct {DF} WHERE {TF} GROUP BY 1 ORDER BY 5", (0, 40, 24, 6)),
    ]),
], "Phase 3 EET BI 2: carrier OTIF delivery performance and freight cost efficiency.", vars_2,
    "2025-03-01T00:00:00.000Z", "2026-02-28T23:59:59.000Z")

# ============================================================ EET 3  TRACEABILITY & RECALL
B._id[0] = 0
F3 = "w.warehouse_name IN ($wh) AND t.cold_chain_status IN ($status)"
JT = (f"FROM {T} t JOIN mart.dim_warehouse w ON w.warehouse_key = t.warehouse_key "
      "JOIN mart.dim_medicine m ON m.medicine_key = t.medicine_key")
T3 = f"$__timeFilter(t.first_snapshot) AND {F3}"
vars_3 = [qvar("wh", "Warehouse", "SELECT DISTINCT warehouse_name FROM mart.dim_warehouse WHERE warehouse_key <> -1 ORDER BY 1"),
          cvar("status", "Cold-chain status", "Exposed - QA review,Shock in transit - inspect,No excursion recorded", "All"),
          {"name": "batch", "label": "Batch (genealogy)", "type": "query", "datasource": B.DS, "refresh": 1, "multi": False,
           "includeAll": False, "query": f"SELECT production_batch_id FROM {T} GROUP BY 1 ORDER BY SUM(storage_exposure_min) DESC, 1",
           "current": {}}]
trace = eet_dashboard("eet-trace", "EET 3 - Batch Traceability & Recall Readiness", [
    header("Can every lot be traced from plant to pharmacy, which batches had a cold-chain excursion, and where did that stock go?",
           "which batches to put on QA hold or recall, and which pharmacies to contact.",
           "quality assurance and regulatory affairs (analytical dashboard: trace, explain). Chain: batch -> shipment + transit "
           "logger -> warehouse lot + zone logger -> pharmacy sales."),
    *freshness(),
    kpi("Lots traceable end to end (goal 100%)",
        f"SELECT date_trunc('month', t.first_snapshot)::timestamp AS time, ROUND((100.0 * AVG(t.has_batch * t.has_shipment * t.has_transit_iot * t.has_storage_iot))::numeric, 1) "
        f"AS pct {JT} WHERE {T3} GROUP BY 1 ORDER BY 1", (0, 4, 6, 6), unit="percent", decimals=1,
        steps=_steps((RED, None), (ORANGE, 80), (GREEN, 100)),
        desc="Definition: lots with all four links - released batch, shipment line, transit logger readings and zone logger readings "
             "during storage / all lots x 100. Per month of receipt; tile = latest month. Target 100 (act < 80). The weak link is the "
             "zone logger: most storage zones have none."),
    total_kpi("Lots exposed - QA review", f"SELECT date_trunc('month', t.first_snapshot)::timestamp AS time, COUNT(*) FILTER "
              f"(WHERE t.cold_chain_status = 'Exposed - QA review') AS lots {JT} WHERE {T3} GROUP BY 1 ORDER BY 1",
              (6, 4, 6, 6), unit="short", steps=_steps((GREEN, None), (ORANGE, 1), (RED, 20)),
              desc="Definition: lots whose zone or shipment logger recorded minutes outside the medicine limits while the lot was there. "
                   "Count, sum over the period of receipt. Goal 0."),
    total_kpi("Packs of exposed lots already sold", f"SELECT date_trunc('month', t.first_snapshot)::timestamp AS time, SUM(t.sold_packs) FILTER "
              f"(WHERE t.cold_chain_status = 'Exposed - QA review') AS packs {JT} WHERE {T3} GROUP BY 1 ORDER BY 1",
              (12, 4, 6, 6), unit="short", steps=_steps((GREEN, None), (ORANGE, 1), (RED, 10000)),
              desc="Definition: packs sold to pharmacies (fact_sales via warehouse_lot_id) from lots with recorded exposure. These are "
                   "the packs a recall would have to reach. Sum over the period."),
    total_kpi("Packs of exposed lots still on hand", f"SELECT date_trunc('month', t.first_snapshot)::timestamp AS time, SUM(t.on_hand_packs) FILTER "
              f"(WHERE t.cold_chain_status = 'Exposed - QA review') AS packs {JT} WHERE {T3} GROUP BY 1 ORDER BY 1",
              (18, 4, 6, 6), unit="short", steps=_steps((GREEN, None), (ORANGE, 1), (RED, 5000)),
              desc="Definition: closing packs on the latest snapshot of exposed lots. These can still be put on QA hold before sale."),

    row_open("Where is the exposure, and is traceability improving?", 10),
    bars("Lots by cold-chain status per warehouse (lots received in the period)",
         f"SELECT w.warehouse_name AS warehouse, COUNT(*) FILTER (WHERE t.cold_chain_status = 'Exposed - QA review') AS \"Exposed - QA review\", "
         f"COUNT(*) FILTER (WHERE t.cold_chain_status = 'Shock in transit - inspect') AS \"Shock in transit\", "
         f"COUNT(*) FILTER (WHERE t.cold_chain_status = 'No excursion recorded') AS \"No excursion recorded\" {JT} WHERE {T3} "
         f"GROUP BY 1 ORDER BY 2 DESC", (0, 11, 12, 9), "warehouse", horizontal=True, stacking="normal",
         colors={"Exposed - QA review": RED, "Shock in transit": ORANGE, "No excursion recorded": GREY},
         desc="'No excursion recorded' is not the same as 'safe' where the lot's zone has no logger (see the traceability KPI)."),
    timeseries("Traceability links per month of receipt (% of lots)",
               f"SELECT date_trunc('month', t.first_snapshot)::timestamp AS time, 'shipment + transit logger' AS metric, "
               f"ROUND((100.0 * AVG(t.has_shipment * t.has_transit_iot))::numeric, 1) AS pct {JT} WHERE {T3} GROUP BY 1, 2 "
               f"UNION ALL SELECT date_trunc('month', t.first_snapshot)::timestamp, 'zone logger in storage', ROUND((100.0 * AVG(t.has_storage_iot))::numeric, 1) "
               f"{JT} WHERE {T3} GROUP BY 1, 2 UNION ALL SELECT date_trunc('month', t.first_snapshot)::timestamp, 'sold to pharmacies', "
               f"ROUND((100.0 * AVG(t.has_sales))::numeric, 1) {JT} WHERE {T3} GROUP BY 1, 2 ORDER BY 1",
               (12, 11, 12, 9), unit="percent",
               desc="Each line is one link of the chain. 'Sold to pharmacies' falls for recent months because those lots are still being sold."),

    row_open("Which batches do we act on, and where did they go?", 20),
    status_table("Act first: batches with a recorded cold-chain excursion",
                 f"SELECT t.production_batch_id AS batch, MAX(m.generic_name) AS medicine, COUNT(*) AS lots, COUNT(DISTINCT t.warehouse_key) AS warehouses, "
                 f"ROUND(SUM(t.storage_exposure_min + t.transit_exposure_min) / 60.0, 1) AS exposure_h, MAX(t.storage_max_temp_c) AS max_temp_c, "
                 f"SUM(t.sold_packs) AS sold_packs, SUM(t.pharmacies_reached) AS pharmacies, SUM(t.on_hand_packs) AS on_hand, "
                 f"CASE WHEN SUM(t.on_hand_packs) > 0 THEN '✖ Quarantine & QA review' WHEN SUM(t.sold_packs) > 0 THEN '▲ Recall check (sold)' "
                 f"ELSE '✔ No action' END AS status {JT} WHERE {T3} AND t.cold_chain_status = 'Exposed - QA review' "
                 f"GROUP BY 1 ORDER BY CASE WHEN SUM(t.on_hand_packs) > 0 THEN 0 ELSE 1 END, 5 DESC LIMIT 15",
                 (0, 21, 15, 10),
                 desc="Quarantine = exposed packs are still in a warehouse; recall check = all exposed packs were sold, QA decides whether "
                      "to contact the pharmacies (list in the detail row)."),
    status_table("Genealogy of the selected batch ($batch): one row per lot",
                 f"SELECT t.warehouse_lot_id AS lot, w.warehouse_name AS warehouse, z.storage_zone_id AS zone, v.carrier_name AS carrier, "
                 f"to_char(t.dispatch_date, 'YYYY-MM-DD') AS dispatched, to_char(t.first_snapshot, 'YYYY-MM-DD') AS received, t.transit_shock_events AS shocks, "
                 f"ROUND(t.storage_exposure_min / 60.0, 1) AS storage_exp_h, t.sold_packs, t.pharmacies_reached AS pharmacies, t.on_hand_packs AS on_hand, "
                 f"CASE WHEN t.cold_chain_status = 'Exposed - QA review' THEN '{ACT}' WHEN t.cold_chain_status LIKE 'Shock%' THEN '{WATCH}' ELSE '{OK}' END AS status "
                 f"FROM {T} t JOIN mart.dim_warehouse w ON w.warehouse_key = t.warehouse_key JOIN mart.dim_storage_zone z ON z.zone_key = t.zone_key "
                 f"LEFT JOIN mart.dim_vehicle v ON v.vehicle_key = t.vehicle_key WHERE t.production_batch_id = '$batch' ORDER BY t.first_snapshot",
                 (15, 21, 9, 10), desc="Pick a batch in the 'Batch (genealogy)' filter (sorted by exposure, worst first)."),

    row_detail("Detail (one click away): recall contact list and batch origin for the selected batch", 31, [
        table("Pharmacies that received the selected batch ($batch)",
              "SELECT p.pharmacy_name AS pharmacy, p.city, p.state, s.warehouse_lot_id AS lot, SUM(s.qty_sold) AS packs, "
              "MIN(s.sale_timestamp_utc)::date AS first_sale, MAX(s.sale_timestamp_utc)::date AS last_sale "
              "FROM mart.fact_sales s JOIN mart.dim_pharmacy p ON p.pharmacy_key = s.pharmacy_key "
              "WHERE s.production_batch_id = '$batch' GROUP BY 1, 2, 3, 4 ORDER BY 5 DESC", (0, 32, 14, 9)),
        table("Batch origin (manufacturing)",
              "SELECT b.production_batch_id AS batch, b.manufacturing_order_id AS mo, p.plant_name AS plant, m.generic_name AS medicine, "
              "b.release_date, b.expiry_date, f.released_qty AS released, f.yield_pct, b.quality_test_status AS qa "
              "FROM mart.dim_batch b LEFT JOIN mart.fact_manufacturing_batch f ON f.batch_key = b.batch_key "
              "LEFT JOIN mart.dim_plant p ON p.plant_key = f.plant_key LEFT JOIN mart.dim_medicine m ON m.medicine_key = f.medicine_key "
              "WHERE b.production_batch_id = '$batch'", (14, 32, 10, 9)),
    ]),
], "Phase 3 EET BI 3: end-to-end batch traceability (plant -> shipment -> warehouse -> pharmacy) and recall readiness.", vars_3,
    "2025-03-01T00:00:00.000Z", "2026-02-28T23:59:59.000Z")

DASHBOARDS = [("11_eet_excursion_heatmap.json", excursions), ("12_eet_carrier_otif.json", carrier),
              ("13_eet_traceability.json", trace)]

if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    for fname, dash in DASHBOARDS:
        (OUT / fname).write_text(json.dumps(dash, indent=1))
        print("wrote", fname, len(dash["panels"]), "top-level panels")
