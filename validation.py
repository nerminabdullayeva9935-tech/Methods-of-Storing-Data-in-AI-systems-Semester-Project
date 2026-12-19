"""Automated data preparation: structural validation, standardisation, de-duplication,
rejection of invalid records and generation of a data-quality report."""
from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
import pandas as pd

from .schema import (BUILDINGS, COLUMNS, FLOOR_RANGE, ID_COL, KEY_COLS, SENSOR_ALIASES,
                     SENSOR_SPECS, STATUSES, TS_COL, UNIT_ALIASES, ValidationError, canonicalize)

TS_FORMATS = [("iso", "%Y-%m-%d %H:%M:%S"), ("iso_t_z", "%Y-%m-%dT%H:%M:%SZ"),
              ("eu_slash", "%d/%m/%Y %H:%M:%S")]
BOOL_MAP = {"1": True, "0": False, "true": True, "false": False, "yes": True, "no": False,
            "t": True, "f": False}


def read_raw_csv(path) -> pd.DataFrame:
    """Read a raw file as strings only (no type guessing, empty string = missing)."""
    p = Path(path)
    if not p.exists():
        raise ValidationError(f"source file not found: {p}")
    try:
        df = pd.read_csv(p, dtype=str, keep_default_na=False)
    except Exception as exc:  # malformed CSV
        raise ValidationError(f"cannot parse CSV '{p}': {exc}") from exc
    return df


def _parse_timestamps(s: pd.Series):
    """Try every known format; return parsed series and per-format counts."""
    out = pd.Series(pd.NaT, index=s.index, dtype="datetime64[ns]")
    counts = {}
    todo = s.notna() & (s.str.strip() != "")
    for name, fmt in TS_FORMATS:
        idx = todo & out.isna()
        if not idx.any():
            break
        parsed = pd.to_datetime(s[idx].str.strip(), format=fmt, errors="coerce").astype("datetime64[ns]")
        ok = parsed.notna()
        out.loc[parsed.index[ok]] = parsed[ok]
        counts[name] = int(ok.sum())
    return out, counts


def _norm_building(s: pd.Series) -> pd.Series:
    t = s.str.strip().str.upper().str.replace(r"^BUILDING\s*", "", regex=True)
    return t


