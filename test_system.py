"""Automated functional tests (pytest).  Run:  python -m pytest -v"""
import json

import numpy as np
import pandas as pd
import pytest

from iotdms.app import DataManager
from iotdms.backends import BACKENDS
from iotdms.cli import main as cli_main
from iotdms.query import Condition, make_conditions, parse_condition
from iotdms.schema import COLUMNS, IoTError, ValidationError, canonicalize, content_hash
from iotdms.validation import read_raw_csv, validate_and_clean

ALL = list(BACKENDS)


# 1 ---------------------------------------------------------------- data import correctness
def test_import_correctness(dm, raw_csv):
    raw = read_raw_csv(raw_csv)
    rep = json.loads((dm._dir("t") / "quality_report.json").read_text())
    assert rep["rows_in"] == len(raw)
    assert rep["rows_out"] + rep["rows_rejected"] == len(raw)
    df = dm.read("t")
    assert len(df) == rep["rows_out"] > 2500
    assert list(df.columns) == COLUMNS
    assert df["reading_id"].is_unique
    assert df["sensor_type"].isin(["temperature", "humidity", "co2", "pressure", "vibration"]).all()
    assert df["timestamp"].notna().all() and df["value"].notna().all()
    assert len(dm.versions_store("t").list()) == 1


# 2 -------------------------------------------------- consistency after write + read (3 backends)
def test_write_read_consistency(dm):
    verdict = dm.verify("t")
    assert verdict["consistent"]
    frames = {k: dm.read("t", backend=k, sort_by=["reading_id"]) for k in ALL}
    ref = frames["csv"]
    for k in ("parquet", "sqlite"):
        pd.testing.assert_frame_equal(ref, frames[k], check_dtype=False)
    # tampering with one backend must be detected
    p = dm.backend("t", "csv").path
    p.write_text(p.read_text().replace("DEV-001", "DEV-002", 1))
    assert not dm.verify("t")["consistent"]


# 3 -------------------------------------------------------------------- search and filtering
@pytest.mark.parametrize("kind", ALL)
def test_search_and_filter(dm, kind):
    full = dm.read("t", backend="parquet")
    s = dm.search("t", "device_id", "dev-003", backend=kind)  # value is normalised to upper case
    assert len(s) == (full["device_id"] == "DEV-003").sum() > 0
    conds = ["sensor_type=temperature", "building=A", "value>21"]
    got = dm.read("t", backend=kind, where=conds, sort_by=["reading_id"])
    exp = full[(full.sensor_type == "temperature") & (full.building == "A") & (full.value > 21)].sort_values("reading_id")
    assert got["reading_id"].tolist() == exp["reading_id"].tolist()
    both = dm.read("t", backend=kind, where=["timestamp>=2026-06-10", "timestamp<2026-06-12", "sensor_type in co2,humidity"])
    assert len(both) > 0 and both["sensor_type"].isin(["co2", "humidity"]).all()
    assert len(dm.search("t", "device_id", "DEV-00", backend=kind, contains=True)) > 0


@pytest.mark.parametrize("kind", ALL)
def test_sort_and_aggregate(dm, kind):
    top = dm.read("t", backend=kind, sort_by=["value"], desc=True, limit=5)
    ref = dm.read("t", backend="parquet").sort_values("value", ascending=False).head(5)
    assert top["value"].tolist() == ref["value"].tolist()
    agg = dm.aggregate("t", ["building", "sensor_type"], ["value:mean", "reading_id:count", "value:max"], backend=kind)
    full = dm.read("t", backend="csv")
    exp = full.groupby(["building", "sensor_type"]).agg(value_mean=("value", "mean"), reading_id_count=("reading_id", "count"),
                                                           value_max=("value", "max")).reset_index()
    pd.testing.assert_frame_equal(agg.reset_index(drop=True), exp, check_dtype=False, rtol=1e-9)


