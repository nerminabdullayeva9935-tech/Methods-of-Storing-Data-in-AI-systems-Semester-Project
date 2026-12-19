"""Step 3: charts and diagrams for the report (matplotlib)."""
import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch

ROOT = Path(__file__).resolve().parents[1]
RES = ROOT / "results"
OUT = RES / "charts"
OUT.mkdir(exist_ok=True)
bench = json.loads((RES / "benchmark_results.json").read_text())
opt = json.loads((RES / "optimization_results.json").read_text())
COL = {"csv": "#E69F00", "parquet": "#0072B2", "sqlite": "#009E73"}
LAB = {"csv": "CSV", "parquet": "Parquet (zstd)", "sqlite": "SQLite (indexed)"}
KINDS = ["csv", "parquet", "sqlite"]
SIZES = list(bench["sizes"])
plt.rcParams.update({"font.size": 9, "axes.spines.top": False, "axes.spines.right": False, "figure.dpi": 150})


def save(fig, name):
    fig.tight_layout()
    fig.savefig(OUT / name, dpi=170)
    plt.close(fig)


def m(size, kind, key, field="mean_ms"):
    d = bench["sizes"][size]["backends"][kind][key]
    return d[field] if isinstance(d, dict) else d


def grouped(ax, groups, series, values, colors, ylabel, log=False, fmt="{:.1f}"):
    x = np.arange(len(groups))
    w = 0.8 / len(series)
    for i, s in enumerate(series):
        bars = ax.bar(x + (i - (len(series) - 1) / 2) * w, values[i], w, label=s, color=colors[i])
        for b, v in zip(bars, values[i]):
            ax.text(b.get_x() + b.get_width() / 2, b.get_height(), fmt.format(v), ha="center", va="bottom", fontsize=7)
    ax.set_xticks(x, groups)
    ax.set_ylabel(ylabel)
    if log:
        ax.set_yscale("log")
    ax.legend(frameon=False, fontsize=8)


# 1 storage size ---------------------------------------------------------------------------------
fig, ax = plt.subplots(figsize=(6.4, 3.3))
grouped(ax, [f"{s}\n({bench['sizes'][s]['rows']:,} rows)" for s in SIZES], [LAB[k] for k in KINDS],
        [[m(s, k, "size_bytes") / 1e6 for s in SIZES] for k in KINDS], [COL[k] for k in KINDS], "Disk space (MB)")
ax.set_title("Chart 1 - Storage size by technology and dataset size")
save(fig, "fig1_storage_size.png")

# 2 write / read ---------------------------------------------------------------------------------
fig, axs = plt.subplots(1, 2, figsize=(7.2, 3.3))
for ax, key, t in zip(axs, ["write", "read"], ["Write time (entire dataset)", "Read time (entire dataset)"]):
    grouped(ax, SIZES, [LAB[k] for k in KINDS], [[m(s, k, key) for s in SIZES] for k in KINDS],
            [COL[k] for k in KINDS], "milliseconds (mean of 5)", fmt="{:.0f}")
    ax.set_title(t)
fig.suptitle("Chart 2 - Write and read time", fontsize=10)
save(fig, "fig2_write_read.png")

# 3 query times at 100% ---------------------------------------------------------------------------
fig, ax = plt.subplots(figsize=(6.4, 3.4))
ops = [("search", "Search\n(device_id = X)"), ("filter", "Filter\n(3 conditions)"), ("aggregate", "Group-by +\n4 aggregates")]
grouped(ax, [o[1] for o in ops], [LAB[k] for k in KINDS], [[m("100%", k, o[0]) for o in ops] for k in KINDS],
        [COL[k] for k in KINDS], "milliseconds (log scale)", log=True)
ax.set_title("Chart 3 - Query time on the full dataset (97,285 rows)")
save(fig, "fig3_query_times.png")

# 4 scaling ----------------------------------------------------------------------------------------
fig, axs = plt.subplots(1, 4, figsize=(9.2, 2.9))
rows = [bench["sizes"][s]["rows"] for s in SIZES]
for ax, (key, t) in zip(axs, [("read", "Full read"), ("search", "Search"), ("filter", "Filter"), ("aggregate", "Aggregation")]):
    for k in KINDS:
        ax.plot(rows, [m(s, k, key) for s in SIZES], "o-", color=COL[k], label=LAB[k])
    ax.set_title(t)
    ax.set_xlabel("rows")
    ax.set_xticks(rows, [f"{r//1000}k" for r in rows])
    ax.set_yscale("log")
