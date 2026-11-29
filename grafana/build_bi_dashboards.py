"""Generates the three Phase 1 BI dashboards (Grafana JSON) on the published marts (mart.*).

    python grafana/build_bi_dashboards.py

Dashboards (the three BI problems of the Phase 1 brief):
    bi-hospital  BI 1 - Hospital Forecast vs Actual and Unfulfilled Demand   (analytical: diagnose / prioritize)
    bi-channel   BI 2 - Channel Revenue Split and Gross Margin               (strategic: compare / explain)
    bi-movers    BI 3 - Fast vs Slow Moving Medicines                        (operational: prioritize)

Design rules applied (Lecture 11, BI Dashboard Design):
  * one audience, one decision per dashboard; the purpose is written in the header;
  * 4 KPI tiles (each with a target or a comparison in the title), 2 main charts that answer different questions,
    one action table + scorecard, everything else one step away in a collapsed "Detail" row;
  * chart form follows the task: sorted bars to compare, lines for time, tables for lookup (no pies/donuts);
  * bars start at zero; neutral base colour, accent only for meaning; status is ALWAYS also written as text
    (check / triangle / cross + words), never colour alone;
  * every dashboard shows "data through" and "last pipeline refresh"; unknown values are shown as Unknown (not as N);
  * at most 3 filters, all labelled, all applied to every panel.
Every panel is a plain SQL query on mart.* (copy it to rebuild a panel by hand). Targets are proposed course
assumptions (the project brief gives none) and are listed in the Excel BI.Dynamics sheet."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import build_dashboards as B                                     # noqa: E402  (re-uses the helper functions)
from build_dashboards import (BLUE, GREEN, ORANGE, RED, PURPLE, TEAL, DS, OUT, _steps, _panel, kpi, bars,  # noqa: E402
                              timeseries, table, text, fixed)

BI_TAG = "pharma-bi"
HOSP = "mart.agg_hospital_month_disease"
SALES = "mart.agg_sales_month_channel_medicine"
CH_COLORS = {"Retail": BLUE, "Hospital": TEAL, "E-commerce": ORANGE}
NEUTRAL_BAR = "#8AA4C8"           # quiet base colour for single-series bars
OK, WATCH, ACT = "✔ On target", "▲ Watch", "✖ Act"
STATUS_COLORS = {OK: GREEN, WATCH: ORANGE, ACT: RED, "No target": "#9fa7b3", "Review": ORANGE,
                 "Review (cold chain)": RED, "Unknown flag": PURPLE}


# ------------------------------------------------------------------ helpers
def qvar(name, label, sql):
    """Multi-select filter whose options come from a query (default: All)."""
    return {"name": name, "label": label, "type": "query", "datasource": DS, "refresh": 1, "sort": 1,
            "query": sql, "definition": sql, "includeAll": True, "multi": True,
            "current": {"selected": True, "text": ["All"], "value": ["$__all"]}, "options": []}


def cvar(name, label, values, default, multi=True):
    opts = [{"text": v, "value": v, "selected": v == default} for v in values.split(",")]
    cur = {"selected": True, "text": ["All"], "value": ["$__all"]} if multi else {"selected": True, "text": default, "value": default}
    return {"name": name, "label": label, "type": "custom", "query": values, "includeAll": multi, "multi": multi,
            "current": cur, "options": opts}


def static_kpi(title, sql, g, unit=None, steps=None, decimals=None, desc=""):
    """KPI tile for a whole-period value (no trend). SQL returns ONE numeric column."""
    d = {"color": {"mode": "thresholds"}, "thresholds": steps or _steps((BLUE, None))}
    if unit:
        d["unit"] = unit
    if decimals is not None:
        d["decimals"] = decimals
    return _panel("stat", title, sql, g, desc=desc, defaults=d, fmt="table", options={
        "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}, "colorMode": "value",
        "graphMode": "none", "textMode": "value", "justifyMode": "auto", "orientation": "auto"})


def info_stat(title, sql, g, desc=""):
    """Small text tile (a date or a name), no colour."""
    return _panel("stat", title, sql, g, desc=desc, defaults={"color": {"mode": "fixed", "fixedColor": "#9fa7b3"}}, fmt="table",
                  options={"reduceOptions": {"calcs": ["lastNotNull"], "fields": "/.*/", "values": False}, "colorMode": "none",
                           "graphMode": "none", "textMode": "value", "justifyMode": "center", "orientation": "auto"})


def status_table(title, sql, g, status_col="status", cell_colors=None, desc=""):
    """Table whose status column is coloured text that also carries a symbol and words (never colour alone)."""
    t = table(title, sql, g, cell_colors=cell_colors, desc=desc)
    mp = {k: {"color": c, "text": k} for k, c in STATUS_COLORS.items()}
    t["fieldConfig"]["overrides"].append({"matcher": {"id": "byName", "options": status_col}, "properties": [
        {"id": "custom.cellOptions", "value": {"type": "color-text"}}, {"id": "mappings", "value": [{"type": "value", "options": mp}]}]})
    return t


def row_open(title, y):
    return B.row(title, y)


def row_detail(title, y, panels):
    """Collapsed row: the panels inside are one click away."""
    r = B.row(title, y)
    r["collapsed"] = True
    r["panels"] = panels
    return r


def header(purpose, decision, audience, g=(0, 0, 16, 4)):
    t = text(f"### {purpose}\n**Decision:** {decision}  \n**For:** {audience}", g)
    t["description"] = ("Filters apply to every panel. KPI tiles show the latest month of the selected period. The latest month can be "
                        "partial while a refresh is running. Targets are proposed course assumptions (see the scorecard).")
    return t


def freshness(table_name, y=0):
    return [
        info_stat("Data through", f"SELECT to_char(MAX(month_start), 'Mon YYYY') AS \"data through\" FROM {table_name}",
                  (16, y, 4, 4), desc="Latest month in the published mart. The newest month may be incomplete until the next refresh."),
        info_stat("Pipeline last run", "SELECT to_char(MAX(started_at), 'DD Mon HH24:MI') AS \"last run\" FROM ops.etl_step_log WHERE dag_id = 'p1_transform'",
                  (20, y, 4, 4), desc="Start time of the latest p1_transform run (ops.etl_step_log). The marts are published at the end of that run."),
    ]


def bi_dashboard(uid, title, panels, desc, variables):
    d = B.dashboard(uid, title, panels, desc, variables=variables)
    d["tags"] = [BI_TAG]
    d["refresh"] = "1m"
    d["time"] = {"from": "2025-07-01T00:00:00.000Z", "to": "2026-07-01T00:00:00.000Z"}   # fixed: data is a frozen 2026 dataset, new refreshes appear at the right edge
    d["version"] = 4
    d["links"] = []                                   # navigation through the Dashboards menu (keeps the filter bar clean)
    for p in list(d["panels"]) + [q for r in d["panels"] for q in r.get("panels", [])]:
        defaults = p.get("fieldConfig", {}).get("defaults", {})
        if p["type"] == "stat":
            p["options"]["wideLayout"] = False         # number above the sparkline, not on top of it
            p["options"]["graphMode"] = p["options"].get("graphMode", "none")
        if p["type"] == "table":
            c = defaults.setdefault("custom", {})
            c["minWidth"] = 60                        # default 150 px per column forced a horizontal scrollbar
            c["align"] = "auto"
        if p["type"] == "barchart":
            defaults.setdefault("custom", {})["gradientMode"] = "none"
            defaults["custom"]["fillOpacity"] = 85
        if p["type"] == "timeseries":
            c = defaults.setdefault("custom", {})
            c["gradientMode"] = "none"
            c["fillOpacity"] = 85 if c.get("drawStyle") == "bars" else 0
    return d


def set_axis(panel, vmin=None, vmax=None):
    if vmin is not None:
        panel["fieldConfig"]["defaults"]["min"] = vmin
    if vmax is not None:
        panel["fieldConfig"]["defaults"]["max"] = vmax
    return panel


def scorecard(title, month_sql, metrics, g, desc=""):
    """KPI scorecard: latest month vs prior month vs target, with a TEXT status.
    metrics = (label, alias, target_text, kind, good, watch, decimals); kind hi = higher is better, lo = lower is better,
    info = no target. month_sql returns month_start + one numeric column per alias."""
    parts = []
    for label, a, tgt, kind, good, watch, dec in metrics:
        latest = f"MAX({a}) FILTER (WHERE rn = 1)"
        if kind == "hi":
            st = f"CASE WHEN {latest} >= {good} THEN '{OK}' WHEN {latest} >= {watch} THEN '{WATCH}' ELSE '{ACT}' END"
        elif kind == "lo":
            st = f"CASE WHEN {latest} <= {good} THEN '{OK}' WHEN {latest} <= {watch} THEN '{WATCH}' ELSE '{ACT}' END"
        else:
            st = "'No target'"
        parts.append(f"SELECT '{label}' AS kpi, ROUND(({latest})::numeric, {dec}) AS latest, "
                     f"ROUND((MAX({a}) FILTER (WHERE rn = 2))::numeric, {dec}) AS prior, '{tgt}' AS target, {st} AS status FROM r")
    sql = (f"WITH m AS ({month_sql}), r AS (SELECT *, ROW_NUMBER() OVER (ORDER BY month_start DESC) AS rn FROM m) "
           + " UNION ALL ".join(parts))
    return status_table(title, sql, g, desc=desc or "Latest month in the selected period vs the month before, and the proposed target.")


# ============================================================ BI 1  HOSPITAL FORECAST vs ACTUAL
B._id[0] = 0
FA = ("$__timeFilter(month_start) AND hospital_type IN ($htype) AND hospital_name IN ($hospital) "
      "AND disease_category IN ($disease)")
vars_a = [
    qvar("htype", "Hospital type", f"SELECT DISTINCT hospital_type FROM {HOSP} ORDER BY 1"),
    qvar("hospital", "Hospital", f"SELECT DISTINCT hospital_name FROM {HOSP} ORDER BY 1"),
    qvar("disease", "Disease category", f"SELECT DISTINCT disease_category FROM {HOSP} ORDER BY 1"),
]
ACC = "100.0 * (1 - SUM(ABS(consumed_qty - forecast_demand)) / NULLIF(SUM(forecast_demand), 0))"
FILLR = "100.0 * (1 - SUM(unfulfilled_demand) / NULLIF(SUM(requested_qty), 0))"
H_MONTH = (f"SELECT month_start, {ACC} AS acc, SUM(consumed_qty) / NULLIF(SUM(forecast_demand), 0) AS ratio, {FILLR} AS fill, "
           f"SUM(unfulfilled_demand) AS unf, SUM(stockout_days) AS stock, 100.0 * SUM(wastage_qty) / NULLIF(SUM(received_qty), 0) AS waste "
           f"FROM {HOSP} WHERE {FA} GROUP BY month_start")
FILL_STEPS = _steps((RED, None), (ORANGE, 95), (GREEN, 99))
ACC_STEPS = _steps((RED, None), (ORANGE, 90), (GREEN, 95))
hospital = bi_dashboard("bi-hospital", "BI 1 - Hospital Forecast vs Actual and Unfulfilled Demand", [
    header("Is the hospital demand forecast reliable, and where does demand stay unmet?",
           "which hospital-disease pairs need a better forecast or more stock this month.",
           "hospital supply planners and the supply-chain manager (analytical dashboard: diagnose, prioritize)."),
    *freshness(HOSP),
    kpi("Forecast accuracy (goal >= 95%)",
        f"SELECT month_start::timestamp AS time, ROUND(({ACC})::numeric, 1) AS \"accuracy %\" FROM {HOSP} WHERE {FA} GROUP BY month_start ORDER BY 1",
        (0, 4, 6, 6), unit="percent", steps=ACC_STEPS, decimals=1,
        desc="Definition: 100 x (1 - sum|consumed - forecast| / sum forecast). Unit/grain: percent, hospital x disease x month. "
             "Time rule: calendar month. Target: >= 95 (watch 90-95, act < 90). Exclusions: none. Owner: supply planning; refreshed each pipeline run."),
    kpi("Fill rate (goal >= 99%)",
        f"SELECT month_start::timestamp AS time, ROUND(({FILLR})::numeric, 2) AS \"fill rate %\" FROM {HOSP} WHERE {FA} GROUP BY month_start ORDER BY 1",
        (6, 4, 6, 6), unit="percent", steps=FILL_STEPS, decimals=2,
        desc="Definition: 100 x (1 - unfulfilled demand / requested quantity). Percent, hospital x disease x month. Target >= 99 (act < 95). Owner: supply planning."),
    kpi("Unfulfilled packs (lower = better)",
        f"SELECT month_start::timestamp AS time, SUM(unfulfilled_demand) AS packs FROM {HOSP} WHERE {FA} GROUP BY month_start ORDER BY 1",
        (12, 4, 6, 6), unit="short", steps=_steps((BLUE, None)),
        desc="Definition: sum of unfulfilled_demand (packs requested but not received). No target set: compare with the prior month in the scorecard."),
    kpi("Stockout days (lower = better)",
        f"SELECT month_start::timestamp AS time, SUM(stockout_days) AS days FROM {HOSP} WHERE {FA} GROUP BY month_start ORDER BY 1",
        (18, 4, 6, 6), unit="short", steps=_steps((GREEN, None), (ORANGE, 10), (RED, 30)),
        desc="Definition: sum of days with zero stock, hospital x medicine x month. Watch >= 10, act >= 30 per month (proposed)."),

    row_open("Is the forecast reliable? Where is demand unmet?", 10),
    set_axis(timeseries("Consumption vs forecast (packs per month)",
                        f"SELECT month_start::timestamp AS time, SUM(forecast_demand) AS forecast, SUM(consumed_qty) AS consumed FROM {HOSP} WHERE {FA} GROUP BY month_start ORDER BY 1",
                        (0, 11, 14, 9), unit="short", colors={"forecast": BLUE, "consumed": ORANGE},
                        desc="The two lines should overlap. Consumed above forecast = hospitals needed more than planned (stockout risk)."), 0),
    bars("Unfulfilled packs by hospital (selected period, highest first)",
         f"SELECT hospital_name AS hospital, SUM(unfulfilled_demand) AS unfulfilled FROM {HOSP} WHERE {FA} GROUP BY 1 ORDER BY 2 DESC",
         (14, 11, 10, 9), "hospital", horizontal=True, colors={"unfulfilled": NEUTRAL_BAR},
         desc="Bars start at zero. Total unfulfilled packs of the selected period per hospital."),

    row_open("What should we act on first?", 20),
    status_table("Act first: hospital x disease with the most unmet demand (selected period)",
                 f"SELECT hospital_name AS hospital, disease_category AS disease, SUM(unfulfilled_demand) AS unfulfilled, "
                 f"ROUND(({FILLR})::numeric, 2) AS fill_rate_pct, SUM(stockout_days) AS stockout_days, "
                 f"CASE WHEN {FILLR} >= 99 THEN '{OK}' WHEN {FILLR} >= 95 THEN '{WATCH}' ELSE '{ACT}' END AS status "
                 f"FROM {HOSP} WHERE {FA} GROUP BY 1, 2 ORDER BY SUM(unfulfilled_demand) DESC LIMIT 10",
                 (0, 21, 14, 9), desc="Top 10 pairs by unfulfilled packs. Status uses the fill-rate target (>= 99 on target, 95-99 watch, < 95 act)."),
    scorecard("Scorecard: latest month vs prior month and target", H_MONTH, [
        ("Forecast accuracy %", "acc", ">= 95", "hi", 95, 90, 1),
        ("Consumption / forecast", "ratio", "0.90 - 1.10", "info", 0, 0, 2),
        ("Fill rate %", "fill", ">= 99", "hi", 99, 95, 2),
        ("Unfulfilled packs", "unf", "lower is better", "info", 0, 0, 0),
        ("Stockout days", "stock", "<= 10", "lo", 10, 30, 0),
        ("Wastage %", "waste", "<= 2", "lo", 2, 5, 2)], (14, 21, 10, 9)),

    row_detail("Detail (one click away): bias by hospital and medicines behind the unmet demand", 30, [
        status_table("Forecast bias by hospital: consumption / forecast (1.00 = perfect; 0.90-1.10 on target)",
                     f"SELECT hospital_name AS hospital, SUM(forecast_demand) AS forecast, SUM(consumed_qty) AS consumed, "
                     f"ROUND((SUM(consumed_qty) / NULLIF(SUM(forecast_demand), 0))::numeric, 3) AS ratio, "
                     f"CASE WHEN SUM(consumed_qty) / NULLIF(SUM(forecast_demand), 0) BETWEEN 0.9 AND 1.1 THEN '{OK}' "
                     f"WHEN SUM(consumed_qty) / NULLIF(SUM(forecast_demand), 0) BETWEEN 0.8 AND 1.2 THEN '{WATCH}' ELSE '{ACT}' END AS status "
                     f"FROM {HOSP} WHERE {FA} GROUP BY 1 ORDER BY 4 DESC", (0, 31, 12, 9)),
        status_table("Medicines with the most unfulfilled demand (selected period)",
                     "SELECT m.generic_name AS medicine, m.disease_category AS disease, SUM(f.requested_qty) AS requested, SUM(f.unfulfilled_demand) AS unfulfilled, "
                     "ROUND((100.0 * (1 - SUM(f.unfulfilled_demand) / NULLIF(SUM(f.requested_qty), 0)))::numeric, 2) AS fill_rate_pct, SUM(f.stockout_days) AS stockout_days, "
                     f"CASE WHEN 100.0 * (1 - SUM(f.unfulfilled_demand) / NULLIF(SUM(f.requested_qty), 0)) >= 99 THEN '{OK}' "
                     f"WHEN 100.0 * (1 - SUM(f.unfulfilled_demand) / NULLIF(SUM(f.requested_qty), 0)) >= 95 THEN '{WATCH}' ELSE '{ACT}' END AS status "
                     "FROM mart.fact_hospital_demand f JOIN mart.dim_hospital h ON h.hospital_key = f.hospital_key "
                     "JOIN mart.dim_medicine m ON m.medicine_key = f.medicine_key JOIN mart.dim_date d ON d.date_key = f.month_date_key "
                     "WHERE $__timeFilter(d.full_date) AND h.hospital_type IN ($htype) AND h.hospital_name IN ($hospital) AND m.disease_category IN ($disease) "
                     "GROUP BY 1, 2 ORDER BY SUM(f.unfulfilled_demand) DESC LIMIT 15", (12, 31, 12, 9)),
    ]),
], "Hospital forecast vs actual consumption and unfulfilled demand (BI problem 1 of Phase 1).", vars_a)


# ============================================================ BI 2  CHANNEL REVENUE and MARGIN
B._id[0] = 0
FB = "$__timeFilter(month_start) AND channel_group IN ($channel) AND disease_category IN ($disease)"
vars_b = [
    qvar("channel", "Channel", f"SELECT DISTINCT channel_group FROM {SALES} ORDER BY 1"),
    qvar("disease", "Disease category", f"SELECT DISTINCT disease_category FROM {SALES} ORDER BY 1"),
]
MARGIN_PCT = "100.0 * SUM(gross_margin) / NULLIF(SUM(net_sales), 0)"
DISC_PCT = "100.0 * SUM(discount_amount) / NULLIF(SUM(gross_sales), 0)"
RET_PCT = "100.0 * SUM(returned_units) / NULLIF(SUM(units_sold), 0)"
MARGIN_STEPS = _steps((RED, None), (ORANGE, 15), (GREEN, 20))
C_MONTH = (f"SELECT month_start, SUM(net_sales) AS rev, {MARGIN_PCT} AS margin, {DISC_PCT} AS disc, {RET_PCT} AS ret, "
           f"SUM(net_sales) / NULLIF(SUM(txn_count), 0) AS aov FROM {SALES} WHERE {FB} GROUP BY month_start")
channel = bi_dashboard("bi-channel", "BI 2 - Channel Revenue Split and Gross Margin", [
    header("Which channel brings the revenue, and which one earns the margin?",
           "where to focus commercial effort and which discounts or returns to question.",
           "commercial director and finance (strategic dashboard: compare, explain)."),
    *freshness(SALES),
    kpi("Net revenue (USD)",
        f"SELECT month_start::timestamp AS time, SUM(net_sales) AS revenue FROM {SALES} WHERE {FB} GROUP BY month_start ORDER BY 1",
        (0, 4, 6, 6), unit="currencyUSD", steps=_steps((BLUE, None)),
        desc="Definition: sum of net_sales (gross sales - discounts), USD, channel x medicine x month. No target set: compare with the prior month in the scorecard."),
    kpi("Gross margin (goal >= 20%)",
        f"SELECT month_start::timestamp AS time, ROUND(({MARGIN_PCT})::numeric, 2) AS \"margin %\" FROM {SALES} WHERE {FB} GROUP BY month_start ORDER BY 1",
        (6, 4, 6, 6), unit="percent", steps=MARGIN_STEPS, decimals=1,
        desc="Definition: 100 x sum(gross_margin) / sum(net_sales); gross margin = net sales - cost of goods sold. Target >= 20 (act < 15, proposed). Owner: finance."),
    kpi("Discount rate (goal <= 5%)",
        f"SELECT month_start::timestamp AS time, ROUND(({DISC_PCT})::numeric, 2) AS \"discount %\" FROM {SALES} WHERE {FB} GROUP BY month_start ORDER BY 1",
        (12, 4, 6, 6), unit="percent", steps=_steps((GREEN, None), (ORANGE, 5), (RED, 8)), decimals=2,
        desc="Definition: 100 x sum(discount_amount) / sum(gross_sales). Target <= 5 (act > 8, proposed)."),
    kpi("Return rate (goal <= 2%)",
        f"SELECT month_start::timestamp AS time, ROUND(({RET_PCT})::numeric, 2) AS \"returns %\" FROM {SALES} WHERE {FB} GROUP BY month_start ORDER BY 1",
        (18, 4, 6, 6), unit="percent", steps=_steps((GREEN, None), (ORANGE, 2), (RED, 4)), decimals=2,
        desc="Definition: 100 x returned units / units sold. Target <= 2 (act > 4, proposed)."),

    row_open("Which channel brings the revenue? Which earns the margin?", 10),
    set_axis(timeseries("Net revenue by channel per month (USD, stacked: the total is the sum of the channels)",
                        f"SELECT month_start::timestamp AS time, channel_group AS metric, SUM(net_sales) AS revenue FROM {SALES} WHERE {FB} GROUP BY 1, 2 ORDER BY 1",
                        (0, 11, 12, 9), style="bars", stacking="normal", unit="currencyUSD", colors=CH_COLORS), 0),
    set_axis(timeseries("Gross margin % by channel per month (axis 0-40%)",
                        f"SELECT month_start::timestamp AS time, channel_group AS metric, ROUND(({MARGIN_PCT})::numeric, 2) AS margin FROM {SALES} WHERE {FB} GROUP BY 1, 2 ORDER BY 1",
                        (12, 11, 12, 9), unit="percent", colors=CH_COLORS,
                        desc="Lines on top of each other mean the channels earn the same margin; a line that separates marks a channel to investigate."), 0, 40),

    row_open("How do the channels compare? Is the target met?", 20),
    status_table("Channel scorecard (selected period; share = share of net revenue of the three channels)",
                 f"SELECT channel_group AS channel, ROUND(SUM(net_sales)::numeric) AS net_revenue, "
                 f"ROUND((100.0 * SUM(net_sales) / SUM(SUM(net_sales)) OVER ())::numeric, 1) AS share_pct, "
                 f"ROUND(({MARGIN_PCT})::numeric, 2) AS margin_pct, ROUND(({DISC_PCT})::numeric, 2) AS discount_pct, "
                 f"ROUND(({RET_PCT})::numeric, 2) AS return_pct, "
                 f"CASE WHEN {MARGIN_PCT} >= 20 THEN '{OK}' WHEN {MARGIN_PCT} >= 15 THEN '{WATCH}' ELSE '{ACT}' END AS status "
                 f"FROM {SALES} WHERE {FB} GROUP BY 1 ORDER BY 2 DESC",
                 (0, 21, 14, 9), desc="One row per channel, sorted by revenue. Status uses the margin target (>= 20 on target, 15-20 watch, < 15 act)."),
    scorecard("Scorecard: latest month vs prior month and target", C_MONTH, [
        ("Net revenue (USD)", "rev", "no target", "info", 0, 0, 0),
        ("Gross margin %", "margin", ">= 20", "hi", 20, 15, 1),
        ("Discount rate %", "disc", "<= 5", "lo", 5, 8, 2),
        ("Return rate %", "ret", "<= 2", "lo", 2, 4, 2),
        ("Avg order value (USD)", "aov", "no target", "info", 0, 0, 2)], (14, 21, 10, 9)),

    row_detail("Detail (one click away): where margin is made or lost", 30, [
        status_table("Lowest-margin medicine x channel (selected period)",
                     f"SELECT generic_name AS medicine, channel_group AS channel, ROUND(SUM(net_sales)::numeric) AS net_revenue, ROUND(({MARGIN_PCT})::numeric, 2) AS margin_pct, "
                     f"CASE WHEN {MARGIN_PCT} >= 20 THEN '{OK}' WHEN {MARGIN_PCT} >= 15 THEN '{WATCH}' ELSE '{ACT}' END AS status "
                     f"FROM {SALES} WHERE {FB} GROUP BY 1, 2 HAVING SUM(net_sales) > 0 ORDER BY ({MARGIN_PCT}) ASC LIMIT 10", (0, 31, 12, 9)),
        table("Gross margin % by disease category and channel (selected period)",
              f"SELECT disease_category AS disease, "
              f"ROUND((100.0 * SUM(gross_margin) FILTER (WHERE channel_group = 'Retail') / NULLIF(SUM(net_sales) FILTER (WHERE channel_group = 'Retail'), 0))::numeric, 2) AS \"Retail\", "
              f"ROUND((100.0 * SUM(gross_margin) FILTER (WHERE channel_group = 'Hospital') / NULLIF(SUM(net_sales) FILTER (WHERE channel_group = 'Hospital'), 0))::numeric, 2) AS \"Hospital\", "
              f"ROUND((100.0 * SUM(gross_margin) FILTER (WHERE channel_group = 'E-commerce') / NULLIF(SUM(net_sales) FILTER (WHERE channel_group = 'E-commerce'), 0))::numeric, 2) AS \"E-commerce\" "
              f"FROM {SALES} WHERE {FB} GROUP BY 1 ORDER BY 1", (12, 31, 12, 9), cell_colors={"Retail": MARGIN_STEPS, "Hospital": MARGIN_STEPS, "E-commerce": MARGIN_STEPS}),
        table("Monthly numbers by channel (last 36 rows)",
              f"SELECT year_month AS month, channel_group AS channel, ROUND(SUM(net_sales)::numeric) AS net_revenue, ROUND(SUM(gross_margin)::numeric) AS gross_margin, "
              f"ROUND(({MARGIN_PCT})::numeric, 2) AS margin_pct, SUM(txn_count) AS transactions FROM {SALES} WHERE {FB} GROUP BY 1, 2 ORDER BY 1 DESC, 2 LIMIT 36",
              (0, 40, 24, 9), cell_colors={"margin_pct": MARGIN_STEPS}),
    ]),
], "Channel revenue split and gross margin comparison: Retail vs Hospital vs E-commerce (BI problem 2 of Phase 1).", vars_b)


# ============================================================ BI 3  FAST vs SLOW MOVERS
B._id[0] = 0
FC = ("$__timeFilter(month_start) AND disease_category IN ($disease) "
      "AND COALESCE(cold_chain_flag, 'Unknown') IN ($cold)")
vars_c = [
    cvar("topn", "Top / bottom N", "5,10,15,20", "10", multi=False),
    qvar("disease", "Disease category", f"SELECT DISTINCT disease_category FROM {SALES} ORDER BY 1"),
    cvar("cold", "Cold-chain flag", "Y,N,Unknown", "All"),
]
RANKED = (f"(SELECT medicine_id, MAX(generic_name) AS generic_name, MAX(therapeutic_class) AS therapeutic_class, SUM(units_sold) AS units, SUM(net_sales) AS revenue, "
          f"SUM(gross_margin) AS margin, COUNT(DISTINCT month_start) AS months_sold, MAX(COALESCE(cold_chain_flag, 'Unknown')) AS cold, "
          f"RANK() OVER (ORDER BY SUM(units_sold) DESC) AS fast_rank, RANK() OVER (ORDER BY SUM(units_sold) ASC) AS slow_rank "
          f"FROM {SALES} WHERE {FC} GROUP BY medicine_id)")
TOPSHARE = "100.0 * SUM(units) FILTER (WHERE fast_rank <= $topn) / NULLIF(SUM(units), 0)"
movers = bi_dashboard("bi-movers", "BI 3 - Fast vs Slow Moving Medicines", [
    header("Which medicines move fast, which barely move, and what should procurement do about the slow ones?",
           "which slow movers to review (price, promotion, smaller batches) and which fast movers to protect from stockouts.",
           "inventory and procurement managers (operational dashboard: prioritize)."),
    *freshness(SALES),
    static_kpi("Top-N share (goal <= 50%)", f"SELECT ROUND(({TOPSHARE})::numeric, 1) AS share FROM {RANKED} r",
               (0, 4, 6, 6), unit="percent", steps=_steps((GREEN, None), (ORANGE, 50), (RED, 70)),
               desc="Definition: 100 x units of the N fastest medicines / units of all medicines, selected period and filters. Above 50 = sales depend on few medicines (proposed target)."),
    static_kpi("Bottom-N share (info only)",
               f"SELECT ROUND((100.0 * SUM(units) FILTER (WHERE slow_rank <= $topn) / NULLIF(SUM(units), 0))::numeric, 2) AS share FROM {RANKED} r",
               (6, 4, 6, 6), unit="percent", steps=_steps((BLUE, None)), decimals=2,
               desc="Definition: 100 x units of the N slowest medicines / all units. Information only: the lower it is, the more stock sits in slow items."),
    static_kpi("Fast : slow ratio (info only)",
               f"SELECT ROUND((SUM(units) FILTER (WHERE fast_rank <= $topn) / NULLIF(SUM(units) FILTER (WHERE slow_rank <= $topn), 0))::numeric, 1) AS ratio FROM {RANKED} r",
               (12, 4, 6, 6), steps=_steps((BLUE, None)), unit="x", desc="Definition: units of the N fastest medicines divided by units of the N slowest. Information only."),
    static_kpi("Cold-chain in bottom N (goal 0)",
               f"SELECT COUNT(*) FILTER (WHERE slow_rank <= $topn AND cold = 'Y') AS n FROM {RANKED} r",
               (18, 4, 6, 6), steps=_steps((GREEN, None), (ORANGE, 1), (RED, 3)), decimals=0,
               desc="Definition: how many of the N slowest medicines are temperature-controlled (cold_chain_flag = Y). Each ties up refrigerated capacity. Proposed target 0."),

    row_open("What sells fast (protect it) and what sells slowly (review it)?", 10),
    bars("Top N fast-moving medicines (units sold, selected period)",
         f"SELECT generic_name || ' (' || therapeutic_class || ')' AS medicine, units FROM {RANKED} r ORDER BY fast_rank, generic_name LIMIT $topn",
         (0, 11, 12, 9), "medicine", horizontal=True, colors={"units": NEUTRAL_BAR}, desc="Sorted high to low, bars start at zero."),
    bars("Bottom N slow-moving medicines (units sold, selected period)",
         f"SELECT generic_name || ' (' || therapeutic_class || ')' AS medicine, units FROM {RANKED} r ORDER BY slow_rank, generic_name LIMIT $topn",
         (12, 11, 12, 9), "medicine", horizontal=True, colors={"units": ORANGE}, desc="Sorted from the slowest. The accent colour marks the items to review."),

    row_open("What should we do about it?", 20),
    status_table("Slow-mover action list (bottom N)",
                 f"SELECT generic_name AS medicine, therapeutic_class AS class, units, ROUND(revenue::numeric) AS net_revenue, ROUND((100.0 * margin / NULLIF(revenue, 0))::numeric, 1) AS margin_pct, "
                 f"months_sold, cold AS cold_chain, CASE WHEN cold = 'Y' THEN 'Review (cold chain)' WHEN cold = 'Unknown' THEN 'Unknown flag' ELSE 'Review' END AS status "
                 f"FROM {RANKED} r ORDER BY slow_rank, generic_name LIMIT $topn",
                 (0, 21, 14, 9), desc="Review price, promotion or batch size. Cold-chain items tie up refrigerated capacity. Unknown flag = cold_chain_flag missing in the source data (shown as Unknown, not as N)."),
    table("Fastest and slowest medicine inside each disease category",
          f"WITH v AS (SELECT disease_category, generic_name, SUM(units_sold) AS u FROM {SALES} WHERE {FC} GROUP BY 1, 2), "
          f"r AS (SELECT *, RANK() OVER (PARTITION BY disease_category ORDER BY u DESC) AS fr, RANK() OVER (PARTITION BY disease_category ORDER BY u ASC) AS sr FROM v) "
          f"SELECT disease_category AS disease, MAX(generic_name) FILTER (WHERE fr = 1) AS fastest, MAX(u) FILTER (WHERE fr = 1) AS fastest_units, "
          f"MAX(generic_name) FILTER (WHERE sr = 1) AS slowest, MAX(u) FILTER (WHERE sr = 1) AS slowest_units, "
          f"ROUND((MAX(u) FILTER (WHERE fr = 1) / NULLIF(MAX(u) FILTER (WHERE sr = 1), 0))::numeric, 1) AS spread_x FROM r GROUP BY 1 ORDER BY 1",
          (14, 21, 10, 9), desc="spread_x = fastest units / slowest units within the disease category (the bigger, the more unbalanced)."),

    row_detail("Detail (one click away): therapeutic classes, quartiles, trend and full ranking", 30, [
        bars("Units sold by therapeutic class (top 12, selected period)",
             f"SELECT therapeutic_class AS class, SUM(units_sold) AS units FROM {SALES} WHERE {FC} GROUP BY 1 ORDER BY 2 DESC LIMIT 12",
             (0, 31, 12, 9), "class", horizontal=True, colors={"units": NEUTRAL_BAR}),
        bars("Share of units sold by medicine quartile (each quartile = same number of medicines)",
             f"WITH m AS (SELECT medicine_id, SUM(units_sold) AS u FROM {SALES} WHERE {FC} GROUP BY 1), "
             f"t AS (SELECT u, NTILE(4) OVER (ORDER BY u DESC) AS q FROM m) "
             f"SELECT CASE q WHEN 1 THEN '1 Fast quartile' WHEN 2 THEN '2 Medium-fast' WHEN 3 THEN '3 Medium-slow' ELSE '4 Slow quartile' END AS tier, "
             f"ROUND((100.0 * SUM(u) / SUM(SUM(u)) OVER ())::numeric, 1) AS share_of_units_pct FROM t GROUP BY q ORDER BY q",
             (12, 31, 12, 9), "tier", horizontal=True, unit="percent", colors={"share_of_units_pct": NEUTRAL_BAR}),
        timeseries("Monthly units: 3 fastest vs 3 slowest medicines",
                   f"WITH r AS {RANKED}, pick AS (SELECT medicine_id, generic_name FROM r WHERE fast_rank <= 3 OR slow_rank <= 3) "
                   f"SELECT a.month_start::timestamp AS time, p.generic_name AS metric, SUM(a.units_sold) AS units FROM {SALES} a JOIN pick p ON p.medicine_id = a.medicine_id "
                   f"WHERE {FC.replace('month_start', 'a.month_start').replace('disease_category', 'a.disease_category').replace('cold_chain_flag', 'a.cold_chain_flag')} GROUP BY 1, 2 ORDER BY 1",
                   (0, 40, 24, 9), unit="short"),
        table("All medicines ranked by units sold",
              f"SELECT fast_rank AS rank, generic_name AS medicine, therapeutic_class AS class, units, ROUND(revenue::numeric) AS net_revenue, "
              f"ROUND((100.0 * margin / NULLIF(revenue, 0))::numeric, 1) AS margin_pct, months_sold, cold AS cold_chain FROM {RANKED} r ORDER BY fast_rank, generic_name",
              (0, 49, 24, 10), cell_colors={"margin_pct": MARGIN_STEPS}),
    ]),
], "Top fast-moving vs slow-moving medicines by therapeutic class (BI problem 3 of Phase 1).", vars_c)

DASHBOARDS = [("5_bi_hospital_demand.json", hospital), ("6_bi_channel_revenue_margin.json", channel), ("7_bi_fast_slow_movers.json", movers)]

if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    for fname, dash in DASHBOARDS:
        (OUT / fname).write_text(json.dumps(dash, indent=1))
        print("wrote", fname, len(dash["panels"]), "top-level panels")
