"""Step 4: run a scripted CLI session on a copy of the workspace and save the transcript."""
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WS = Path("/tmp/iotdms_demo_ws")
if WS.exists():
    shutil.rmtree(WS)
shutil.copytree(ROOT / "workspace", WS)
CMDS = [
    "datasets",
    "info -d iot",
    "use sqlite",
    "search --column device_id --value DEV-042 --limit 3",
    "filter --where sensor_type=co2 --where building=B --where \"value>900\" --sort-by value --desc --limit 5",
    "-b parquet filter --where \"timestamp>=2026-07-10\" --where \"timestamp<2026-07-11\" --where sensor_type=temperature --limit 3",
    "sort --by battery_pct --limit 3",
    "-b csv aggregate --group-by building sensor_type --agg value:mean --agg value:max --agg reading_id:count",
    "insert --set device_id=DEV-001 --set sensor_type=temperature --set building=A --set floor=2 --set timestamp=\"2026-09-20 12:00:00\" --set value=22.4",
    "insert --set device_id=DEV-001 --set sensor_type=temperature --set building=A --set floor=2 --set timestamp=\"2026-09-20 12:00:00\" --set value=22.4",
    "insert --set device_id=DEV-001 --set sensor_type=temperature --set building=A --set floor=2 --set timestamp=\"2026-09-20 12:05:00\" --set value=400",
    "update --where reading_id=5 --set status=WARN --set is_anomaly=true",
    "search --column reading_id --value 5",
    "delete --where reading_id=5",
    "export --where sensor_type=co2 --where \"value>1000\" --columns reading_id device_id value --out /tmp/iotdms_demo_export.json",
    "verify",
    "version commit -m \"demo: one record inserted, one deleted\"",
    "version list",
    "version diff 1.0 1.2",
    "version restore 1.0",
    "version list",
    "verify",
    "optimize drop-indexes",
    "optimize create-indexes",
    "filter --where sensor_type=co2 --where \"value>>3\"",
]
lines = []
for c in CMDS:
    full = f"python -m iotdms -w workspace {c}"
    p = subprocess.run(f"{sys.executable} -m iotdms -w {WS} {c}", shell=True, capture_output=True, text=True, cwd=ROOT)
    lines.append(f"$ {full}")
    out = (p.stdout + p.stderr).rstrip()
    lines.append(out if out else "(no output)")
    lines.append(f"[exit code {p.returncode}]\n")
(ROOT / "results" / "cli_transcript.txt").write_text("\n".join(lines))
print("\n".join(lines)[:6000])
