"""Generates the three Phase 2 (Inventory, Expiry & Replenishment) BI dashboards as Grafana JSON.

    python grafana/build_ier_dashboards.py

    ier-stock    IER 1 - Warehouse Stockout vs Overstock Monitoring   (operational: prioritize / act)
    ier-expiry   IER 2 - Near-Expiry Risk Matrix and Value at Risk    (analytical: diagnose / prioritize)
    ier-fefo     IER 3 - FEFO Compliance per Warehouse                (operational / compare)

Same design rules as the Phase 1 BI dashboards (Lecture 11): one audience and one decision each; a header
with purpose, decision and audience; "data through" and "pipeline last run" trust tiles; 4 KPI tiles with the
target in the title and the KPI contract in the (i) tooltip; 2 charts that answer different questions; an
action table that says WHAT to do; a scorecard with the status in words; detail one click away (collapsed row);
max 3 filters that apply to every panel; sorted bars from zero, lines for time, no pies; status never by colour
alone. Every panel is plain SQL on the published Postgres mart (mart.*). Targets are proposed assumptions."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import build_bi_dashboards as BI                               # noqa: E402  (helpers + style of Phase 1 BI)
import build_dashboards as B                                   # noqa: E402
from build_dashboards import BLUE, GREEN, ORANGE, RED, PURPLE, OUT, _steps, kpi, bars, timeseries, table  # noqa: E402
from build_bi_dashboards import (OK, WATCH, ACT, NEUTRAL_BAR, qvar, cvar, static_kpi, info_stat, status_table,  # noqa: E402
                                 row_open, row_detail, header, set_axis, scorecard)

TAG = "pharma-ier"
SP = "mart.agg_stock_position_daily"
EX = "mart.agg_expiry_risk_daily"
FW = "mart.agg_fefo_warehouse_month"
FACT = "mart.fact_inventory_snapshot"
GREY = "#9fa7b3"
# extra status words used by the IER action tables (always symbol + words, colour only repeats them)
BI.STATUS_COLORS.update({"✖ Stocked out": RED, "▲ Below safety stock": ORANGE, "✔ Sells in time": GREEN,
                         "▲ Transfer or promote": ORANGE, "✖ Write-off risk": RED, "Transfer": BLUE, "Reorder": PURPLE})


def freshness():
    return [
        info_stat("Data through", f"SELECT to_char(MAX(snapshot_date), 'DD Mon YYYY') AS \"data through\" FROM {SP}",
                  (16, 0, 4, 4), desc="Latest warehouse snapshot day in the published IER mart."),
        info_stat("Pipeline last run", "SELECT to_char(MAX(started_at), 'DD Mon HH24:MI') AS \"last run\" FROM ops.etl_step_log "
                  "WHERE dag_id = 'p2_ier_transform'", (20, 0, 4, 4),
                  desc="Start of the latest p2_ier_transform run (ops.etl_step_log, server time). The mart is published at the end of that run."),
    ]


def ier_dashboard(uid, title, panels, desc, variables):
    d = BI.bi_dashboard(uid, title, panels, desc, variables)
    d["tags"] = [TAG]
    # fixed 12-month window: history ends Dec 2025, IER refreshes 1 and 2 (Jan, Feb 2026) appear at the right edge
    d["time"] = {"from": "2025-03-01T00:00:00.000Z", "to": "2026-03-01T00:00:00.000Z"}
    return d


def month_end_rows(table_, cols, where):
    """One row per month: the month's LAST snapshot day (stock is semi-additive -> never sum across days)."""
    return (f"SELECT snapshot_date AS month_start, {cols} FROM {table_} WHERE {where} AND snapshot_date IN "
            f"(SELECT MAX(snapshot_date) FROM {table_} WHERE $__timeFilter(snapshot_date) GROUP BY date_trunc('month', snapshot_date)) "
            f"GROUP BY snapshot_date")


# ============================================================ IER 1  STOCKOUT vs OVERSTOCK
B._id[0] = 0
F1 = "warehouse_name IN ($wh) AND disease_category IN ($disease) AND cold_chain_flag IN ($cold)"
T1 = f"$__timeFilter(snapshot_date) AND {F1}"
LATEST1 = f"snapshot_date = (SELECT MAX(snapshot_date) FROM {SP} WHERE $__timeFilter(snapshot_date))"
vars_1 = [qvar("wh", "Warehouse", f"SELECT DISTINCT warehouse_name FROM {SP} ORDER BY 1"),
          qvar("disease", "Disease category", f"SELECT DISTINCT disease_category FROM {SP} ORDER BY 1"),
          cvar("cold", "Cold-chain medicine", "Y,N", "All")]