# 4 ----------------------------------------------------------------- insert and update
@pytest.mark.parametrize("kind", ALL)
def test_insert_update_delete(dm, kind):
    n0 = len(dm.read("t", backend=kind))
    res = dm.insert_record("t", {"device_id": "dev-001", "sensor_type": "Temp", "building": "a", "floor": "2",
                                 "timestamp": "2031-01-01 00:00:00", "value": "23.456", "battery_pct": "80"}, backend=kind)
    rid = res["reading_id"]
    assert len(dm.read("t", backend=kind)) == n0 + 1
    row = dm.read("t", backend=kind, where=[f"reading_id={rid}"])
    assert row.iloc[0]["sensor_type"] == "temperature" and row.iloc[0]["unit"] == "C"
    n = dm.update("t", [f"reading_id={rid}"], {"status": "WARN", "value": "24.5", "is_anomaly": "true"}, backend=kind)
    assert n == 1
    row = dm.read("t", backend=kind, where=[f"reading_id={rid}"]).iloc[0]
    assert row["status"] == "WARN" and row["value"] == 24.5 and bool(row["is_anomaly"])
    assert dm.delete("t", [f"reading_id={rid}"], backend=kind) == 1
    assert len(dm.read("t", backend=kind)) == n0
    assert dm.verify("t")["consistent"]  # write-through keeps the 3 backends equal


# 5 ----------------------------------------------------------------- invalid input handling
def test_invalid_input_handling(dm, tmp_path):
    with pytest.raises(ValidationError):
        parse_condition("value >> 3")
    with pytest.raises(ValidationError):
        make_conditions(["no_such_column=1"])
    with pytest.raises(ValidationError):
        dm.read("t", where=["value>abc"])
    with pytest.raises(ValidationError):  # physically impossible value
        dm.insert_record("t", {"device_id": "DEV-001", "sensor_type": "temperature", "building": "A", "floor": "1",
                               "timestamp": "2031-01-01 00:00:01", "value": "400", "battery_pct": "50"})
    with pytest.raises(ValidationError):  # missing required field
        dm.insert_record("t", {"device_id": "DEV-001"})
    with pytest.raises(ValidationError):  # identity column is immutable
        dm.update("t", ["reading_id=1"], {"device_id": "DEV-009"})
    with pytest.raises(ValidationError):  # refuses to touch all records implicitly
        dm.delete("t", [])
    with pytest.raises(ValidationError):
        dm.update("t", ["floor=1"], {"status": "BROKEN"})
    with pytest.raises(ValidationError):
        read_raw_csv(tmp_path / "does_not_exist.csv")
    bad = tmp_path / "bad.csv"
    bad.write_text("a,b\n1,2\n")
    with pytest.raises(ValidationError):
        dm.append("t", bad)
    with pytest.raises(IoTError):
        dm.read("unknown_dataset")
    assert cli_main(["-w", str(dm.root), "-d", "t", "filter", "--where", "bogus"]) == 2


# 6 ----------------------------------------------------------- duplicate / missing detection
def test_duplicate_and_missing_detection():
    raw = pd.DataFrame([
        ["1", "DEV-001", "temperature", "A", "1", "2026-06-01 10:00:00", "20.5", "C", "90", "OK", "0"],
        ["1", "DEV-001", "temperature", "A", "1", "2026-06-01 10:00:00", "20.5", "C", "90", "OK", "0"],   # exact dup
        ["2", "DEV-001", "temperature", "A", "1", "2026-06-01 10:00:00", "20.9", "C", "90", "OK", "0"],   # key dup
        ["3", "DEV-002", "humidity", "B", "2", "2026-06-01 10:00:00", "", "%", "80", "OK", "0"],          # missing value
        ["4", "", "humidity", "B", "2", "2026-06-01 10:01:00", "40", "%", "80", "OK", "0"],              # missing device
        ["5", "DEV-003", "co2", "C", "3", "2026-06-01 10:00:00", "9999", "ppm", "80", "OK", "0"],        # sentinel
        ["6", "DEV-004", "co2", "C", "3", "not a date", "500", "ppm", "80", "OK", "0"],                  # bad timestamp
        ["7", "DEV-005", "temp", "a", "3", "01/06/2026 10:00:00", "68", "F", "55", "ok", "0"],           # needs fixing
        ["8", "DEV-001", "humidity", "A", "1", "2026-06-01 10:05:00", "41", "%", "", "OK", "0"],         # battery imputed
    ], columns=COLUMNS)
    clean, rej, rep = validate_and_clean(raw)
    r = rep["rejected_by_reason"]
    assert r["exact duplicate record"] == 1 and r["duplicate (device, sensor, timestamp) key"] == 1
    assert r["missing value"] == 1 and r["missing device_id"] == 1
    assert r["value outside physical range"] == 1 and r["invalid timestamp"] == 1
    assert len(clean) == 3 and len(rej) == 6
    assert clean[clean.reading_id == 8].iloc[0].battery_pct == 90.0 and rep["standardised"]["battery_pct_imputed_with_device_median"] == 1
    fixed = clean[clean.reading_id == 7].iloc[0]  # 68 F -> 20 C, label/format/case normalised
    assert fixed.value == 20.0 and fixed.unit == "C" and fixed.sensor_type == "temperature"
    assert fixed.building == "A" and fixed.status == "OK" and str(fixed.timestamp) == "2026-06-01 10:00:00"
    assert rep["standardised"]["fahrenheit_converted_to_celsius"] == 1


