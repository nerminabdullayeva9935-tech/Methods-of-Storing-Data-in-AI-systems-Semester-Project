"""Run ONE operation in a fresh process and report the peak resident-memory increase.

Method (Linux): reset the kernel's peak-RSS counter (VmHWM) right before the operation, run it,
read VmHWM again; result = peak RSS during the operation - RSS before the operation.  Using a fresh
process for every measurement makes the numbers comparable across storage technologies,
because interpreter/library start-up memory is excluded and allocator state is identical.
"""
from __future__ import annotations

import gc
import json
import sys


def _status():
    out = {}
    for line in open("/proc/self/status"):
        if line.startswith(("VmHWM", "VmRSS")):
            k, v = line.split(":")
            out[k] = int(v.split()[0]) * 1024
    return out


def main(argv=None):
    kind, path, op = (argv or sys.argv[1:4])
    from .backends import make_backend
    from .benchmark import OPS
    b = make_backend(kind, path)
    # initialise lazily-loaded library code with tiny inputs (excluded from the measurement)
    import pandas as pd
    from .query import Condition, aggregate_frame, apply_conditions
    tiny = pd.DataFrame({"building": ["A", "B"], "sensor_type": ["co2", "co2"], "value": [1.0, 2.0],
                         "battery_pct": [1.0, 2.0], "reading_id": [1, 2]})
    apply_conditions(tiny, [Condition("value", ">", 1.0)])
    aggregate_frame(tiny, ["building"], [("value", "mean"), ("reading_id", "count")])
    b.read(columns=["reading_id"], conditions=[Condition("reading_id", "==", -1)])
    gc.collect()
    open("/proc/self/clear_refs", "w").write("5")
    before = _status()["VmRSS"]
    res = OPS[op](b)
    after = _status()["VmHWM"]
    print(json.dumps({"delta_mb": round((after - before) / 1e6, 2), "rows": int(len(res))}))


if __name__ == "__main__":
    main()
