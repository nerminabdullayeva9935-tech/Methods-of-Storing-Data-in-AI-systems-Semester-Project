"""Step 1: generate the raw synthetic data, import it, and build dataset versions 1.0 / 1.1 / 1.2."""
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from iotdms.app import DataManager  # noqa: E402
from iotdms.generate import generate_raw  # noqa: E402

DATA = ROOT / "data"
WS = ROOT / "workspace"
RES = ROOT / "results"
RES.mkdir(exist_ok=True)
DATA.mkdir(exist_ok=True)

raw = DATA / "iot_raw.csv"
generate_raw(raw, n_records=100_000, seed=42)                       # ~102k raw rows with defects
week = DATA / "iot_new_week.csv"                                    # data arriving later (version 1.2)
generate_raw(week, n_records=3_000, seed=2026, start="2026-09-01", days=7, first_id=1_000_000)

if WS.exists():
    shutil.rmtree(WS)
dm = DataManager(WS)
res = dm.import_dataset("iot", raw)
log = {"import": {k: v for k, v in res.items() if k != "report"}}
(RES / "import_report.json").write_text(json.dumps(res["report"], indent=2, default=str))

# ---- version 1.1: corrections -----------------------------------------------------------------------
n_upd = dm.update("iot", ["battery_pct<10", "status=WARN"], {"status": "FAULT"})
n_del = dm.delete("iot", ["device_id=DEV-119"])                      # decommissioned device
e11 = dm.commit("iot", "Corrections: readings with battery below 10 % escalated to FAULT; decommissioned device DEV-119 removed")
# ---- version 1.2: new data --------------------------------------------------------------------------
app = dm.append("iot", week)
e12 = dm.commit("iot", "New data: first week of September appended (validated batch import)")
log["v1.1"] = {"updated": n_upd, "deleted": n_del, "entry": e11}
log["v1.2"] = {"append": {k: v for k, v in app.items() if k != "report"}, "entry": e12}
log["versions"] = dm.versions_store("iot").list()
log["compare_1.0_1.1"] = dm.versions_store("iot").compare("1.0", "1.1")
log["compare_1.1_1.2"] = dm.versions_store("iot").compare("1.1", "1.2")
log["compare_1.0_1.2"] = dm.versions_store("iot").compare("1.0", "1.2")
log["verify"] = dm.verify("iot")
(RES / "versions_log.json").write_text(json.dumps(log, indent=2, default=str))
dm.read_version("iot", "1.0").to_parquet(RES / "clean_v1_0.parquet")   # input for the benchmark (original clean set)
print(json.dumps({k: log[k] for k in ("v1.1", "compare_1.0_1.2", "verify")}, indent=1, default=str)[:3000])