def validate_and_clean(raw: pd.DataFrame, existing_ids=None, existing_keys=None, examples=3):
    """Clean a raw (all-string) frame.

    Returns (clean_df, rejected_df, report).  ``existing_ids`` / ``existing_keys`` allow an
    *append* to be checked against records already in the dataset.
    """
    if raw is None or len(raw.columns) == 0:
        raise ValidationError("empty input")
    missing_cols = [c for c in COLUMNS if c not in raw.columns]
    if missing_cols:
        raise ValidationError(f"structural validation failed, missing columns: {missing_cols}")
    extra = [c for c in raw.columns if c not in COLUMNS]
    raw = raw[COLUMNS].astype(str).reset_index(drop=True)
    n_in = len(raw)
    reason = pd.Series("", index=raw.index, dtype=object)
    rep = {"rows_in": n_in, "extra_columns_dropped": extra, "missing_before": {}, "standardised": {},
           "rejected_by_reason": {}, "examples": {}}
    rep["missing_before"] = {c: int((raw[c].str.strip() == "").sum()) for c in COLUMNS}

    def reject(mask, why):
        mask = mask & (reason == "")
        reason[mask] = why
        return int(mask.sum())

    def add_examples(key, mask, cols=None):
        sub = raw.loc[mask].head(examples)
        if len(sub):
            rep["examples"][key] = sub[cols or COLUMNS].to_dict("records")

    d = pd.DataFrame(index=raw.index)
    # ---- text standardisation ---------------------------------------------------------
    d["device_id"] = raw["device_id"].str.strip().str.upper()
    rep["standardised"]["device_id_trimmed_or_uppercased"] = int((raw["device_id"] != d["device_id"]).sum())
    st = raw["sensor_type"].str.strip().str.lower().map(SENSOR_ALIASES)
    rep["standardised"]["sensor_type_normalised"] = int(((raw["sensor_type"] != st) & st.notna()).sum())
    d["sensor_type"] = st
    d["building"] = _norm_building(raw["building"])
    rep["standardised"]["building_normalised"] = int((raw["building"] != d["building"]).sum())
    d["status"] = raw["status"].str.strip().str.upper()
    u = raw["unit"].str.strip().str.lower().map(UNIT_ALIASES)
    rep["standardised"]["unit_label_normalised"] = int(((raw["unit"].str.strip() != u) & u.notna()).sum())
    d["unit"] = u
    # ---- numeric / bool / timestamp types ----------------------------------------------
    d[ID_COL] = pd.to_numeric(raw[ID_COL].str.strip(), errors="coerce")
    d["floor"] = pd.to_numeric(raw["floor"].str.strip(), errors="coerce")
    d["value"] = pd.to_numeric(raw["value"].str.strip(), errors="coerce")
    d["battery_pct"] = pd.to_numeric(raw["battery_pct"].str.strip(), errors="coerce")
    d["is_anomaly"] = raw["is_anomaly"].str.strip().str.lower().map(BOOL_MAP)
    d[TS_COL], fmt_counts = _parse_timestamps(raw[TS_COL])
    rep["standardised"]["timestamp_formats_parsed"] = fmt_counts
    rep["standardised"]["timestamp_converted_to_iso"] = int(sum(v for k, v in fmt_counts.items() if k != "iso"))

    # ---- rejection rules (first matching rule wins) -------------------------------------
    R = rep["rejected_by_reason"]
    blank = lambda c: raw[c].str.strip() == ""
    R["missing device_id"] = reject(blank("device_id"), "missing device_id")
    add_examples("missing device_id", reason == "missing device_id")
    R["missing value"] = reject(blank("value"), "missing value")
    add_examples("missing value", reason == "missing value")
    R["invalid timestamp"] = reject(d[TS_COL].isna(), "invalid timestamp")
    add_examples("invalid timestamp", reason == "invalid timestamp")
    R["non-numeric / invalid reading_id"] = reject(d[ID_COL].isna() | (d[ID_COL] <= 0), "invalid reading_id")
    R["unknown sensor_type"] = reject(d["sensor_type"].isna(), "unknown sensor_type")
    R["non-numeric value"] = reject(d["value"].isna(), "non-numeric value")
    R["invalid building"] = reject(~d["building"].isin(BUILDINGS), "invalid building")
    R["invalid floor"] = reject(d["floor"].isna() | (d["floor"] < FLOOR_RANGE[0]) | (d["floor"] > FLOOR_RANGE[1]), "invalid floor")
    R["invalid status"] = reject(~d["status"].isin(STATUSES), "invalid status")
    R["invalid is_anomaly"] = reject(d["is_anomaly"].isna(), "invalid is_anomaly")
    R["invalid unit"] = reject(d["unit"].isna(), "invalid unit")

    # unit standardisation: Fahrenheit -> Celsius (only for temperature sensors)
    isF = (d["unit"] == "F") & (d["sensor_type"] == "temperature") & (reason == "")
    d.loc[isF, "value"] = ((d.loc[isF, "value"] - 32) * 5 / 9).round(3)
    d.loc[isF, "unit"] = "C"
    rep["standardised"]["fahrenheit_converted_to_celsius"] = int(isF.sum())
    if isF.any():
        rep["examples"]["fahrenheit_converted_to_celsius"] = [
            {"raw_value": raw.loc[i, "value"], "raw_unit": raw.loc[i, "unit"],
             "clean_value": float(d.loc[i, "value"]), "clean_unit": "C"} for i in d.index[isF][:examples]]
    ok = reason == ""
    exp_unit = d["sensor_type"].map({k: v["unit"] for k, v in SENSOR_SPECS.items()})
    R["unit does not match sensor_type"] = reject(ok & (d["unit"] != exp_unit), "unit does not match sensor_type")
    lo = d["sensor_type"].map({k: v["lo"] for k, v in SENSOR_SPECS.items()})
    hi = d["sensor_type"].map({k: v["hi"] for k, v in SENSOR_SPECS.items()})
    R["value outside physical range"] = reject((d["value"] < lo) | (d["value"] > hi), "value outside physical range")
    add_examples("value outside physical range", reason == "value outside physical range")
    R["battery_pct outside 0-100"] = reject(d["battery_pct"].notna() & ((d["battery_pct"] < 0) | (d["battery_pct"] > 100)), "battery_pct outside 0-100")

    # missing battery -> imputed with the device median (record is kept)
    bmiss = (reason == "") & d["battery_pct"].isna()
    med = d[reason == ""].groupby("device_id")["battery_pct"].median()
    d.loc[bmiss, "battery_pct"] = d.loc[bmiss, "device_id"].map(med)
    still = bmiss & d["battery_pct"].isna()
    R["battery_pct missing and not imputable"] = reject(still, "battery_pct missing and not imputable")
    rep["standardised"]["battery_pct_imputed_with_device_median"] = int(bmiss.sum() - still.sum())
    if (bmiss & ~still).any():
        rep["examples"]["battery_pct_imputed"] = [
            {"reading_id": raw.loc[i, ID_COL], "device_id": raw.loc[i, "device_id"],
             "raw_battery": raw.loc[i, "battery_pct"], "imputed_battery": float(round(d.loc[i, "battery_pct"], 1))}
            for i in d.index[bmiss & ~still][:examples]]
    d["battery_pct"] = d["battery_pct"].round(1)
    d["value"] = d["value"].round(3)

    # ---- duplicates ---------------------------------------------------------------------------
    ok = reason == ""
    valid = d[ok].copy()
    exact = valid.duplicated(subset=COLUMNS, keep="first")
    R["exact duplicate record"] = reject(pd.Series(exact.reindex(d.index, fill_value=False)), "exact duplicate record")
    add_examples("exact duplicate record", reason == "exact duplicate record")
    ok = reason == ""
    dup_id = d[ok].duplicated(subset=[ID_COL], keep="first")
    R["duplicate reading_id (different content)"] = reject(pd.Series(dup_id.reindex(d.index, fill_value=False)), "duplicate reading_id (different content)")
    ok = reason == ""
    dup_key = d[ok].duplicated(subset=KEY_COLS, keep="first")
    R["duplicate (device, sensor, timestamp) key"] = reject(pd.Series(dup_key.reindex(d.index, fill_value=False)), "duplicate (device, sensor, timestamp) key")
    add_examples("duplicate (device, sensor, timestamp) key", reason == "duplicate (device, sensor, timestamp) key")
    if existing_ids is not None:
        ex_ids = set(int(i) for i in existing_ids)
        m = d[ID_COL].isin(ex_ids)
        R["reading_id already in dataset"] = reject(m, "reading_id already in dataset")
    if existing_keys is not None and len(existing_keys):
        ek = existing_keys
        keys = pd.MultiIndex.from_frame(d[KEY_COLS])
        exk = pd.MultiIndex.from_frame(ek[KEY_COLS])
        R["key already in dataset"] = reject(pd.Series(keys.isin(exk), index=d.index), "key already in dataset")

    ok = reason == ""
    clean = d[ok].copy()
    clean = canonicalize(clean).sort_values(["timestamp", ID_COL], kind="stable").reset_index(drop=True)
    rejected = raw[~ok].copy()
    rejected["reject_reason"] = reason[~ok]
    rep["rejected_by_reason"] = {k: v for k, v in R.items() if v}
    rep["rows_out"] = int(len(clean))
    rep["rows_rejected"] = int(len(rejected))
    rep["acceptance_rate"] = round(len(clean) / n_in, 4) if n_in else 0.0
    rep["clean_missing_after"] = {c: int(clean[c].isna().sum()) for c in COLUMNS}
    return clean, rejected, rep