# 7 ------------------------------------------------------------ access to a previous version
def test_previous_version_access_and_restore(dm, tmp_path):
    v1 = dm.read_version("t", "1.0")
    dm.delete("t", ["device_id=DEV-001"])
    dm.update("t", ["building=B", "value>40", "sensor_type=humidity"], {"status": "WARN"})
    e11 = dm.commit("t", "cleanup")
    extra = tmp_path / "extra.csv"
    from iotdms.generate import generate_raw
    generate_raw(extra, n_records=200, seed=99, n_devices=20, first_id=900_000, start="2026-09-01", days=7)
    dm.append("t", extra)
    e12 = dm.commit("t", "new week")
    assert [v["version"] for v in dm.versions_store("t").list()] == ["1.0", "1.1", "1.2"]
    assert e11["changes"]["removed"] > 0 and e12["changes"]["added"] > 100
    # old version contents are still fully accessible and unchanged
    assert content_hash(dm.read_version("t", "1.0")) == content_hash(v1)
    assert len(dm.read_version("t", "1.1")) < len(v1) < len(dm.read_version("t", "1.2")) + 10_000
    diff = dm.versions_store("t").compare("1.0", "1.2")
    assert diff["removed"] > 0 and diff["added"] > 100 and not diff["identical"]
    # restore 1.0 into all backends -> creates 1.3 identical to 1.0
    e13 = dm.restore("t", "1.0")
    assert e13["version"] == "1.3" and e13["sha256"] == dm.versions_store("t").list()[0]["sha256"]
    assert dm.verify("t")["consistent"]
    assert content_hash(dm.read("t", backend="sqlite")) == content_hash(v1)
    with pytest.raises(IoTError):
        dm.read_version("t", "9.9")


# 8 --------------------------------------------------------------------------- export formats
@pytest.mark.parametrize("fmt", ["csv", "json", "parquet"])
def test_export(dm, tmp_path, fmt):
    out = tmp_path / f"o.{fmt}"
    n = dm.export("t", out, fmt, where=["sensor_type=co2", "building=C"], columns=["reading_id", "value"])
    assert n > 0 and out.exists()
    back = {"csv": pd.read_csv, "json": pd.read_json, "parquet": pd.read_parquet}[fmt](out)
    assert len(back) == n and list(back.columns) == ["reading_id", "value"]


# 9 ------------------------------------------------------------------- append is validated
def test_append_rejects_conflicts(dm, raw_csv):
    res = dm.append("t", raw_csv)      # same ids and keys again -> everything is rejected
    assert res["inserted"] == 0 and res["rejected"] > 0
    assert dm.verify("t")["consistent"]


# 10 ------------------------------------------------------------------------- CLI end-to-end
def test_cli_end_to_end(tmp_path, raw_csv, capsys):
    ws = str(tmp_path / "w")
    base = ["-w", ws]
    assert cli_main(base + ["import", "demo", str(raw_csv)]) == 0
    assert cli_main(base + ["-d", "demo", "use", "parquet"]) == 0
    assert cli_main(base + ["-d", "demo", "filter", "--where", "sensor_type=co2", "--where", "value>600", "--limit", "3"]) == 0
    assert cli_main(base + ["-d", "demo", "aggregate", "--group-by", "building", "--agg", "value:mean"]) == 0
    assert cli_main(base + ["-d", "demo", "version", "commit", "-m", "x"]) == 0
    assert cli_main(base + ["-d", "demo", "version", "list"]) == 0
    assert cli_main(base + ["-d", "demo", "verify"]) == 0
    out = capsys.readouterr().out
    assert "CONSISTENT" in out and "1.1" in out


def test_index_toggle_sqlite(dm):
    assert dm.optimize("t", "drop-indexes")["sqlite_indexed"] is False
    a = dm.read("t", backend="sqlite", where=["device_id=DEV-001"])
    assert dm.optimize("t", "create-indexes")["sqlite_indexed"] is True
    b = dm.read("t", backend="sqlite", where=["device_id=DEV-001"])
    pd.testing.assert_frame_equal(a, b)