OVER_PCT = ("100.0 * SUM(on_hand_value_usd) FILTER (WHERE stock_status = 'Overstock') / NULLIF(SUM(on_hand_value_usd), 0)")
COVER = "SUM(on_hand) / NULLIF(SUM(adu), 0)"
STATUS_ORDER = "CASE stock_status WHEN 'Stocked out' THEN 1 WHEN 'At risk' THEN 2 WHEN 'Healthy' THEN 3 WHEN 'Overstock' THEN 4 ELSE 5 END"
stock = ier_dashboard("ier-stock", "IER 1 - Warehouse Stockout vs Overstock Monitoring", [
    header("Which warehouse x medicine lines are about to run out, and where is stock piling up?",
           "what to reorder or transfer today, and which overstock to stop replenishing.",
           "replenishment planners and warehouse managers (operational dashboard: prioritize, act). "
           "A line = one medicine in one warehouse."),
    *freshness(),
    kpi("Stocked-out lines (goal 0)",
        f"SELECT snapshot_date::timestamp AS time, COUNT(*) FILTER (WHERE stock_status = 'Stocked out') AS lines FROM {SP} WHERE {T1} GROUP BY 1 ORDER BY 1",
        (0, 4, 6, 6), unit="short", steps=_steps((GREEN, None), (ORANGE, 1), (RED, 10)),
        desc="Definition: lines with 0 packs on hand although packs were shipped in the last 28 days (demand exists). "
             "Unit/grain: count of warehouse x medicine lines, per day; tile = latest day. Target 0 (watch 1-9, act >= 10). "
             "Exclusions: lines with no demand in 28 days. Owner: replenishment planning; refreshed each pipeline run."),
    kpi("Lines below safety stock (goal <= 10)",
        f"SELECT snapshot_date::timestamp AS time, COUNT(*) FILTER (WHERE stock_status = 'At risk') AS lines FROM {SP} WHERE {T1} GROUP BY 1 ORDER BY 1",
        (6, 4, 6, 6), unit="short", steps=_steps((GREEN, None), (ORANGE, 11), (RED, 25)),
        desc="Definition: days of cover (on hand / avg daily shipped, trailing 28 days) below the medicine's safety-stock days "
             "(dim_medicine). Count of lines, latest day. Target <= 10 (act >= 25)."),
    kpi("Stock value in overstock (goal <= 25%)",
        f"SELECT snapshot_date::timestamp AS time, ROUND(({OVER_PCT})::numeric, 1) AS pct FROM {SP} WHERE {T1} GROUP BY 1 ORDER BY 1",
        (12, 4, 6, 6), unit="percent", decimals=1, steps=_steps((GREEN, None), (ORANGE, 25), (RED, 40)),
        desc="Definition: share of on-hand value (closing packs x batch cost per pack) in lines whose days of cover exceed "
             "2 x (safety stock + review cycle + manufacturing lead time). Percent, latest day. Target <= 25% (act > 40%)."),
    kpi("Network days of cover",
        f"SELECT snapshot_date::timestamp AS time, ROUND(({COVER})::numeric, 0) AS days FROM {SP} WHERE {T1} GROUP BY 1 ORDER BY 1",
        (18, 4, 6, 6), unit="suffix: days", decimals=0, steps=_steps((BLUE, None)),
        desc="Definition: total packs on hand / total average daily packs shipped (28 days). Context only (no target): a high "
             "network cover together with stockouts means stock is in the wrong warehouse, not missing."),

    row_open("Where is the problem today, and is it getting better?", 10),
    bars("Stock status by warehouse (latest day, lines; most urgent first)",
         f"SELECT warehouse_name AS warehouse, COUNT(*) FILTER (WHERE stock_status = 'Stocked out') AS \"Stocked out\", "
         f"COUNT(*) FILTER (WHERE stock_status = 'At risk') AS \"Below safety stock\", COUNT(*) FILTER (WHERE stock_status = 'Healthy') AS \"Healthy\", "
         f"COUNT(*) FILTER (WHERE stock_status = 'Overstock') AS \"Overstock\" FROM {SP} WHERE {LATEST1} AND {F1} "
         f"GROUP BY 1 ORDER BY COUNT(*) FILTER (WHERE stock_status IN ('Stocked out', 'At risk')) DESC, 1",
         (0, 11, 12, 9), "warehouse", horizontal=True, stacking="normal",
         colors={"Stocked out": RED, "Below safety stock": ORANGE, "Healthy": GREY, "Overstock": PURPLE},
         desc="Each bar = the medicine lines of one warehouse on the latest day, split by status (legend in words). Sorted by "
              "stocked-out + below-safety-stock lines. Bars start at zero."),
    timeseries("Lines stocked out, below safety stock and overstocked per day",
               f"SELECT snapshot_date::timestamp AS time, CASE stock_status WHEN 'At risk' THEN 'Below safety stock' ELSE stock_status END AS metric, "
               f"COUNT(*) AS lines FROM {SP} WHERE {T1} AND stock_status IN ('Stocked out', 'At risk', 'Overstock') GROUP BY 1, 2 ORDER BY 1",
               (12, 11, 12, 9), unit="short", colors={"Stocked out": RED, "Below safety stock": ORANGE, "Overstock": PURPLE},
               desc="Trend of the three problem states. New refreshes appear at the right edge."),

    row_open("What should we do first?", 20),
    status_table("Act first: replenish or transfer (latest day)",
                 f"WITH cur AS (SELECT * FROM {SP} WHERE {LATEST1}), "
                 f"src AS (SELECT medicine_id, warehouse_name, "
                 f"ROUND(on_hand - adu * (max_cover_days / 2.0)) AS surplus, "
                 f"ROW_NUMBER() OVER (PARTITION BY medicine_id ORDER BY on_hand - adu * (max_cover_days / 2.0) DESC) AS rk "
                 f"FROM cur WHERE stock_status = 'Overstock') "
                 f"SELECT c.warehouse_name AS warehouse, c.generic_name AS medicine, c.on_hand, c.days_of_cover AS cover_days, "
                 f"c.safety_stock_days AS safety_days, c.suggested_reorder_qty AS need_packs, "
                 f"CASE WHEN s.surplus >= c.suggested_reorder_qty THEN 'Transfer' ELSE 'Reorder' END AS action, "
                 f"COALESCE(s.warehouse_name, '-') AS transfer_from, COALESCE(s.surplus, 0) AS surplus_there, "
                 f"CASE c.stock_status WHEN 'Stocked out' THEN '✖ Stocked out' ELSE '▲ Below safety stock' END AS status "
                 f"FROM cur c LEFT JOIN src s ON s.medicine_id = c.medicine_id AND s.rk = 1 AND s.warehouse_name <> c.warehouse_name "
                 f"WHERE c.stock_status IN ('Stocked out', 'At risk') AND c.{F1.replace(' AND ', ' AND c.')} "
                 f"ORDER BY CASE c.stock_status WHEN 'Stocked out' THEN 0 ELSE 1 END, c.days_of_cover NULLS FIRST, c.suggested_reorder_qty DESC LIMIT 15",
                 (0, 21, 15, 10),
                 desc="need_packs = avg daily demand x (safety stock + review cycle + lead time) - on hand. If another warehouse holds an "
                      "overstock of the same medicine larger than the need, the action is Transfer (cheaper and faster than a new batch)."),
    scorecard("Scorecard: latest day vs previous month-end and target",
              month_end_rows(SP, f"COUNT(*) FILTER (WHERE stock_status = 'Stocked out') AS so, COUNT(*) FILTER (WHERE stock_status = 'At risk') AS ar, "
                                 f"COUNT(*) FILTER (WHERE stock_status = 'Overstock') AS ov, {OVER_PCT} AS ovp, {COVER} AS cover, "
                                 f"SUM(on_hand_value_usd) / 1000.0 AS val, SUM(suggested_reorder_qty) AS need", F1), [
                  ("Stocked-out lines", "so", "0", "lo", 0, 9, 0),
                  ("Lines below safety stock", "ar", "<= 10", "lo", 10, 24, 0),
                  ("Overstocked lines", "ov", "lower is better", "info", 0, 0, 0),
                  ("Overstock share of value %", "ovp", "<= 25", "lo", 25, 40, 1),
                  ("Network days of cover", "cover", "context", "info", 0, 0, 0),
                  ("On-hand value (USD thousand)", "val", "context", "info", 0, 0, 1),
                  ("Packs needed to restore cover", "need", "lower is better", "info", 0, 0, 0)], (15, 21, 9, 10)),

    row_detail("Detail (one click away): capacity, replenishment supply and the full stock list", 31, [
        bars("Warehouse capacity used (latest day, % of total capacity)",
             f"SELECT s.warehouse_name AS warehouse, ROUND((100.0 * SUM(s.on_hand) / MAX(w.total_capacity_packs))::numeric, 1) AS used_pct "
             f"FROM {SP} s JOIN mart.dim_warehouse w ON w.warehouse_id = s.warehouse_id WHERE {LATEST1} AND {F1.replace('warehouse_name', 's.warehouse_name')} "
             f"GROUP BY 1 ORDER BY 2 DESC", (0, 32, 12, 8), "warehouse", horizontal=True, unit="percent", colors={"used_pct": NEUTRAL_BAR},
             desc="On-hand packs / warehouse total capacity (dim_warehouse). The New England Cold Chain Hub is the smallest site."),
        timeseries("Replenishment supply per month: packs released by plants vs received by warehouses",
                   "SELECT date_trunc('month', to_date(release_date_key::text, 'YYYYMMDD'))::timestamp AS time, 'released by plants' AS metric, "
                   "SUM(released_qty) AS packs FROM mart.fact_manufacturing_batch WHERE release_date_key > 0 "
                   "AND $__timeFilter(to_date(release_date_key::text, 'YYYYMMDD')) GROUP BY 1, 2 "
                   "UNION ALL SELECT date_trunc('month', to_date(actual_delivery_date_key::text, 'YYYYMMDD'))::timestamp, 'received by warehouses', "
                   "SUM(received_qty) FROM mart.fact_inbound_delivery WHERE actual_delivery_date_key > 0 "
                   "AND $__timeFilter(to_date(actual_delivery_date_key::text, 'YYYYMMDD')) GROUP BY 1, 2 ORDER BY 1",
                   (12, 32, 12, 8), unit="short", style="bars", colors={"released by plants": BLUE, "received by warehouses": GREY},
                   desc="From fact_manufacturing_batch and fact_inbound_delivery: is supply keeping up with what warehouses ship?"),
        status_table("Inbound deliveries by carrier (selected period)",
                     "SELECT c.carrier_name AS carrier, COUNT(*) AS lines, SUM(f.received_qty) AS packs, "
                     "ROUND((100.0 * AVG(f.otif))::numeric, 1) AS otif_pct, ROUND(AVG(f.transit_hours)::numeric, 0) AS transit_h, "
                     "ROUND((SUM(f.freight_cost_usd) / NULLIF(SUM(f.shipped_qty), 0))::numeric, 3) AS freight_usd_per_pack, "
                     f"CASE WHEN AVG(f.otif) >= 0.95 THEN '{OK}' WHEN AVG(f.otif) >= 0.85 THEN '{WATCH}' ELSE '{ACT}' END AS status "
                     "FROM mart.fact_inbound_delivery f JOIN mart.dim_carrier c ON c.carrier_key = f.carrier_key "
                     "WHERE $__timeFilter(to_date(f.actual_delivery_date_key::text, 'YYYYMMDD')) GROUP BY 1 ORDER BY otif_pct",
                     (0, 40, 12, 8), desc="OTIF target >= 95% (proposed). Late inbound deliveries are a cause of stockouts."),
        table("Full stock position (latest day, every active line)",
              f"SELECT warehouse_name AS warehouse, generic_name AS medicine, disease_category AS disease, cold_chain_flag AS cold, on_hand, "
              f"adu AS demand_per_day, days_of_cover AS cover_days, safety_stock_days AS safety_days, max_cover_days, stock_status AS status "
              f"FROM {SP} WHERE {LATEST1} AND {F1} ORDER BY {STATUS_ORDER}, days_of_cover", (12, 40, 12, 8)),
    ]),
], "Phase 2 IER BI 1: real-time regional warehouse stockout vs overstock threshold monitoring.", vars_1)


