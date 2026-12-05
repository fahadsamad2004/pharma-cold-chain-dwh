"""Data oversampling layer for Phase 2 (Inventory, Expiry & Replenishment).

Synthesises ONE MONTH of new records for the three IER sources and drops them into
data/landing/ as .xlsx so the file-watcher ingests them like any other file:

  02 manufacturing : new production batches released in the month
  03 delivery      : the shipment lines that move those batches from plant to warehouse
  04 warehouse     : one daily snapshot per active warehouse lot for every day of the month

Refresh numbering is the same as Phase 1 (1 = Jan 2026, 2 = Feb 2026, ...). The IER history ends on
2025-12-31, so IER refresh 1 continues it without a gap.

Why these volumes:
  * 02: number of batches released per month = average of the last 12 months of history (about 16),
        templates are recent batches (shifted in time, quantities +-5%).
  * 03: every batch is shipped in full, split over 1-3 warehouse lines exactly like its template batch
        (history: shipped quantity = released quantity for 100% of batches).
  * 04: a full daily simulation of every lot that is in stock on the last history day plus every lot
        that arrives in the month (including 35 history deliveries of Jan 2026 that have no lot yet).
        That gives about 100-130 lots x 28-31 days = 3,000-4,000 rows per month, the same density as
        the history (avg 104 lots per day).

Simulation rules (all learned from the 2023-2025 history):
  * demand per warehouse x medicine per day = mean daily shipped packs of that pair (last 120 days of
    history) x lognormal noise; picked from lots in FEFO order (earliest expiry first);
  * with the warehouse's own historical probability (about 3.5%) the pick takes a later-expiring lot
    first -> FEFOComplianceFlag = 'N' on that lot-day;
  * arrival day: received = delivery received qty, about 0.15% damaged at put-away, 2 days quarantine;
  * reserved = 5-12% of closing stock, available = closing - reserved;
  * DaysToExpiry <= 180 -> 'Near expiry'; DaysToExpiry <= 0 -> whole lot 'Expired'; closing = 0 ->
    'Depleted' with StockoutFlag = 'Y' (the lot then leaves the snapshot);
  * cycle counts on about 3.5% of lot-days with a variance of -3..+2 packs.
Fixed seed per refresh -> reproducible.
"""
import calendar
import re
from datetime import date, timedelta

import numpy as np
import pandas as pd

import os

from common.config import GENERATED, LANDING, RAW, TMP
from generator.generate import plan  # same refresh -> month mapping as Phase 1

FILES = {"manufacturing": "02_manufacturing_data", "delivery": "03_manufacturer_delivery_data",
         "warehouse": "04_warehouse_data"}
NA = dict(dtype=str, keep_default_na=False, na_values=[""])


# --------------------------------------------------------------------------- helpers
def _out_name(key, refresh_no, ms):
    return f"{FILES[key]}_refresh{refresh_no}_{ms.strftime('%Y-%m')}"


def _history(key, below_refresh):
    """Raw history + every earlier generated refresh of this source, as strings."""
    frames = [pd.read_csv(RAW / f"{FILES[key]}.csv", **NA)]
    for f in sorted(GENERATED.glob(f"{FILES[key]}_refresh*.csv")):
        if int(re.search(r"_refresh(\d+)_", f.name).group(1)) < below_refresh:
            frames.append(pd.read_csv(f, **NA))
    return pd.concat(frames, ignore_index=True)


def _num(s):
    return pd.to_numeric(s, errors="coerce")


def _shift(s, days):
    d = pd.to_datetime(s, errors="coerce")
    return (d + pd.to_timedelta(days, unit="D")).dt.strftime("%Y-%m-%d").where(d.notna(), None)


def _sscc_check_digit(body17):
    total = sum(int(c) * (3 if i % 2 == 0 else 1) for i, c in enumerate(reversed(body17)))
    return str((10 - total % 10) % 10)


