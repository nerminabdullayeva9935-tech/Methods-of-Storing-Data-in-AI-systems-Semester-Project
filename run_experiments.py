"""Step 2: optimisation experiments + 3-size benchmark of CSV / Parquet / SQLite.

usage: python scripts/run_experiments.py opt              # optimisation experiments
       python scripts/run_experiments.py bench 0.25 0.5 1 # benchmark, one process per call is fine
       python scripts/run_experiments.py merge            # merge per-size results into benchmark_results.json
       python scripts/run_experiments.py all              # everything (run in a terminal, ~6-8 minutes)
"""
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from iotdms.benchmark import run_benchmark  # noqa: E402
from iotdms.optimize import run_optimizations  # noqa: E402

RES = ROOT / "results"
mode = sys.argv[1] if len(sys.argv) > 1 else "all"
log = lambda m: print(m, flush=True)

if mode in ("opt", "all"):
    clean = pd.read_parquet(RES / "clean_v1_0.parquet")      # original cleaned dataset (version 1.0)
    run_optimizations(clean, RES / "optimization_results.json", log=log)
if mode == "bench":
    clean = pd.read_parquet(RES / "clean_v1_0.parquet")
    for f in sys.argv[2:]:
        frac = float(f)
        run_benchmark(clean, ROOT / "bench_work" / f, RES / f"bench_part_{int(frac*100)}.json", sizes=[frac], log=log)
if mode in ("merge", "all"):
    if mode == "all":
        clean = pd.read_parquet(RES / "clean_v1_0.parquet")
        for frac in (0.25, 0.5, 1.0):
            run_benchmark(clean, ROOT / "bench_work" / str(frac), RES / f"bench_part_{int(frac*100)}.json", sizes=[frac], log=log)
    merged = None
    for pct in (25, 50, 100):
        part = json.loads((RES / f"bench_part_{pct}.json").read_text())
        if merged is None:
            merged = part
        else:
            merged["sizes"].update(part["sizes"])
    (RES / "benchmark_results.json").write_text(json.dumps(merged, indent=2))
    log("merged benchmark_results.json")