# ============================================================ IER 2  NEAR-EXPIRY RISK MATRIX
B._id[0] = 0
F2 = F1
T2 = f"$__timeFilter(snapshot_date) AND {F2}"
LATEST2 = f"snapshot_date = (SELECT MAX(snapshot_date) FROM {EX} WHERE $__timeFilter(snapshot_date))"
B30, B60, B90, B180 = "'1 0-30 days'", "'2 31-60 days'", "'3 61-90 days'", "'4 91-180 days'"
VAL = lambda buckets: f"COALESCE(SUM(value_usd) FILTER (WHERE expiry_bucket IN ({buckets})), 0)"   # noqa: E731
MATRIX_STEPS = _steps((GREEN, None), (ORANGE, 1), (RED, 5000))
expiry = ier_dashboard("ier-expiry", "IER 2 - Near-Expiry Risk Matrix and Value at Risk", [
    header("How much stock value will expire in the next 30 / 60 / 90 days, where is it, and can it still be sold?",
           "which lots to transfer, promote or return before they expire, and how much money is at risk.",
           "inventory controller and finance (analytical dashboard: diagnose, prioritize)."),
    *freshness(),
    kpi("Value expiring in 0-30 days (goal $0)",
        f"SELECT snapshot_date::timestamp AS time, {VAL(B30)} AS usd FROM {EX} WHERE {T2} GROUP BY 1 ORDER BY 1",
        (0, 4, 6, 6), unit="currencyUSD", steps=_steps((GREEN, None), (ORANGE, 1), (RED, 5000)),
        desc="Definition: closing packs x batch cost per pack, lots with 1-30 days to expiry. USD, latest day. Target $0 "
             "(watch > 0, act >= $5,000). Exclusions: lots already expired (shown as write-off). Owner: inventory control."),
    kpi("Financial value at risk, 0-90 days",
        f"SELECT snapshot_date::timestamp AS time, {VAL(f'{B30}, {B60}, {B90}')} AS usd FROM {EX} WHERE {T2} GROUP BY 1 ORDER BY 1",
        (6, 4, 6, 6), unit="currencyUSD", steps=_steps((GREEN, None), (ORANGE, 5000), (RED, 25000)),
        desc="Definition: value (at batch cost) of lots expiring within 90 days. USD, latest day. Watch >= $5k, act >= $25k (proposed)."),
    kpi("Packs below customer min. shelf life",
        f"SELECT snapshot_date::timestamp AS time, COALESCE(SUM(below_mrsl_packs), 0) AS packs FROM {EX} WHERE {T2} GROUP BY 1 ORDER BY 1",
        (12, 4, 6, 6), unit="short", steps=_steps((GREEN, None), (ORANGE, 1000), (RED, 10000)),
        desc="Definition: packs whose days to expiry are below the medicine's minimum remaining shelf life (180-270 days, "
             "dim_medicine) - customers may refuse them, so they must be sold to a willing channel or transferred now."),
    kpi("Expired write-off this month (goal $0)",
        f"SELECT date_trunc('month', snapshot_date)::timestamp AS time, COALESCE(SUM(expired_value_usd), 0) AS usd FROM {EX} WHERE {T2} GROUP BY 1 ORDER BY 1",
        (18, 4, 6, 6), unit="currencyUSD", steps=_steps((GREEN, None), (ORANGE, 1), (RED, 5000)),
        desc="Definition: packs written off as expired x batch cost per pack, summed per calendar month; tile = latest month "
             "(month to date). Target $0."),

    row_open("Where is the risk, and is it growing?", 10),
    table("Risk matrix: value (USD) by warehouse x days to expiry (latest day)",
          f"SELECT warehouse_name AS warehouse, ROUND({VAL(B30)}::numeric) AS \"0-30 days\", ROUND({VAL(B60)}::numeric) AS \"31-60 days\", "
          f"ROUND({VAL(B90)}::numeric) AS \"61-90 days\", ROUND({VAL(f'{B30}, {B60}, {B90}')}::numeric) AS \"total 0-90\", "
          f"ROUND({VAL(B180)}::numeric) AS \"91-180 days\", COALESCE(SUM(lots) FILTER (WHERE expiry_bucket IN ({B30}, {B60}, {B90})), 0) AS \"lots 0-90\" "
          f"FROM {EX} WHERE {LATEST2} AND {F2} GROUP BY 1 ORDER BY 5 DESC, 1", (0, 11, 13, 9),
          cell_colors={"0-30 days": MATRIX_STEPS, "31-60 days": MATRIX_STEPS, "61-90 days": MATRIX_STEPS, "total 0-90": MATRIX_STEPS},
          desc="The 30/60/90-day risk matrix. Cell colour repeats the number (green = $0, orange = some value, red >= $5,000); "
               "read the number, not the colour. 91-180 days is the early-warning column."),
    timeseries("Value at risk per day by expiry window (USD)",
               f"SELECT snapshot_date::timestamp AS time, substr(expiry_bucket, 3) AS metric, SUM(value_usd) AS usd FROM {EX} "
               f"WHERE {T2} AND expiry_bucket IN ({B30}, {B60}, {B90}) GROUP BY 1, 2 ORDER BY 1",
               (13, 11, 11, 9), unit="currencyUSD", colors={"0-30 days": RED, "31-60 days": ORANGE, "61-90 days": "#C8A2C8"},
               desc="Value moving through the 90/60/30-day windows. A line that rises and then drops to 0 was sold, transferred or written off."),

    row_open("Which lots do we move first?", 20),
    status_table("Act first: lots expiring within 180 days (latest day)",
                 f"WITH d AS (SELECT warehouse_id, medicine_id, adu FROM {SP} WHERE snapshot_date = (SELECT MAX(snapshot_date) FROM {SP})), "
                 f"l AS (SELECT w.warehouse_name, w.warehouse_id, m.medicine_id, m.generic_name, m.disease_category, m.cold_chain_flag, "
                 f"f.warehouse_lot_id, to_char(to_date(f.expiry_date_key::text, 'YYYYMMDD'), 'YYYY-MM-DD') AS expiry_date, f.days_to_expiry, f.closing_qty, f.closing_value_usd "
                 f"FROM {FACT} f JOIN mart.dim_warehouse w ON w.warehouse_key = f.warehouse_key JOIN mart.dim_medicine m ON m.medicine_key = f.medicine_key "
                 f"WHERE f.snapshot_date = (SELECT MAX(snapshot_date) FROM {EX} WHERE $__timeFilter(snapshot_date)) "
                 f"AND f.closing_qty > 0 AND f.days_to_expiry BETWEEN 1 AND 180) "
                 f"SELECT l.warehouse_name AS warehouse, l.warehouse_lot_id AS lot, l.generic_name AS medicine, l.expiry_date, "
                 f"l.days_to_expiry AS days_left, l.closing_qty AS packs, ROUND(l.closing_value_usd::numeric) AS value_usd, "
                 f"d.adu AS demand_per_day, ROUND((l.closing_qty / NULLIF(d.adu, 0))::numeric) AS days_to_sell, "
                 f"CASE WHEN d.adu > 0 AND l.closing_qty / d.adu <= l.days_to_expiry * 0.8 THEN '✔ Sells in time' "
                 f"WHEN d.adu > 0 AND l.closing_qty / d.adu <= l.days_to_expiry * 1.5 THEN '▲ Transfer or promote' ELSE '✖ Write-off risk' END AS status "
                 f"FROM l LEFT JOIN d ON d.warehouse_id = l.warehouse_id AND d.medicine_id = l.medicine_id "
                 f"WHERE l.{F2.replace(' AND ', ' AND l.')} ORDER BY l.days_to_expiry, l.closing_value_usd DESC LIMIT 15",
                 (0, 21, 15, 10),
                 desc="days_to_sell = packs / average daily demand of that medicine in that warehouse (28 days). Sells in time if it needs "
                      "<= 80% of the days left; Transfer or promote if <= 150%; otherwise write-off risk. Read from the lot-level fact "
                      "(the Postgres table is partitioned by snapshot_date, so only the latest month's partition is scanned)."),
    scorecard("Scorecard: latest day vs previous month-end and target",
              month_end_rows(EX, f"{VAL(B30)} AS v30, {VAL(f'{B30}, {B60}, {B90}')} AS v90, COALESCE(SUM(below_mrsl_packs), 0) AS mrsl, "
                                 f"COALESCE(SUM(lots) FILTER (WHERE expiry_bucket IN ({B30}, {B60}, {B90})), 0) AS lots90, "
                                 f"COALESCE(SUM(value_usd) FILTER (WHERE expiry_bucket = {B180}), 0) AS v180", F2), [
                  ("Value expiring 0-30 days (USD)", "v30", "0", "lo", 0, 4999, 0),
                  ("Value at risk 0-90 days (USD)", "v90", "< 5,000", "lo", 4999, 24999, 0),
                  ("Lots expiring within 90 days", "lots90", "lower is better", "info", 0, 0, 0),
                  ("Early warning 91-180 days (USD)", "v180", "context", "info", 0, 0, 0),
                  ("Packs below min. shelf life", "mrsl", "< 1,000", "lo", 999, 9999, 0)], (15, 21, 9, 10),
              desc="Month-end snapshot values (stock is semi-additive: never summed across days)."),

    row_detail("Detail (one click away): write-offs by month, risk by medicine, shelf life at arrival", 31, [
        timeseries("Expired write-off per month (USD at batch cost)",
                   f"SELECT date_trunc('month', snapshot_date)::timestamp AS time, SUM(expired_value_usd) AS \"expired USD\" FROM {EX} "
                   f"WHERE {T2} GROUP BY 1 ORDER BY 1", (0, 32, 12, 8), unit="currencyUSD", style="bars", colors={"expired USD": RED}),
        bars("Value expiring within 180 days by medicine (latest day)",
             f"SELECT generic_name AS medicine, ROUND(SUM(value_usd)::numeric) AS usd FROM {EX} WHERE {LATEST2} AND {F2} "
             f"AND expiry_bucket IN ({B30}, {B60}, {B90}, {B180}) GROUP BY 1 ORDER BY 2 DESC LIMIT 10",
             (12, 32, 12, 8), "medicine", horizontal=True, unit="currencyUSD", colors={"usd": NEUTRAL_BAR}),
        table("Shelf life left when stock arrives at the warehouse (selected period)",
              f"SELECT w.warehouse_name AS warehouse, COUNT(*) AS lots_received, ROUND(AVG(f.days_to_expiry)) AS avg_days_left_at_arrival, "
              f"MIN(f.days_to_expiry) AS min_days_left FROM {FACT} f JOIN mart.dim_warehouse w ON w.warehouse_key = f.warehouse_key "
              f"WHERE f.received_qty > 0 AND $__timeFilter(f.snapshot_date) GROUP BY 1 ORDER BY 3",
              (0, 40, 24, 7)),
    ]),
], "Phase 2 IER BI 2: near-expiry risk matrix (30/60/90 days) and financial at-risk value.", vars_1)


