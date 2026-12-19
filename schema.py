"""Canonical schema, domain constants and shared helpers.

Every storage backend must hand back a DataFrame that conforms to the canonical
schema defined here, which is what makes the three backends *logically equivalent*.
"""
from __future__ import annotations

import hashlib

import pandas as pd

COLUMNS = [
    "reading_id", "device_id", "sensor_type", "building", "floor",
    "timestamp", "value", "unit", "battery_pct", "status", "is_anomaly",
]
INT_COLS = ["reading_id", "floor"]
FLOAT_COLS = ["value", "battery_pct"]
STR_COLS = ["device_id", "sensor_type", "building", "unit", "status"]
BOOL_COLS = ["is_anomaly"]
TS_COL = "timestamp"
KEY_COLS = ["device_id", "sensor_type", "timestamp"]  # natural (business) key
ID_COL = "reading_id"
TS_FMT = "%Y-%m-%d %H:%M:%S"

# unit, physically plausible lower / upper bound
SENSOR_SPECS = {
    "temperature": {"unit": "C", "lo": -40.0, "hi": 60.0},
    "humidity": {"unit": "%", "lo": 0.0, "hi": 100.0},
    "co2": {"unit": "ppm", "lo": 300.0, "hi": 5000.0},
    "pressure": {"unit": "hPa", "lo": 900.0, "hi": 1100.0},
    "vibration": {"unit": "mm/s", "lo": 0.0, "hi": 50.0},
}
SENSOR_ALIASES = {
    "temp": "temperature", "temperature": "temperature", "hum": "humidity",
    "humid": "humidity", "humidity": "humidity", "co2": "co2", "co₂": "co2",
    "carbon dioxide": "co2", "press": "pressure", "pressure": "pressure",
    "vib": "vibration", "vibration": "vibration",
}
UNIT_ALIASES = {
    "c": "C", "°c": "C", "degc": "C", "celsius": "C", "f": "F", "°f": "F", "degf": "F",
    "%": "%", "pct": "%", "ppm": "ppm", "hpa": "hPa", "mbar": "hPa", "mm/s": "mm/s",
}
BUILDINGS = ["A", "B", "C"]
STATUSES = ["OK", "WARN", "FAULT"]
FLOOR_RANGE = (1, 10)

# columns that a user may change with `update` (identity columns are immutable)
UPDATABLE_COLS = ["value", "building", "floor", "battery_pct", "status", "is_anomaly"]


class IoTError(Exception):
    """Base class for all application errors (shown to CLI users without traceback)."""


class ValidationError(IoTError):
    pass


class BackendError(IoTError):
    pass


class VersionError(IoTError):
    pass


def canonicalize(df: pd.DataFrame) -> pd.DataFrame:
    """Return df with canonical column order and dtypes."""
    missing = [c for c in COLUMNS if c not in df.columns]
    if missing:
        raise ValidationError(f"missing columns: {missing}")
    out = df[COLUMNS].copy()
    for c in INT_COLS:
        out[c] = out[c].astype("int64")
    for c in FLOAT_COLS:
        out[c] = out[c].astype("float64")
    for c in STR_COLS:
        out[c] = out[c].astype(str)
    out[TS_COL] = pd.to_datetime(out[TS_COL]).astype("datetime64[ns]")
    out["is_anomaly"] = out["is_anomaly"].astype(bool)
    return out.reset_index(drop=True)


def content_hash(df: pd.DataFrame) -> str:
    """Order-independent SHA-256 of the logical content (used for integrity checks)."""
    d = canonicalize(df).sort_values(ID_COL, kind="stable")
    text = d.assign(
        timestamp=d[TS_COL].dt.strftime(TS_FMT),
        value=d["value"].map("{:.3f}".format),
        battery_pct=d["battery_pct"].map("{:.1f}".format),
        is_anomaly=d["is_anomaly"].astype(int),
    ).to_csv(index=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