def _write(df, key, refresh_no, ms):
    """CSV copy (generator memory) + .xlsx into landing via atomic rename (watcher never sees a half file)."""
    for d in (GENERATED, TMP, LANDING):
        d.mkdir(parents=True, exist_ok=True)
    name = _out_name(key, refresh_no, ms)
    df.to_csv(GENERATED / f"{name}.csv", index=False)
    tmp = TMP / f"{name}.xlsx.part"
    df.to_excel(tmp, index=False, engine="xlsxwriter")
    os.replace(tmp, LANDING / f"{name}.xlsx")
    return LANDING / f"{name}.xlsx", name


# --------------------------------------------------------------------------- 02 + 03
def generate_manufacturing_and_delivery(refresh_no):
    p = plan(refresh_no)
    ms, me = date.fromisoformat(p["month_start"]), date.fromisoformat(p["month_end"])
    rng = np.random.default_rng(p["seed"] + 300)
    mfg, dlv = _history("manufacturing", refresh_no), _history("delivery", refresh_no)
    cols_m, cols_d = list(mfg.columns), list(dlv.columns)

    rel = pd.to_datetime(mfg.BatchReleaseDate)
    last12 = mfg[(rel >= pd.Timestamp(ms) - pd.DateOffset(months=12)) & (rel < pd.Timestamp(ms))]
    n_batches = max(1, int(round(len(last12) / 12 * rng.normal(1.0, 0.08))))
    templates = last12[last12.BatchStatus == "Released"]
    templates = templates[templates.ManufacturingOrderID.isin(dlv.ManufacturingOrderID)]
    pick = templates.iloc[rng.choice(len(templates), n_batches, replace=len(templates) < n_batches)]

    days_in_month = calendar.monthrange(ms.year, ms.month)[1]
    new_rel = sorted(ms + timedelta(days=int(d)) for d in rng.integers(0, days_in_month - 3, n_batches))
    mo_seq = int(mfg.ManufacturingOrderID.str[-5:].astype(int).max())
    pb_seq = int(mfg.ProductionBatchID.str[-6:].astype(int).max())
    shp_seq = int(dlv.ShipmentID.str[-7:].astype(int).max())
    seal_seq = int(dlv.SealNumber.str[-8:].astype(int).max())
    sscc_serial = int(dlv.SSCC18.str.zfill(18).str[:17].astype(np.int64).max())

    date_cols_m = ["OrderDate", "PlannedStartDate", "PlannedCompletionDate", "ActualStartDate",
                   "ActualCompletionDate", "QualitySampleDate", "BatchReleaseDate", "ExpiryDate"]
    date_cols_d = ["DispatchDate", "PromisedDeliveryDate", "ActualDeliveryDate"]
    new_m, new_d = [], []
    for i, (_, t) in enumerate(pick.iterrows()):
        delta = (pd.Timestamp(new_rel[i]) - pd.Timestamp(t.BatchReleaseDate)).days
        row = t.copy()
        for c in date_cols_m:
            row[c] = _shift(pd.Series([t[c]]), delta).iloc[0]
        row["RecordCreatedTimestampUTC"] = (pd.Timestamp(row.BatchReleaseDate) + pd.Timedelta(days=1, hours=6)) \
            .strftime("%Y-%m-%dT%H:%M:%SZ")
        f = rng.normal(1.0, 0.05)
        planned = _num(t.PlannedQuantityPacks)
        actual = int(round(_num(t.ActualQuantityPacks) * f))
        rejected = int(round(actual * (1 - _num(t.YieldPct) / 100) * rng.normal(1, 0.1)))
        released = actual - max(0, rejected)
        cost_f = actual / _num(t.ActualQuantityPacks)
        row["ActualQuantityPacks"], row["RejectedQuantityPacks"] = str(actual), str(max(0, rejected))
        row["ReleasedQuantityPacks"] = str(released)
        row["YieldPct"] = f"{100 * released / actual:.2f}"
        money = {}
        for c in ["LaborCostUSD", "MaterialCostUSD", "OverheadCostUSD"]:
            money[c] = round(float(_num(t[c]) * cost_f), 2)
            row[c] = f"{money[c]:.2f}"
        total = round(sum(money.values()), 2)
        row["TotalManufacturingCostUSD"] = f"{total:.2f}"
        row["CostPerReleasedPackUSD"] = f"{total / released:.4f}"
        row["PlannedQuantityPacks"] = str(int(planned))
        mo_seq, pb_seq = mo_seq + 1, pb_seq + 1
        yy = str(new_rel[i].year)
        row["ManufacturingOrderID"] = f"MO-{yy}-{mo_seq:05d}"
        row["ProductionBatchID"] = f"B{yy[2:]}-{t.PlantID}-{pb_seq:06d}"
        new_m.append(row)

        # shipment lines of the template batch, split in the same proportions
        tl = dlv[dlv.ManufacturingOrderID == t.ManufacturingOrderID].sort_values("ShipmentLineNumber")
        share = _num(tl.ShippedQuantityPacks) / _num(tl.ShippedQuantityPacks).sum()
        qty = np.floor(share.values * released).astype(int)
        qty[-1] += released - qty.sum()
        for (_, l), q in zip(tl.iterrows(), qty):
            shp_seq += 1                                     # one shipment per destination warehouse
            nl = l.copy()
            for c in date_cols_d:
                nl[c] = _shift(pd.Series([l[c]]), delta).iloc[0]
            tq = max(float(_num(l.ShippedQuantityPacks)), 1.0)      # keep the template's damage/short pattern
            damaged = int(round(float(_num(l.DamagedQuantityPacks)) / tq * q))
            short = int(round(float(_num(l.ShortQuantityPacks)) / tq * q))
            nl["ShipmentID"], nl["ShipmentLineNumber"] = f"MFG-SHP-{shp_seq:07d}", "1"
            nl["ManufacturingOrderID"], nl["ProductionBatchID"] = row.ManufacturingOrderID, row.ProductionBatchID
            nl["ShippedQuantityPacks"], nl["DamagedQuantityPacks"] = str(q), str(damaged)
            nl["ShortQuantityPacks"] = str(short)
            nl["ReceivedQuantityPacks"] = str(q - damaged - short)
            nl["InFullDeliveryFlag"] = "Y" if damaged + short == 0 else "N"
            nl["OTIFFlag"] = "Y" if (nl.OnTimeDeliveryFlag == "Y" and nl.InFullDeliveryFlag == "Y") else "N"
            fc = round(float(_num(l.FreightCostPerPackUSD)) * q * rng.normal(1, 0.03), 2)
            nl["FreightCostUSD"], nl["FreightCostPerPackUSD"] = f"{fc:.2f}", f"{fc / max(q, 1):.4f}"
            sscc_serial += 1
            body = str(sscc_serial).zfill(17)
            nl["SSCC18"] = body + _sscc_check_digit(body)
            seal_seq += 1
            nl["SealNumber"] = f"SEAL-{seal_seq:08d}"
            new_d.append(nl)

    out_m = pd.DataFrame(new_m)[cols_m].reset_index(drop=True)
    out_d = pd.DataFrame(new_d)[cols_d].reset_index(drop=True)
    pm, _ = _write(out_m, "manufacturing", refresh_no, ms)
    pdl, _ = _write(out_d, "delivery", refresh_no, ms)
    arrive = pd.to_datetime(out_d.ActualDeliveryDate)
    return [
        {"file": pm.name, "domain": "manufacturing", "rows": len(out_m), "period_start": p["month_start"],
         "period_end": p["month_end"],
         "details": {"batches": len(out_m), "released_packs": int(_num(out_m.ReleasedQuantityPacks).sum()),
                     "avg_batches_per_month_last_12m": round(len(last12) / 12, 1),
                     "medicines": int(out_m.MedicineID.nunique())}},
        {"file": pdl.name, "domain": "delivery", "rows": len(out_d), "period_start": p["month_start"],
         "period_end": p["month_end"],
         "details": {"shipment_lines": len(out_d), "shipments": int(out_d.ShipmentID.nunique()),
                     "arriving_this_month": int((arrive <= pd.Timestamp(me)).sum()),
                     "arriving_next_month": int((arrive > pd.Timestamp(me)).sum()),
                     "otif_pct": round(100 * float((out_d.OTIFFlag == "Y").mean()), 1)}}]