# ============================================================ IER 3  FEFO COMPLIANCE
B._id[0] = 0
F3 = "warehouse_name IN ($wh)"
T3 = f"$__timeFilter(month_start) AND {F3}"
LATEST3 = f"month_start = (SELECT MAX(month_start) FROM {FW} WHERE $__timeFilter(month_start))"
FEFO = "100.0 * SUM(picking_lot_days - non_fefo_lot_days) / NULLIF(SUM(picking_lot_days), 0)"
FEFO_STEPS = _steps((RED, None), (ORANGE, 95), (GREEN, 98))
vars_3 = [qvar("wh", "Warehouse", f"SELECT DISTINCT warehouse_name FROM {FW} ORDER BY 1")]
fefo = ier_dashboard("ier-fefo", "IER 3 - FEFO Compliance Score per Warehouse", [
    header("Do warehouses pick the lot that expires first (FEFO), and which site needs attention?",
           "which warehouse's picking process to audit or retrain this month.",
           "warehouse operations manager and quality assurance (operational dashboard: compare, act)."),
    *freshness(),
    kpi("FEFO compliance (goal >= 98%)",
        f"SELECT month_start::timestamp AS time, ROUND(({FEFO})::numeric, 2) AS \"FEFO %\" FROM {FW} WHERE {T3} GROUP BY 1 ORDER BY 1",
        (0, 4, 6, 6), unit="percent", decimals=2, steps=FEFO_STEPS,
        desc="Definition: picks (lot-days with packs shipped) where the earliest-expiring available lot was used, / all picks x 100. "
             "Percent, warehouse x month; tile = latest month (month to date). Target >= 98 (watch 95-98, act < 95; proposed - "
             "GDP expects FEFO by default). Owner: warehouse operations."),
    kpi("Non-FEFO picks this month (lower = better)",
        f"SELECT month_start::timestamp AS time, SUM(non_fefo_lot_days) AS picks FROM {FW} WHERE {T3} GROUP BY 1 ORDER BY 1",
        (6, 4, 6, 6), unit="short", steps=_steps((BLUE, None)),
        desc="Definition: number of lot-days on which a later-expiring lot was picked before an earlier one. Count per month."),
    kpi("Order picking accuracy (goal >= 99%)",
        f"SELECT month_start::timestamp AS time, ROUND(SUM(picking_accuracy_pct * picking_lot_days)::numeric / NULLIF(SUM(picking_lot_days), 0), 2) AS pct "
        f"FROM {FW} WHERE {T3} GROUP BY 1 ORDER BY 1",
        (12, 4, 6, 6), unit="percent", decimals=2, steps=_steps((RED, None), (ORANGE, 98), (GREEN, 99)),
        desc="Definition: average OrderPickingAccuracyPct of the WMS on pick days, weighted by number of picks. Target >= 99 (act < 98)."),
    kpi("Expired packs this month (goal 0)",
        f"SELECT month_start::timestamp AS time, SUM(expired_packs) AS packs FROM {FW} WHERE {T3} GROUP BY 1 ORDER BY 1",
        (18, 4, 6, 6), unit="short", steps=_steps((GREEN, None), (ORANGE, 1), (RED, 1000)),
        desc="Definition: packs written off as expired in the month. The cost of FEFO breaks: an old lot left behind expires."),

    row_open("Which warehouse breaks FEFO most, and is it improving?", 10),
    bars("Non-FEFO picks per 100 picks by warehouse (latest month, worst first)",
         f"SELECT warehouse_name AS warehouse, ROUND((100.0 * SUM(non_fefo_lot_days) / NULLIF(SUM(picking_lot_days), 0))::numeric, 2) AS \"non-FEFO per 100 picks\" "
         f"FROM {FW} WHERE {LATEST3} AND {F3} GROUP BY 1 ORDER BY 2 DESC",
         (0, 11, 11, 9), "warehouse", horizontal=True, colors={"non-FEFO per 100 picks": NEUTRAL_BAR},
         desc="Shown as the error rate so the bars can start at zero and differences stay visible (compliance % = 100 - this). Goal <= 2."),
    set_axis(timeseries("FEFO compliance % per warehouse per month (goal line 98%)",
                        f"SELECT month_start::timestamp AS time, warehouse_name AS metric, fefo_compliance_pct AS pct FROM {FW} WHERE {T3} ORDER BY 1",
                        (11, 11, 13, 9), unit="percent",
                        desc="Lines may use a 90-100 axis (time comparison, not size). Anything under 98 misses the proposed target."), 90, 100),

    row_open("Where exactly does FEFO break, and how does each site score?", 20),
    status_table("Act first: warehouse x medicine with most non-FEFO picks (latest month)",
                 f"WITH x AS (SELECT w.warehouse_name, m.generic_name, m.cold_chain_flag, COUNT(*) FILTER (WHERE f.shipped_qty > 0) AS picks, "
                 f"COUNT(*) FILTER (WHERE f.shipped_qty > 0 AND s.fefo_compliance_flag = 'N') AS non_fefo, "
                 f"SUM(f.shipped_qty) FILTER (WHERE s.fefo_compliance_flag = 'N') AS packs_out_of_order, "
                 f"COUNT(DISTINCT f.warehouse_lot_id) AS lots_held, MIN(f.days_to_expiry) FILTER (WHERE f.closing_qty > 0) AS earliest_expiry_days "
                 f"FROM {FACT} f JOIN mart.dim_warehouse w ON w.warehouse_key = f.warehouse_key "
                 f"JOIN mart.dim_medicine m ON m.medicine_key = f.medicine_key JOIN mart.dim_inventory_status s ON s.inv_status_key = f.inv_status_key "
                 f"WHERE f.snapshot_date >= (SELECT MAX(month_start) FROM {FW} WHERE $__timeFilter(month_start)) AND w.{F3} GROUP BY 1, 2, 3) "
                 f"SELECT warehouse_name AS warehouse, generic_name AS medicine, cold_chain_flag AS cold, picks, non_fefo, packs_out_of_order, "
                 f"lots_held, earliest_expiry_days, CASE WHEN earliest_expiry_days <= 180 THEN '{ACT}' ELSE '{WATCH}' END AS status "
                 f"FROM x WHERE non_fefo > 0 ORDER BY CASE WHEN earliest_expiry_days <= 180 THEN 0 ELSE 1 END, non_fefo DESC, packs_out_of_order DESC LIMIT 15",
                 (0, 21, 14, 10),
                 desc="Act = FEFO was broken while a lot of that medicine was within 180 days of expiry (that lot is now likely to expire). "
                      "Watch = the skipped lots still have long shelf life."),
    status_table("Warehouse scorecard (latest month)",
                 f"SELECT warehouse_name AS warehouse, ROUND(({FEFO})::numeric, 2) AS fefo_pct, "
                 f"ROUND((SUM(picking_accuracy_pct * picking_lot_days) / NULLIF(SUM(picking_lot_days), 0))::numeric, 2) AS pick_acc_pct, "
                 f"ROUND(AVG(dock_to_stock_hours)::numeric, 1) AS dock_to_stock_h, SUM(cycle_count_abs_variance) AS count_variance, "
                 f"SUM(expired_packs) AS expired, CASE WHEN ROUND(({FEFO})::numeric, 2) >= 98 THEN '{OK}' WHEN ROUND(({FEFO})::numeric, 2) >= 95 THEN '{WATCH}' ELSE '{ACT}' END AS status "
                 f"FROM {FW} WHERE {LATEST3} AND {F3} GROUP BY 1 ORDER BY 2",
                 (14, 21, 10, 10), desc="Status uses the FEFO target (>= 98 on target, 95-98 watch, < 95 act)."),

    row_detail("Detail (one click away): FEFO vs write-offs and warehouse process metrics", 31, [
        table("12 months per warehouse: FEFO, expired packs, damage and counting accuracy",
              f"SELECT warehouse_name AS warehouse, ROUND(({FEFO})::numeric, 2) AS fefo_pct, SUM(non_fefo_lot_days) AS non_fefo_picks, "
              f"SUM(expired_packs) AS expired_packs, SUM(damaged_packs) AS damaged_packs, SUM(cycle_counts) AS cycle_counts, "
              f"SUM(cycle_count_abs_variance) AS count_abs_variance FROM {FW} WHERE {T3} GROUP BY 1 ORDER BY 2",
              (0, 32, 12, 8), cell_colors={"fefo_pct": FEFO_STEPS}),
        timeseries("Dock-to-stock hours per month (receiving speed)",
                   f"SELECT month_start::timestamp AS time, warehouse_name AS metric, dock_to_stock_hours AS hours FROM {FW} WHERE {T3} "
                   f"AND dock_to_stock_hours IS NOT NULL ORDER BY 1", (12, 32, 12, 8), unit="h"),
    ]),
], "Phase 2 IER BI 3: FEFO (First-Expired, First-Out) compliance score per warehouse.", vars_3)

DASHBOARDS = [("8_ier_stockout_overstock.json", stock), ("9_ier_near_expiry_risk.json", expiry),
              ("10_ier_fefo_compliance.json", fefo)]

if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    for fname, dash in DASHBOARDS:
        (OUT / fname).write_text(json.dumps(dash, indent=1))
        print("wrote", fname, len(dash["panels"]), "top-level panels")
