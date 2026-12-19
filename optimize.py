"""Four measured optimisations (each: bottleneck -> implementation -> before/after)."""
from __future__ import annotations

import json
import shutil
import sqlite3
import tempfile
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.dataset as ds
import pyarrow.parquet as pq

from .backends import CsvBackend, ParquetBackend, SqliteBackend, make_backend
from .benchmark import AGGS, FILTER, GROUP, REPS, SEARCH, timeit
from .query import Condition, aggregate_frame, apply_conditions
from .schema import COLUMNS, TS_FMT, canonicalize

RANGE = [Condition("timestamp", ">=", pd.Timestamp("2026-07-10")), Condition("timestamp", "<", pd.Timestamp("2026-07-11")),
         Condition("sensor_type", "==", "temperature")]


def _plan(path, conds):
    b = SqliteBackend(path)
    where, params = b._where(conds)
    con = sqlite3.connect(path)
    rows = con.execute(f"EXPLAIN QUERY PLAN SELECT * FROM readings{where}", params).fetchall()
    con.close()
    return " | ".join(r[3] for r in rows)


def opt_sqlite_indexes(df, work, reps=REPS):
    """Bottleneck: every query is a full table scan."""
    out = {"queries": {}}
    paths = {}
    for label, indexed in (("before", False), ("after", True)):
        b = SqliteBackend(work / f"idx_{label}.db", indexed=indexed)
        out[f"write_{label}"] = timeit(lambda: b.write(df), reps)
        out[f"size_{label}"] = b.size_bytes()
        paths[label] = b
    qs = {"search device_id": lambda b: b.read(conditions=SEARCH),
          "filter (type, building, value)": lambda b: b.read(conditions=FILTER),
          "1-day range + type": lambda b: b.read(conditions=RANGE),
          "group by building,type": lambda b: b.aggregate(GROUP, AGGS)}
    for name, fn in qs.items():
        res = {}
        for label, b in paths.items():
            res[label] = timeit(lambda: fn(b), reps)
            res["rows"] = int(len(fn(b)))
        res["speedup"] = res["before"]["mean_ms"] / res["after"]["mean_ms"]
        out["queries"][name] = res
    out["plans"] = {n: {l: _plan(paths[l].path, c) for l in paths}
                    for n, c in (("search device_id", SEARCH), ("filter (type, building, value)", FILTER), ("1-day range + type", RANGE))}
    return out


def _naive_filter(path, conds):
    return apply_conditions(pq.read_table(path).to_pandas(), conds)


def _naive_agg(path):
    return aggregate_frame(pq.read_table(path).to_pandas(), GROUP, AGGS)


def opt_parquet_pushdown(df, work, reps=REPS):
    """Bottleneck: reading and decoding every column/row group although the query needs a few."""
    b = ParquetBackend(work / "pd.parquet")
    b.write(df)
    # hive-partitioned copy (by sensor_type)
    root = work / "partitioned"
    if root.exists():
        shutil.rmtree(root)
    pq.write_to_dataset(pa.Table.from_pandas(canonicalize(df), preserve_index=False), root,
                        partition_cols=["sensor_type"], compression="zstd", row_group_size=10_000)
    part = ds.dataset(root, format="parquet", partitioning="hive")

    def part_filter(conds):
        expr = None
        for c in conds:
            e = ParquetBackend._expr(c)
            expr = e if expr is None else expr & e
        return part.to_table(filter=expr).to_pandas()

    def part_agg():
        t = part.to_table(columns=GROUP + ["value", "battery_pct", "reading_id"]).to_pandas()
        t["sensor_type"] = t["sensor_type"].astype(str)
        return aggregate_frame(t, GROUP, AGGS)

    out = {"queries": {}, "size_single": b.size_bytes(), "size_partitioned": sum(f.stat().st_size for f in root.rglob("*.parquet")),
           "files_partitioned": len(list(root.rglob("*.parquet")))}
    tests = {
        "filter (type, building, value)": (lambda: _naive_filter(b.path, FILTER), lambda: b.read(conditions=FILTER), lambda: part_filter(FILTER)),
        "1-day range + type": (lambda: _naive_filter(b.path, RANGE), lambda: b.read(conditions=RANGE), lambda: part_filter(RANGE)),
        "search device_id": (lambda: _naive_filter(b.path, SEARCH), lambda: b.read(conditions=SEARCH), lambda: part_filter(SEARCH)),
        "group by building,type": (lambda: _naive_agg(b.path), lambda: b.aggregate(GROUP, AGGS), part_agg),
    }
    for name, (naive, push, partf) in tests.items():
        r = {"naive": timeit(naive, reps), "pushdown": timeit(push, reps), "partitioned": timeit(partf, reps)}
        r["rows"] = int(len(push())) if "group" not in name else int(len(push()))
        r["speedup_pushdown"] = r["naive"]["mean_ms"] / r["pushdown"]["mean_ms"]
        r["speedup_partitioned"] = r["naive"]["mean_ms"] / r["partitioned"]["mean_ms"]
        out["queries"][name] = r
    return out


