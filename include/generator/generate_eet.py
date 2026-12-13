"""Data oversampling layer for Phase 3 (End-to-End Traceability, EET): IoT sensor stream (source file 07).

One refresh = one month of sensor readings (refresh 1 = Jan 2026, 2 = Feb 2026; the IoT history ends
2025-12-31). Unlike Phases 1-2 the month is NOT dropped into data/landing as one file: it is written to the
STREAM QUEUE data/stream/ in event-time order, and the micro-batch DAG p3_iot_microbatch (every minute)
ingests it in chunks of up to 4,000 readings, like a real MQTT -> gateway -> warehouse stream.

How the readings are produced (all learned from the 2023-2025 history):
  * Warehouse zones: the 24 zone loggers read every 3 hours. Each logger replays ITS OWN readings of the
    same calendar month one year earlier (Jan 2025 -> Jan 2026), so seasonality, door openings, shocks,
    excursion episodes and late arrivals keep their real frequency; temperature +-N(0, 0.15) C and
    humidity +-N(0, 0.5) %RH of noise, breach flags and severity recomputed with the documented rules.
  * Shipments: every shipment dispatched in the month that has no telemetry yet (history shipments of Jan
    2026 and the shipments created by the IER generator, files data/generated/03_*) gets a GPS logger
    "IOT-TRN-<shipment no.>" reading every 30 minutes from dispatch (00:00) for its transit hours
    (n = 2 x transit hours + 1, exactly as in the history). The readings replay a history shipment on the
    same lane (origin plant -> destination warehouse), temperature class (2-8 C / 15-25 C), transport mode
    and transit hours, so the
    GPS track, temperature profile and shock events are realistic.
  * IDs continue the history: SensorReadingID IOTR-<10 digits>, per-device EventSequenceNumber;
    IngestionTimestamp = event time + the template reading's DataLatencySeconds (LateArrival > 300 s).
Fixed seed per refresh -> reproducible.
"""
import re
from datetime import date, timedelta

import numpy as np
import pandas as pd

from common.config import DATA_DIR, GENERATED, RAW
from generator.generate import plan

FILE = "07_iot_streaming_data"
STREAM_DIR = DATA_DIR / "stream"
NA = dict(dtype=str, keep_default_na=False, na_values=[""])
SHOCK_WARNING, SHOCK_CRITICAL = 2.5, 3.5          # g; history: Normal max 2.498 g, Critical mean 4.0 g


def _history_iot(below_refresh):
    frames = [pd.read_csv(RAW / f"{FILE}.csv", **NA)]
    for f in sorted(GENERATED.glob(f"{FILE}_refresh*.csv")):
        if int(re.search(r"_refresh(\d+)_", f.name).group(1)) < below_refresh:
            frames.append(pd.read_csv(f, **NA))
    return pd.concat(frames, ignore_index=True)


def _deliveries():
    """Raw shipments + every IER-generated shipment (needs the IER refresh of the same month first)."""
    frames = [pd.read_csv(RAW / "03_manufacturer_delivery_data.csv", **NA)]
    frames += [pd.read_csv(f, **NA) for f in sorted(GENERATED.glob("03_manufacturer_delivery_data_refresh*.csv"))]
    return pd.concat(frames, ignore_index=True)


def _flags(df):
    """Recompute breach flags and alert severity with the rules found in the history."""
    t = pd.to_numeric(df.TemperatureC)
    h = pd.to_numeric(df.RelativeHumidityPct)
    lo, hi = pd.to_numeric(df.StorageMinTempC), pd.to_numeric(df.StorageMaxTempC)
    mh = pd.to_numeric(df.MaxHumidityPct)
    shock = pd.to_numeric(df.ShockG)
    tb = (t < lo) | (t > hi)
    hb = h > mh
    sb = shock >= SHOCK_WARNING
    df["TemperatureBreachFlag"] = np.where(tb, "Y", "N")
    df["HumidityBreachFlag"] = np.where(hb, "Y", "N")
    df["ThresholdBreachFlag"] = np.where(tb | hb | sb, "Y", "N")
    # history rule (100% match): Critical = >= 3.0 C ABOVE the maximum or shock >= 3.5 g; too cold is a Warning
    critical = (t - hi >= 3.0) | (shock >= SHOCK_CRITICAL)
    df["AlertSeverity"] = np.where(critical, "Critical", np.where(tb | hb | sb, "Warning", "Normal"))
    return df


