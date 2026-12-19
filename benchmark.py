"""Reproducible benchmark of CSV vs Parquet vs SQLite on logically equivalent data."""
from __future__ import annotations

import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import pandas as pd
import psutil

from .backends import BACKENDS, FILENAMES, make_backend
from .query import Condition, aggregate_frame, apply_conditions
from .schema import content_hash

REPS = 5
SIZES = [0.25, 0.50, 1.00]

SEARCH = [Condition("device_id", "==", "DEV-042")]
FILTER = [Condition("sensor_type", "==", "co2"), Condition("building", "==", "B"), Condition("value", ">", 700.0)]
GROUP = ["building", "sensor_type"]
AGGS = [("value", "mean"), ("value", "max"), ("battery_pct", "mean"), ("reading_id", "count")]

OPS = {
    "read": lambda b: b.read(),
    "search": lambda b: b.read(conditions=SEARCH),
    "filter": lambda b: b.read(conditions=FILTER),
    "aggregate": lambda b: b.aggregate(GROUP, AGGS),
}


def timeit(fn, reps=REPS, warmup=1, prepare=None):
    """Mean of `reps` timed runs after `warmup` untimed runs (OS file cache warm in all cases)."""
    for _ in range(warmup):
        if prepare:
            prepare()
        fn()
    ts = []
    for _ in range(reps):
        if prepare:
            prepare()
        t = time.perf_counter()
        fn()
        ts.append(time.perf_counter() - t)
    return {"mean_ms": statistics.mean(ts) * 1000, "std_ms": (statistics.stdev(ts) if len(ts) > 1 else 0) * 1000,
            "runs_ms": [x * 1000 for x in ts]}


def environment():
    cpu = "unknown"
    try:
        cpu = [l.split(":")[1].strip() for l in open("/proc/cpuinfo") if l.startswith("model name")][0]
    except Exception:
        pass
    import pyarrow
    return {"os": platform.platform(), "cpu": cpu, "cpu_cores": os.cpu_count(),
            "ram_gb": round(psutil.virtual_memory().total / 1e9, 2), "python": platform.python_version(),
            "pandas": pd.__version__, "pyarrow": pyarrow.__version__,
            "sqlite": __import__("sqlite3").sqlite_version, "numpy": np.__version__,
            "repetitions": REPS, "disk": "container overlay filesystem (page cache warm)"}


def subset(df: pd.DataFrame, frac: float, seed=0) -> pd.DataFrame:
    if frac >= 1:
        return df.copy()
    return df.sample(frac=frac, random_state=seed).sort_values(["timestamp", "reading_id"]).reset_index(drop=True)


def _mem(kind, path, op, runs=3):
    vals = []
    for _ in range(runs):
        out = subprocess.run([sys.executable, "-m", "iotdms.memprobe", kind, str(path), op], capture_output=True,
                             text=True, cwd=Path(__file__).resolve().parents[1], check=True)
        vals.append(json.loads(out.stdout.strip().splitlines()[-1])["delta_mb"])
    return {"mean_mb": statistics.mean(vals), "runs_mb": vals}


def run_benchmark(clean: pd.DataFrame, workdir, out_json, reps=REPS, sizes=SIZES, log=print):
    workdir = Path(workdir)
    if workdir.exists():
        shutil.rmtree(workdir)
    results = {"environment": environment(), "sizes": {}}
    for frac in sizes:
        df = subset(clean, frac)
        key = f"{int(frac*100)}%"
        ref_hash = content_hash(df)
        r = results["sizes"][key] = {"rows": int(len(df)), "backends": {}}
        log(f"== dataset size {key}: {len(df)} rows")
        for kind in BACKENDS:
            d = workdir / key.strip("%") / kind
            path = d / FILENAMES[kind]
            b = make_backend(kind, path)
            m = {}
            # ---- write (full dataset). sqlite = table + indexes built after bulk load
            m["write"] = timeit(lambda: b.write(df), reps)
            m["size_bytes"] = b.size_bytes()
            if kind == "sqlite":
                nb = make_backend("sqlite", d / "noindex.db", indexed=False)
                m["write_no_index"] = timeit(lambda: nb.write(df), reps)
                m["size_bytes_no_index"] = nb.size_bytes()
            b.write(df)
            # ---- integrity: logically equivalent content
            m["hash_ok"] = content_hash(b.read()) == ref_hash
            # ---- reads / queries, measured end-to-end from storage
            for op, fn in OPS.items():
                m[op] = timeit(lambda fn=fn: fn(b), reps)
                m[op]["rows"] = int(len(fn(b)))
            # ---- loading time vs query time, for the file formats
            if kind != "sqlite":
                loaded = b.read()
                m["inmem_search"] = timeit(lambda: apply_conditions(loaded, SEARCH), reps)
                m["inmem_filter"] = timeit(lambda: apply_conditions(loaded, FILTER), reps)
                m["inmem_aggregate"] = timeit(lambda: aggregate_frame(loaded, GROUP, AGGS), reps)
            # ---- RAM (separate fresh process per measurement)
            m["ram"] = {op: _mem(kind, path, op) for op in OPS}
            r["backends"][kind] = m
            log(f"   {kind:8s} size={m['size_bytes']/1e6:6.2f}MB write={m['write']['mean_ms']:8.1f}ms "
                f"read={m['read']['mean_ms']:8.1f}ms filter={m['filter']['mean_ms']:8.1f}ms "
                f"agg={m['aggregate']['mean_ms']:8.1f}ms hash_ok={m['hash_ok']}")
    Path(out_json).parent.mkdir(parents=True, exist_ok=True)
    Path(out_json).write_text(json.dumps(results, indent=2))
    return results