def opt_parquet_compression(df, work, reps=REPS):
    """Bottleneck: disk footprint / I/O volume of the columnar file."""
    out = {"codecs": {}}
    for codec in ("none", "snappy", "lz4", "gzip", "zstd", "brotli"):
        b = ParquetBackend(work / f"c_{codec}.parquet", compression=codec)
        w = timeit(lambda: b.write(df), reps)
        r = timeit(lambda: b.read(), reps)
        out["codecs"][codec] = {"size_bytes": b.size_bytes(), "write": w, "read": r}
    csv = CsvBackend(work / "ref.csv")
    csv.write(df)
    out["csv_size_bytes"] = csv.size_bytes()
    return out


def opt_batch_insert(df, work, n_new=2000, reps=REPS):
    """Bottleneck: one transaction (fsync) per record."""
    base = SqliteBackend(work / "base.db")
    base.write(df)
    new = df.sample(n_new, random_state=5).copy()
    new["reading_id"] = new["reading_id"] + 5_000_000
    new["timestamp"] = new["timestamp"] + pd.Timedelta(days=365)
    rows = SqliteBackend._rows(new)
    scratch = work / "scratch.db"

    def fresh():
        shutil.copy(base.path, scratch)

    def one_by_one():
        con = sqlite3.connect(scratch)
        for r in rows:
            with con:
                con.execute(SqliteBackend._INS, r)
        con.close()

    def batch():
        con = sqlite3.connect(scratch)
        with con:
            con.executemany(SqliteBackend._INS, rows)
        con.close()

    sb = SqliteBackend(scratch)
    out = {"n_new": n_new,
           "sqlite_one_by_one": timeit(one_by_one, reps, prepare=fresh),
           "sqlite_batch": timeit(batch, reps, prepare=fresh)}
    for kind in ("csv", "parquet"):
        b = make_backend(kind, work / f"ins.{kind}")
        b.write(df)
        out[f"{kind}_rewrite_batch"] = timeit(lambda: b.insert(new), 3, warmup=0, prepare=lambda: b.write(df))
    out["speedup"] = out["sqlite_one_by_one"]["mean_ms"] / out["sqlite_batch"]["mean_ms"]
    return out


def run_optimizations(clean: pd.DataFrame, out_json, log=print):
    results = {}
    with tempfile.TemporaryDirectory() as t:
        t = Path(t)
        for name, fn in (("sqlite_indexes", opt_sqlite_indexes), ("parquet_pushdown", opt_parquet_pushdown),
                         ("parquet_compression", opt_parquet_compression), ("batch_insert", opt_batch_insert)):
            w = t / name
            w.mkdir()
            log(f"optimisation: {name}")
            results[name] = fn(clean, w)
    Path(out_json).parent.mkdir(parents=True, exist_ok=True)
    Path(out_json).write_text(json.dumps(results, indent=2))
    return results