axs[0].set_ylabel("ms (log scale)")
axs[0].legend(frameon=False, fontsize=7)
fig.suptitle("Chart 4 - Scaling with dataset size (25 %, 50 %, 100 %)", fontsize=10)
save(fig, "fig4_scaling.png")

# 5 RAM ------------------------------------------------------------------------------------------------
fig, ax = plt.subplots(figsize=(6.4, 3.3))
ops = ["read", "search", "filter", "aggregate"]
grouped(ax, ["Full read", "Search", "Filter", "Aggregation"], [LAB[k] for k in KINDS],
        [[bench["sizes"]["100%"]["backends"][k]["ram"][o]["mean_mb"] for o in ops] for k in KINDS],
        [COL[k] for k in KINDS], "peak RAM increase (MB)")
ax.set_title("Chart 5 - Peak memory increase per operation (full dataset)")
save(fig, "fig5_ram.png")

# 6 load vs query -----------------------------------------------------------------------------------------
fig, ax = plt.subplots(figsize=(6.4, 3.3))
labels = ["CSV: load", "CSV: query\n(in memory)", "Parquet: load", "Parquet: query\n(in memory)", "SQLite: query\n(from disk)"]
b = bench["sizes"]["100%"]["backends"]
vals = [b["csv"]["read"]["mean_ms"], b["csv"]["inmem_filter"]["mean_ms"], b["parquet"]["read"]["mean_ms"],
        b["parquet"]["inmem_filter"]["mean_ms"], b["sqlite"]["filter"]["mean_ms"]]
cols = [COL["csv"], "#F3C873", COL["parquet"], "#7FB5DB", COL["sqlite"]]
bars = ax.bar(labels, vals, color=cols)
for bb, v in zip(bars, vals):
    ax.text(bb.get_x() + bb.get_width() / 2, v, f"{v:.1f}", ha="center", va="bottom", fontsize=8)
ax.set_ylabel("milliseconds (3-condition filter)")
ax.set_title("Chart 6 - Loading time vs. query execution time")
save(fig, "fig6_load_vs_query.png")

# 7 optimisation: sqlite indexes ---------------------------------------------------------------------------
q = opt["sqlite_indexes"]["queries"]
fig, ax = plt.subplots(figsize=(6.8, 3.4))
names = list(q)
grouped(ax, [n.replace(" (", "\n(").replace(" + ", " +\n") for n in names], ["no index (full scan)", "with indexes"],
        [[q[n]["before"]["mean_ms"] for n in names], [q[n]["after"]["mean_ms"] for n in names]], ["#C0504D", "#009E73"], "ms (mean of 5)")
for i, n in enumerate(names):
    ax.text(i, max(q[n]["before"]["mean_ms"], q[n]["after"]["mean_ms"]) * 1.12, f"{q[n]['speedup']:.1f}x", ha="center", fontsize=9, fontweight="bold")
ax.set_ylim(0, ax.get_ylim()[1] * 1.12)
ax.set_title("Chart 7 - Optimisation 1: SQLite indexes (before / after)")
save(fig, "fig7_opt_indexes.png")

# 8 optimisation: parquet pushdown ----------------------------------------------------------------------------
q = opt["parquet_pushdown"]["queries"]
fig, ax = plt.subplots(figsize=(7.0, 3.4))
names = list(q)
grouped(ax, [n.replace(" (", "\n(").replace(" + ", " +\n") for n in names],
        ["naive: read all, filter in pandas", "projection + predicate push-down", "+ partitioned by sensor_type"],
        [[q[n]["naive"]["mean_ms"] for n in names], [q[n]["pushdown"]["mean_ms"] for n in names],
         [q[n]["partitioned"]["mean_ms"] for n in names]], ["#C0504D", "#0072B2", "#56B4E9"], "ms (mean of 5)", fmt="{:.0f}")
ax.set_title("Chart 8 - Optimisation 2: Parquet projection, push-down and partitioning")
save(fig, "fig8_opt_parquet.png")