def report_to_markdown(rep: dict) -> str:
    lines = ["# Data quality report", "",
             f"* rows read: **{rep['rows_in']}**", f"* rows accepted: **{rep['rows_out']}** "
             f"({rep['acceptance_rate']*100:.2f} %)", f"* rows rejected: **{rep['rows_rejected']}**", "",
             "## Missing values in raw input", ""]
    lines += [f"* {c}: {n}" for c, n in rep["missing_before"].items() if n]
    lines += ["", "## Standardisation actions", ""]
    for k, v in rep["standardised"].items():
        lines.append(f"* {k}: {v}")
    lines += ["", "## Rejected records by reason", ""]
    lines += [f"* {k}: {v}" for k, v in rep["rejected_by_reason"].items()]
    lines += ["", "## Examples", ""]
    for k, v in rep["examples"].items():
        lines.append(f"### {k}")
        lines.append("```")
        lines += [json.dumps(r, ensure_ascii=False) for r in v]
        lines.append("```")
    return "\n".join(lines)


def save_report(rep, rejected, outdir):
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "quality_report.json").write_text(json.dumps(rep, indent=2, ensure_ascii=False, default=str))
    (outdir / "quality_report.md").write_text(report_to_markdown(rep), encoding="utf-8")
    rejected.to_csv(outdir / "rejected_records.csv", index=False)
