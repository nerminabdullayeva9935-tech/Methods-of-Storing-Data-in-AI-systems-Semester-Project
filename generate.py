"""Synthetic raw IoT data generator (with deliberately injected data-quality defects).

The generator is fully seeded, therefore every experiment is reproducible.
Real building-sensor data would contain the same kinds of problems (mixed time formats,
unit/label inconsistencies, sensor sentinel values, duplicated transmissions, gaps), so a
synthetic set with *documented* defect rates is a suitable stand-in for sensitive real data.
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from .schema import BUILDINGS, SENSOR_SPECS, TS_FMT

BASE = {"temperature": 21.0, "humidity": 45.0, "co2": 650.0, "pressure": 1013.0, "vibration": 4.0}
AMP = {"temperature": 2.5, "humidity": 8.0, "co2": 150.0, "pressure": 4.0, "vibration": 1.0}
SD = {"temperature": 0.6, "humidity": 2.0, "co2": 25.0, "pressure": 1.2, "vibration": 0.5}

DEFECT_RATES = {
    "sensor_type_variant": 0.08, "device_id_dirty": 0.02, "building_variant": 0.03,
    "unit_variant": 0.05, "fahrenheit": 0.06, "missing_value": 0.015,
    "missing_battery": 0.025, "missing_device": 0.003, "sentinel_value": 0.006,
    "bad_timestamp": 0.004, "exact_duplicates": 0.012, "key_duplicates": 0.008,
}


def generate_raw(path, n_records=100_000, seed=42, start="2026-06-01", days=90,
                 n_devices=120, first_id=1, defects=True) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    types = list(SENSOR_SPECS)
    dev_ids = [f"DEV-{i:03d}" for i in range(1, n_devices + 1)]
    dev_type = np.array([types[i % len(types)] for i in range(n_devices)])
    dev_bld = rng.choice(BUILDINGS, n_devices)
    dev_floor = rng.integers(1, 6, n_devices)
    dev_rate = rng.uniform(0.2, 1.1, n_devices)          # battery drain %/day

    n = int(n_records * 1.02)                              # oversample, de-dup keys below
    d = rng.integers(0, n_devices, n)
    secs = np.sort(rng.integers(0, days * 86400, n))
    ts = pd.Timestamp(start) + pd.to_timedelta(secs, unit="s")
    df = pd.DataFrame({"d": d, "ts": ts})
    df = df.drop_duplicates(["d", "ts"]).head(n_records).reset_index(drop=True)
    n = len(df)
    d = df["d"].to_numpy()
    stype = dev_type[d]
    hour = df["ts"].dt.hour.to_numpy() + df["ts"].dt.minute.to_numpy() / 60
    base = np.array([BASE[t] for t in stype])
    amp = np.array([AMP[t] for t in stype])
    sd = np.array([SD[t] for t in stype])
    lo = np.array([SENSOR_SPECS[t]["lo"] for t in stype])
    hi = np.array([SENSOR_SPECS[t]["hi"] for t in stype])
    val = base + amp * np.sin(2 * np.pi * (hour - 6) / 24) + rng.normal(0, 1, n) * sd
    anomaly = rng.random(n) < 0.015
    sign = rng.choice([-1, 1], n)
    val = np.where(anomaly, val + sign * rng.uniform(6, 10, n) * sd, val)
    val = np.clip(val, lo + 0.5, hi - 0.5).round(3)
    elapsed = (df["ts"] - pd.Timestamp(start)).dt.total_seconds().to_numpy() / 86400
    batt = np.clip(100 - dev_rate[d] * elapsed + rng.normal(0, 0.4, n), 0.5, 100).round(1)
    status = np.where(batt < 5, "FAULT", np.where((batt < 15) | anomaly, "WARN", "OK"))
    unit = np.array([SENSOR_SPECS[t]["unit"] for t in stype], dtype=object)

    out = pd.DataFrame({
        "reading_id": np.arange(first_id, first_id + n), "device_id": np.array(dev_ids)[d],
        "sensor_type": stype.astype(object), "building": dev_bld[d].astype(object),
        "floor": dev_floor[d], "timestamp": df["ts"].dt.strftime(TS_FMT),
        "value": val, "unit": unit, "battery_pct": batt, "status": status,
        "is_anomaly": anomaly.astype(int),
    })
    if defects:
        out = _inject_defects(out, rng)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(path, index=False)
    return out


def _pick(rng, n, rate):
    return rng.random(n) < rate


def _inject_defects(df: pd.DataFrame, rng) -> pd.DataFrame:
    R = DEFECT_RATES
    n = len(df)
    df = df.astype(object).copy()
    # label variants ------------------------------------------------------------------
    m = _pick(rng, n, R["sensor_type_variant"])
    variants = {"temperature": ["Temperature", "TEMP", " temp "], "humidity": ["Humidity", "HUM"],
                "co2": ["CO2", "Co2 "], "pressure": ["Pressure", "PRESS"],
                "vibration": ["Vibration", "VIB"]}
    df.loc[m, "sensor_type"] = [rng.choice(variants[t]) for t in df.loc[m, "sensor_type"]]
    m = _pick(rng, n, R["device_id_dirty"])
    df.loc[m, "device_id"] = [rng.choice([" " + s, s.lower(), s + " "]) for s in df.loc[m, "device_id"]]
    m = _pick(rng, n, R["building_variant"])
    df.loc[m, "building"] = [rng.choice([b.lower(), f"Building {b}", f" {b}"]) for b in df.loc[m, "building"]]
    m = _pick(rng, n, R["unit_variant"]) & (df["sensor_type"].astype(str).str.strip().str.lower().isin(
        ["temperature", "temp"]))
    df.loc[m, "unit"] = rng.choice(["°C", "degC", "celsius", "c"], m.sum())
    # Fahrenheit readings --------------------------------------------------------------
    tmask = df["sensor_type"].astype(str).str.strip().str.lower().isin(["temperature", "temp"])
    m = _pick(rng, n, R["fahrenheit"]) & tmask
    df.loc[m, "value"] = (df.loc[m, "value"].astype(float) * 9 / 5 + 32).round(3)
    df.loc[m, "unit"] = "F"
    # timestamps in different formats ------------------------------------------------------
    t = pd.to_datetime(df["timestamp"])
    r = rng.random(n)
    df.loc[r < 0.15, "timestamp"] = t[r < 0.15].dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    df.loc[(r >= 0.15) & (r < 0.30), "timestamp"] = t[(r >= 0.15) & (r < 0.30)].dt.strftime("%d/%m/%Y %H:%M:%S")
    m = _pick(rng, n, R["bad_timestamp"])
    df.loc[m, "timestamp"] = rng.choice(["N/A", "2026-13-45 99:99:99", "yesterday"], m.sum())
    # missing / sentinel values -----------------------------------------------------------
    df.loc[_pick(rng, n, R["missing_value"]), "value"] = ""
    df.loc[_pick(rng, n, R["missing_battery"]), "battery_pct"] = ""
    df.loc[_pick(rng, n, R["missing_device"]), "device_id"] = ""
    m = _pick(rng, n, R["sentinel_value"])
    df.loc[m, "value"] = rng.choice([-999, 9999], m.sum())
    # duplicates -------------------------------------------------------------------------------
    exact = df.sample(frac=R["exact_duplicates"], random_state=int(rng.integers(1e9)))
    keyd = df.sample(frac=R["key_duplicates"], random_state=int(rng.integers(1e9))).copy()
    keyd["reading_id"] = np.arange(df["reading_id"].astype(int).max() + 1,
                                   df["reading_id"].astype(int).max() + 1 + len(keyd))
    keyd["value"] = [("" if v == "" else round(float(v) + 0.1, 3)) for v in keyd["value"]]
    df = pd.concat([df, exact, keyd]).sample(frac=1, random_state=int(rng.integers(1e9)))
    return df.reset_index(drop=True)


def main(argv=None):
    p = argparse.ArgumentParser(description="Generate a synthetic raw IoT sensor CSV")
    p.add_argument("out")
    p.add_argument("--records", type=int, default=100_000)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--start", default="2026-06-01")
    p.add_argument("--days", type=int, default=90)
    p.add_argument("--first-id", type=int, default=1)
    p.add_argument("--clean", action="store_true", help="no injected defects")
    a = p.parse_args(argv)
    df = generate_raw(a.out, a.records, a.seed, a.start, a.days, first_id=a.first_id, defects=not a.clean)
    print(f"wrote {len(df)} raw rows to {a.out}")


if __name__ == "__main__":
    main()