# 9 compression -----------------------------------------------------------------------------------------------------
c = opt["parquet_compression"]["codecs"]
fig, axs = plt.subplots(1, 3, figsize=(8.6, 3.0))
codecs = list(c)
for ax, (key, t, f) in zip(axs, [("size", "File size (MB)", lambda r: r["size_bytes"] / 1e6),
                                 ("write", "Write time (ms)", lambda r: r["write"]["mean_ms"]),
                                 ("read", "Read time (ms)", lambda r: r["read"]["mean_ms"])]):
    v = [f(c[k]) for k in codecs]
    bars = ax.bar(codecs, v, color=["#999999"] + ["#0072B2"] * (len(codecs) - 1))
    for bb, x in zip(bars, v):
        ax.text(bb.get_x() + bb.get_width() / 2, x, f"{x:.1f}" if key == "size" else f"{x:.0f}", ha="center", va="bottom", fontsize=7)
    ax.set_title(t)
    ax.tick_params(axis="x", rotation=40)
fig.suptitle("Chart 9 - Optimisation 3: Parquet compression codecs", fontsize=10)
save(fig, "fig9_opt_compression.png")

# 10 batch insert ------------------------------------------------------------------------------------------------------------------
bi = opt["batch_insert"]
fig, ax = plt.subplots(figsize=(6.4, 3.2))
labels = ["SQLite\none transaction\nper record", "SQLite\nsingle batch\ntransaction", "Parquet\nrewrite file", "CSV\nrewrite file"]
vals = [bi["sqlite_one_by_one"]["mean_ms"], bi["sqlite_batch"]["mean_ms"], bi["parquet_rewrite_batch"]["mean_ms"], bi["csv_rewrite_batch"]["mean_ms"]]
bars = ax.bar(labels, vals, color=["#C0504D", "#009E73", COL["parquet"], COL["csv"]])
for bb, v in zip(bars, vals):
    ax.text(bb.get_x() + bb.get_width() / 2, v, f"{v:.0f}", ha="center", va="bottom", fontsize=8)
ax.set_ylabel(f"ms to add {bi['n_new']:,} records")
ax.set_title("Chart 10 - Optimisation 4: batch insertion")
save(fig, "fig10_opt_insert.png")


# ============================ diagrams =========================================================================================
def box(ax, x, y, w, h, text, fc="#EAF1F8", ec="#2F5D8A", fs=8, bold=False):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.02,rounding_size=0.08", fc=fc, ec=ec, lw=1.2))
    ax.text(x + w / 2, y + h / 2, text, ha="center", va="center", fontsize=fs, fontweight="bold" if bold else "normal")


def arrow(ax, p, q, text=None, color="#444"):
    ax.add_patch(FancyArrowPatch(p, q, arrowstyle="-|>", mutation_scale=10, lw=1.1, color=color))
    if text:
        ax.text((p[0] + q[0]) / 2 + 0.05, (p[1] + q[1]) / 2 + 0.05, text, fontsize=6.5, color=color)


fig, ax = plt.subplots(figsize=(8.4, 5.6))
ax.set_xlim(0, 12)
ax.set_ylim(0, 8)
ax.axis("off")
box(ax, 0.2, 6.8, 2.3, 1.0, "Raw sensor CSV\n(102k rows, defects)", "#FFF4D6", "#B58900")
box(ax, 0.2, 5.4, 2.3, 0.9, "Preparation module\nvalidation.py\nvalidate - standardise - dedupe", "#E4F3E4", "#2E7D32")
box(ax, 3.2, 5.4, 2.4, 0.9, "Quality report +\nrejected_records.csv", "#FDECEA", "#B03A2E")
box(ax, 3.2, 6.8, 8.6, 1.0, "Interface layer: command-line interface (iotdms.cli)\nimport - search - filter - sort - aggregate - insert - update - delete - export - version - verify", "#EDE7F6", "#5E35B1", bold=True)
box(ax, 3.2, 3.9, 8.6, 1.0, "Application layer  -  DataManager (app.py)\nunified API - backend selection - write-through sync - input validation - dirty-state tracking", "#E3F2FD", "#1565C0", bold=True)
for i, (t, c) in enumerate([("CsvBackend\nreadings.csv\n(text, row-wise)", COL["csv"]), ("ParquetBackend\nreadings.parquet\n(columnar, zstd)", COL["parquet"]),
                            ("SqliteBackend\nreadings.db\n(B-tree + indexes)", COL["sqlite"])]):
    box(ax, 3.2 + i * 2.95, 2.0, 2.7, 1.2, t, fc=c + "33", ec=c, bold=False)
    arrow(ax, (4.55 + i * 2.95, 3.9), (4.55 + i * 2.95, 3.2))