# --------------------------------------------------------------------------- 04
def generate_warehouse(refresh_no):
    p = plan(refresh_no)
    ms, me = date.fromisoformat(p["month_start"]), date.fromisoformat(p["month_end"])
    rng = np.random.default_rng(p["seed"] + 400)
    wh = _history("warehouse", refresh_no)
    cols = list(wh.columns)
    dlv = _history("delivery", refresh_no + 1)          # includes THIS refresh's deliveries
    for c in ["ClosingQuantityPacks", "ShippedQuantityPacks", "DaysToExpiry"]:
        wh[c] = _num(wh[c])
    wh["d"] = pd.to_datetime(wh.SnapshotDate)
    day0 = pd.Timestamp(ms) - pd.Timedelta(days=1)

    # ---- learned parameters
    recent = wh[wh.d > day0 - pd.Timedelta(days=120)]
    pair_daily = recent.groupby(["WarehouseID", "MedicineID", "d"]).ShippedQuantityPacks.sum() \
        .groupby(level=[0, 1]).mean()                       # mean packs/day on days with stock
    shipping = wh[wh.ShippedQuantityPacks > 0]
    non_fefo = (shipping.FEFOComplianceFlag == "N").groupby(shipping.WarehouseID).mean().to_dict()
    zones = wh.groupby(["WarehouseID", "StorageCondition"]).StorageZoneID.unique().to_dict()
    wh_info = wh.groupby("WarehouseID")[["WarehouseGLN", "WarehouseName", "WarehouseTotalCapacityPacks"]] \
        .last().to_dict("index")
    cond_by_med = wh.groupby("MedicineID").StorageCondition.agg(lambda s: s.mode().iat[0]).to_dict()

    # ---- opening state: lots in stock on the last history day
    last = wh.sort_values("d").groupby("WarehouseLotID").tail(1)
    alive = last[(last.d == day0) & (last.ClosingQuantityPacks > 0) & (last.InventoryStatus != "Expired")]
    lots = {}
    for _, r in alive.iterrows():
        lots[r.WarehouseLotID] = dict(base=r.to_dict(), closing=int(r.ClosingQuantityPacks), arrival=None,
                                      expiry=pd.Timestamp(r.BatchExpiryDate), quarantine_days=0)

    # ---- arrivals in the month: delivery lines whose lot does not exist yet
    known = set(zip(wh.InboundShipmentID, wh.InboundShipmentLineNumber))
    arr = dlv[pd.to_datetime(dlv.ActualDeliveryDate).between(pd.Timestamp(ms), pd.Timestamp(me))]
    arr = arr[[(s, l) not in known for s, l in zip(arr.ShipmentID, arr.ShipmentLineNumber)]]
    mfg = _history("manufacturing", refresh_no + 1).set_index("ProductionBatchID")
    lot_seq = int(wh.WarehouseLotID.str[-7:].astype(int).max())
    for _, a in arr.sort_values(["ActualDeliveryDate", "ShipmentID"]).iterrows():
        lot_seq += 1
        w_id = a.DestinationWarehouseID
        cond = cond_by_med.get(a.MedicineID, "2-8 C" if a.ColdChainRequiredFlag == "Y" else "15-25 C")
        zl = zones.get((w_id, cond))
        if zl is None or len(zl) == 0:
            zl = zones.get((w_id, "15-25 C"))
        received = int(_num(a.ReceivedQuantityPacks))
        lots[f"WHLOT-{lot_seq:07d}"] = dict(
            closing=0, arrival=pd.Timestamp(a.ActualDeliveryDate), received=received, quarantine_days=2,
            expiry=pd.Timestamp(mfg.loc[a.ProductionBatchID, "ExpiryDate"]) if a.ProductionBatchID in mfg.index
            else pd.Timestamp(a.ActualDeliveryDate) + pd.DateOffset(months=24),
            base={"WarehouseLotID": f"WHLOT-{lot_seq:07d}", "InboundShipmentID": a.ShipmentID,
                  "InboundShipmentLineNumber": a.ShipmentLineNumber, "ProductionBatchID": a.ProductionBatchID,
                  "MedicineID": a.MedicineID, "GTIN14": a.GTIN14, "WarehouseID": w_id,
                  "StorageZoneID": str(rng.choice(zl)), "StorageCondition": cond,
                  "AllocatedBinCapacityPacks": str(int(np.ceil(received * rng.uniform(1.1, 1.2) / 100) * 100))})

    snap_seq = int(wh.InventorySnapshotID.str[-9:].astype(int).max())
    rows, fefo_stats = [], {}
    for day in pd.date_range(ms, me):
        active = {k: v for k, v in lots.items() if (v["arrival"] is None or v["arrival"] <= day) and not v.get("done")}
        # FEFO picking per warehouse x medicine
        by_pair = {}
        for k, v in active.items():
            by_pair.setdefault((v["base"]["WarehouseID"], v["base"]["MedicineID"]), []).append(k)
        shipped_today = {}
        for (w_id, med), ks in by_pair.items():
            mean = float(pair_daily.get((w_id, med), np.nan))
            if np.isnan(mean):
                mean = float(pair_daily.xs(med, level=1).mean()) if med in pair_daily.index.get_level_values(1) else 60.0
            demand = int(round(mean * rng.lognormal(0, 0.35)))
            pickable = sorted([k for k in ks if lots[k]["quarantine_days"] == 0 and lots[k]["closing"] > 0
                               and (lots[k]["expiry"] - day).days > 0], key=lambda k: lots[k]["expiry"])
            # history: ~3.6% of shipping lot-days are non-FEFO (warehouse-specific rate). Only a pair with
            # more than one pickable lot can break FEFO, so breaks are drawn only while the month's running
            # rate is below the warehouse's historical rate -> the monthly rate stays realistic.
            stats = fefo_stats.setdefault(w_id, [0, 0])
            below = stats[0] < non_fefo.get(w_id, 0.035) * max(stats[1], 1)
            fefo_break = len(pickable) > 1 and below and rng.random() < 0.5
            if fefo_break:                                   # a later-expiring lot is picked first
                j = int(rng.integers(1, len(pickable)))
                pickable = [pickable[j]] + pickable[:j] + pickable[j + 1:]
            for idx, k in enumerate(pickable):
                if demand <= 0:
                    break
                q = min(demand, lots[k]["closing"])
                shipped_today[k] = (q, "N" if (fefo_break and idx == 0) else "Y")
                stats[1] += 1
                stats[0] += int(fefo_break and idx == 0)
                demand -= q

        for k, v in active.items():
            b = v["base"]
            snap_seq += 1
            dte = (v["expiry"] - day).days
            opening, received, damaged, expired = v["closing"], 0, 0, 0
            activity, status = "Pick and dispatch", "Available"
            dock = None
            if v["arrival"] is not None and v["arrival"] == day:
                received = v["received"]
                damaged = int(round(received * max(0.0, rng.normal(0.0015, 0.0009))))
                dock, activity = round(float(np.clip(rng.normal(8.6, 2.1), 5, 15)), 1), "Receive and putaway"
            shipped, fefo = shipped_today.get(k, (0, "Y"))
            if received == 0 and rng.random() < 0.003 and opening > shipped:
                damaged = 1
            closing = opening + received - damaged - shipped
            if dte <= 0:                                     # expired: whole remaining lot written off
                expired, closing, shipped = closing, 0, 0
                status, activity = "Expired", "Expiry disposal pending"
            quarantined = 0
            if v["quarantine_days"] > 0 and status != "Expired":
                status, quarantined = "Quarantined", closing
                if received == 0:
                    activity = "Storage monitoring"
                v["quarantine_days"] -= 1
            elif status != "Expired":
                status = "Near expiry" if dte <= 180 else "Available"
            cc = "Y" if rng.random() < 0.035 and status not in ("Expired",) else "N"
            if cc == "Y" and shipped == 0 and received == 0:
                activity = "Cycle count"
            variance = int(rng.integers(-3, 3)) if cc == "Y" else 0
            stockout = "N"
            if closing <= 0 and status != "Expired":
                status, stockout, closing = "Depleted", "Y", 0
            reserved = 0 if status in ("Quarantined", "Depleted", "Expired") else int(round(closing * rng.uniform(0.05, 0.12)))
            available = 0 if status in ("Quarantined", "Depleted", "Expired") else closing - reserved
            picked = int(round(shipped * rng.uniform(0.95, 1.0))) if shipped else 0
            info = wh_info[b["WarehouseID"]]
            rows.append({
                "InventorySnapshotID": f"INV-{snap_seq:09d}", "SnapshotDate": day.strftime("%Y-%m-%d"),
                "WarehouseLotID": b["WarehouseLotID"], "InboundShipmentID": b["InboundShipmentID"],
                "InboundShipmentLineNumber": b["InboundShipmentLineNumber"], "ProductionBatchID": b["ProductionBatchID"],
                "MedicineID": b["MedicineID"], "GTIN14": b["GTIN14"], "WarehouseID": b["WarehouseID"],
                "WarehouseGLN": info["WarehouseGLN"], "WarehouseName": info["WarehouseName"],
                "StorageZoneID": b["StorageZoneID"], "StorageCondition": b["StorageCondition"],
                "BatchExpiryDate": v["expiry"].strftime("%Y-%m-%d"), "DaysToExpiry": dte, "InventoryStatus": status,
                "OpeningQuantityPacks": opening, "ReceivedQuantityPacks": received,
                "PutawayQuantityPacks": received - damaged if received else 0,
                "QuarantineQuantityPacks": quarantined, "AvailableQuantityPacks": available,
                "ReservedQuantityPacks": reserved, "PickedQuantityPacks": picked, "ShippedQuantityPacks": shipped,
                "TransferInQuantityPacks": 0, "TransferOutQuantityPacks": 0, "DamagedQuantityPacks": damaged,
                "ExpiredQuantityPacks": expired, "AdjustmentQuantityPacks": 0, "ClosingQuantityPacks": closing,
                "StockoutFlag": stockout, "NearExpiryFlag": "Y" if 0 < dte <= 180 else "N",
                "FEFOComplianceFlag": fefo, "CycleCountPerformedFlag": cc, "CycleCountVariancePacks": variance,
                "DockToStockHours": dock,
                "OrderPickingAccuracyPct": round(float(np.clip(rng.normal(98.75, 0.72), 97.5, 100)), 2) if shipped else None,
                "AllocatedBinCapacityPacks": b["AllocatedBinCapacityPacks"],
                "WarehouseTotalCapacityPacks": info["WarehouseTotalCapacityPacks"],
                "WarehouseActivityStatus": activity, "SourceSystem": "WMS_DAILY_SNAPSHOT"})
            v["closing"] = closing
            if status in ("Depleted", "Expired"):
                v["done"] = True

    out = pd.DataFrame(rows)[cols]
    path, _ = _write(out, "warehouse", refresh_no, ms)
    ship = out[out.ShippedQuantityPacks > 0]
    return {"file": path.name, "domain": "warehouse", "rows": len(out), "period_start": p["month_start"],
            "period_end": p["month_end"],
            "details": {"lots_carried_over": len(alive), "new_lots": len(arr), "days": (me - ms).days + 1,
                        "avg_lots_per_day": round(len(out) / ((me - ms).days + 1), 1),
                        "shipped_packs": int(out.ShippedQuantityPacks.sum()),
                        "expired_packs": int(out.ExpiredQuantityPacks.sum()),
                        "lots_depleted": int((out.StockoutFlag == "Y").sum()),
                        "fefo_compliance_pct": round(100 * float((ship.FEFOComplianceFlag == "Y").mean()), 2)
                        if len(ship) else None}}