def generate_iot(refresh_no):
    p = plan(refresh_no)
    ms, me = date.fromisoformat(p["month_start"]), date.fromisoformat(p["month_end"])
    rng = np.random.default_rng(p["seed"] + 700)
    hist = _history_iot(refresh_no)
    cols = list(hist.columns)
    hist["ts"] = pd.to_datetime(hist.EventTimestampUTC, utc=True)

    # ---------------------------------------------------------------- warehouse-zone loggers
    t_start = pd.Timestamp(ms, tz="UTC") - pd.DateOffset(years=1)
    t_end = pd.Timestamp(me, tz="UTC") - pd.DateOffset(years=1) + pd.Timedelta(days=1)
    shift = pd.Timestamp(ms, tz="UTC") - t_start
    zone_t = hist[(hist.AssetType == "WarehouseZone") & (hist.ts >= t_start) & (hist.ts < t_end)].copy()
    last_seq = hist.groupby("DeviceID").EventSequenceNumber.apply(lambda s: pd.to_numeric(s).max()).to_dict()
    zone = zone_t.sort_values(["DeviceID", "ts"]).copy()
    zone["ts"] = zone.ts + shift
    zone["TemperatureC"] = (pd.to_numeric(zone.TemperatureC) + rng.normal(0, 0.15, len(zone))).round(2)
    zone["RelativeHumidityPct"] = (pd.to_numeric(zone.RelativeHumidityPct) + rng.normal(0, 0.5, len(zone))).clip(5, 99).round(2)
    zone["EventSequenceNumber"] = zone.groupby("DeviceID").cumcount() + 1 + zone.DeviceID.map(last_seq).astype(int)

    # ---------------------------------------------------------------- in-transit loggers
    dlv = _deliveries()
    ship = dlv.sort_values("ShipmentLineNumber").groupby("ShipmentID").first().reset_index()
    ship["disp"] = pd.to_datetime(ship.DispatchDate, utc=True)
    covered = set(hist.ShipmentID.dropna())
    todo = ship[ship.disp.between(pd.Timestamp(ms, tz="UTC"), pd.Timestamp(me, tz="UTC")) & ~ship.ShipmentID.isin(covered)]
    tele = hist[hist.AssetType == "Shipment"]
    templ_info = ship[ship.ShipmentID.isin(covered)][["ShipmentID", "OriginPlantID", "DestinationWarehouseID",
                                                       "TransportMode", "TransitHours", "ColdChainRequiredFlag"]]
    new_ship = []
    for _, s in todo.sort_values(["disp", "ShipmentID"]).iterrows():
        # same temperature class (a 2-8 C trip must replay a 2-8 C logger), transport mode and transit time
        cand = templ_info[(templ_info.ColdChainRequiredFlag == s.ColdChainRequiredFlag)
                          & (templ_info.TransportMode == s.TransportMode) & (templ_info.TransitHours == s.TransitHours)]
        if not len(cand):
            cand = templ_info[(templ_info.ColdChainRequiredFlag == s.ColdChainRequiredFlag)
                              & (templ_info.TransitHours == s.TransitHours)]
        lane = cand[(cand.OriginPlantID == s.OriginPlantID) & (cand.DestinationWarehouseID == s.DestinationWarehouseID)]
        pool = lane if len(lane) else cand
        if not len(pool):
            continue                                   # no comparable trip in history: left uncovered (coverage KPI)
        tid = pool.ShipmentID.iloc[int(rng.integers(0, len(pool)))]
        tr = tele[tele.ShipmentID == tid].sort_values("ts").copy()
        tr["ts"] = s.disp + (tr.ts - tr.ts.min())
        tr["TemperatureC"] = (pd.to_numeric(tr.TemperatureC) + rng.normal(0, 0.15, len(tr))).round(2)
        tr["RelativeHumidityPct"] = (pd.to_numeric(tr.RelativeHumidityPct) + rng.normal(0, 0.5, len(tr))).clip(5, 99).round(2)
        tr["ShipmentID"], tr["SSCC18"] = s.ShipmentID, s.SSCC18
        tr["DeviceID"] = "IOT-TRN-" + s.ShipmentID[-7:]
        tr["EventSequenceNumber"] = np.arange(1, len(tr) + 1)
        new_ship.append(tr)

    out = pd.concat([zone] + new_ship, ignore_index=True).sort_values(["ts", "DeviceID"]).reset_index(drop=True)
    lat = pd.to_numeric(out.DataLatencySeconds)
    out["EventTimestampUTC"] = out.ts.dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    out["IngestionTimestampUTC"] = (out.ts + pd.to_timedelta(lat, unit="s")).dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    out["LateArrivalFlag"] = np.where(lat > 300, "Y", "N")
    out = _flags(out)
    first_id = int(hist.SensorReadingID.str[-10:].astype(np.int64).max()) + 1
    out["SensorReadingID"] = [f"IOTR-{i:010d}" for i in range(first_id, first_id + len(out))]
    out = out[cols]

    name = f"{FILE}_refresh{refresh_no}_{ms.strftime('%Y-%m')}"
    GENERATED.mkdir(parents=True, exist_ok=True)
    STREAM_DIR.mkdir(parents=True, exist_ok=True)
    out.to_csv(GENERATED / f"{name}.csv", index=False)            # generator memory (history for later refreshes)
    tmp = STREAM_DIR / f"{name}.csv.part"
    out.to_csv(tmp, index=False)
    tmp.replace(STREAM_DIR / f"{name}.csv")                        # appears atomically in the stream queue
    z = out[out.AssetType == "WarehouseZone"]
    s = out[out.AssetType == "Shipment"]
    return {"file": f"{name}.csv", "domain": "iot", "rows": len(out), "period_start": p["month_start"],
            "period_end": p["month_end"],
            "details": {"zone_readings": len(z), "zone_devices": int(z.DeviceID.nunique()),
                        "shipment_readings": len(s), "shipments_with_logger": int(s.ShipmentID.nunique()),
                        "shipments_dispatched_without_template": int(len(todo) - len(new_ship)),
                        "temperature_breaches": int((out.TemperatureBreachFlag == "Y").sum()),
                        "humidity_breaches": int((out.HumidityBreachFlag == "Y").sum()),
                        "critical_alerts": int((out.AlertSeverity == "Critical").sum()),
                        "late_arrivals": int((out.LateArrivalFlag == "Y").sum()),
                        "template_month": t_start.strftime("%Y-%m")}}