box(ax, 0.2, 2.0, 2.6, 1.2, "Versioning (versioning.py)\nimmutable Parquet\nsnapshots + manifest.json", "#F3E5F5", "#7B1FA2")
box(ax, 0.2, 0.3, 5.4, 1.1, "Experiments: benchmark.py - optimize.py - memprobe.py\n(5 repetitions, 3 sizes, peak-RAM per fresh process)", "#FFF3E0", "#EF6C00")
box(ax, 6.2, 0.3, 5.6, 1.1, "Tests: pytest suite (20 test cases)\nimport - round-trip - search/filter - CRUD - invalid input - dupes - versions", "#E0F2F1", "#00796B")
arrow(ax, (1.35, 6.8), (1.35, 6.3), "read")
arrow(ax, (2.5, 5.85), (3.2, 5.85))
arrow(ax, (1.35, 5.4), (3.2, 4.5), "clean data")
arrow(ax, (7.5, 6.8), (7.5, 4.9))
arrow(ax, (3.2, 4.1), (2.0, 3.2), "snapshot")
ax.text(3.3, 1.55, "experiments and tests exercise all three backends through the application layer", fontsize=7, style="italic")
ax.set_title("Figure 1 - System architecture and information flow", fontsize=10)
save(fig, "diagram_architecture.png")

# data organisation ------------------------------------------------------------------------------------------------------------------------
fig, axs = plt.subplots(1, 3, figsize=(9.2, 4.2))
for ax in axs:
    ax.set_xlim(0, 4)
    ax.set_ylim(0, 6)
    ax.axis("off")
ax = axs[0]
ax.set_title("CSV  (readings.csv)", fontsize=9, color=COL["csv"])
box(ax, 0.1, 4.8, 3.8, 0.8, "header: reading_id,device_id,...", "#FFF4D6", COL["csv"], fs=7)
for i, t in enumerate(["1,DEV-035,vibration,C,3,2026-06-01 00:01:43,...", "2,DEV-100,vibration,A,5,2026-06-01 00:01:57,...", "3,DEV-031,temperature,B,5,...", "...  97,285 text lines"]):
    box(ax, 0.1, 3.8 - i * 0.9, 3.8, 0.7, t, "#FFFBEF", COL["csv"], fs=6)
ax.text(0.1, 0.1, "no types, no index:\nevery query parses the whole file", fontsize=7)
ax = axs[1]
ax.set_title("Parquet  (readings.parquet)", fontsize=9, color=COL["parquet"])
for g in range(3):
    ax.add_patch(FancyBboxPatch((0.1, 3.9 - g * 1.4 + 0.0), 3.8, 1.25, boxstyle="round,pad=0.02", fc="#EAF4FB", ec=COL["parquet"]))
    ax.text(0.2, 5.0 - g * 1.4, f"row group {g} (10,000 rows) + min/max statistics", fontsize=6)
    for c in range(5):
        ax.add_patch(plt.Rectangle((0.2 + c * 0.72, 4.05 - g * 1.4), 0.65, 0.7, fc="#BBD9EE", ec=COL["parquet"]))
        ax.text(0.2 + c * 0.72 + 0.32, 4.4 - g * 1.4, ["id", "dev", "type", "ts", "val"][c], ha="center", fontsize=6)
ax.text(0.1, 0.0, "column chunks, dictionary + zstd;\nfooter: schema & statistics ->\nrow-group skipping, column projection", fontsize=7)
ax = axs[2]
ax.set_title("SQLite  (readings.db)", fontsize=9, color=COL["sqlite"])
box(ax, 0.1, 3.9, 3.8, 1.6, "table readings\nB-tree on rowid = reading_id\n(whole rows stored on pages)", "#E4F5EE", COL["sqlite"], fs=7)
for i, t in enumerate(["idx_key  UNIQUE(device_id, sensor_type, timestamp)", "idx_type_bld  (sensor_type, building, value)", "idx_ts  (timestamp)", "idx_agg  (building, sensor_type, value, battery_pct)"]):
    box(ax, 0.1, 3.05 - i * 0.62, 3.8, 0.5, t, "#F4FBF8", COL["sqlite"], fs=5.8)
    arrow(ax, (1.0, 3.05 - i * 0.62 + 0.5), (1.0, 3.9), None, COL["sqlite"]) if i == 0 else None
ax.text(0.1, 0.0, "typed columns, CHECK/NOT NULL/PK,\nsecondary B-tree indexes, SQL engine", fontsize=7)
fig.suptitle("Figure 2 - How each technology organises the same logical table", fontsize=10)
save(fig, "diagram_data_organisation.png")
print("charts written to", OUT)
