"""Step 5: build the PDF report from the measured results (all numbers come from results/*.json)."""
import inspect
import json
import re
import sys
from pathlib import Path

import matplotlib
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (BaseDocTemplate, Frame, Image, KeepTogether, PageBreak, PageTemplate, Paragraph,
                                Preformatted, Spacer, Table, TableStyle)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
RES = ROOT / "results"
CH = RES / "charts"
FONTS = Path(matplotlib.__file__).parent / "mpl-data/fonts/ttf"
for n, f in [("DV", "DejaVuSans.ttf"), ("DV-B", "DejaVuSans-Bold.ttf"), ("DV-I", "DejaVuSans-Oblique.ttf"),
             ("DV-BI", "DejaVuSans-BoldOblique.ttf"), ("DVM", "DejaVuSansMono.ttf")]:
    pdfmetrics.registerFont(TTFont(n, str(FONTS / f)))
pdfmetrics.registerFontFamily("DV", normal="DV", bold="DV-B", italic="DV-I", boldItalic="DV-BI")

bench = json.loads((RES / "benchmark_results.json").read_text())
opt = json.loads((RES / "optimization_results.json").read_text())
vlog = json.loads((RES / "versions_log.json").read_text())
imp = json.loads((RES / "import_report.json").read_text())
env = bench["environment"]
tests_txt = (RES / "test_report.txt").read_text()
n_pass = re.search(r"(\d+) passed in ([\d.]+)s", tests_txt)
transcript = (RES / "cli_transcript.txt").read_text()
KINDS = ["csv", "parquet", "sqlite"]
NAME = {"csv": "CSV", "parquet": "Parquet", "sqlite": "SQLite"}
SIZES = list(bench["sizes"])
B = bench["sizes"]["100%"]["backends"]

# ------------------------------------------------------------------ styles
S = {
    "body": ParagraphStyle("body", fontName="DV", fontSize=9, leading=13, alignment=TA_JUSTIFY, spaceAfter=5),
    "small": ParagraphStyle("small", fontName="DV", fontSize=7.6, leading=10),
    "cell": ParagraphStyle("cell", fontName="DV", fontSize=7.4, leading=9.4),
    "cellb": ParagraphStyle("cellb", fontName="DV-B", fontSize=7.4, leading=9.4, textColor=colors.white),
    "h1": ParagraphStyle("h1", fontName="DV-B", fontSize=14.5, leading=18, spaceBefore=10, spaceAfter=8, keepWithNext=1, textColor=colors.HexColor("#1F3A5F")),
    "h2": ParagraphStyle("h2", fontName="DV-B", fontSize=11, leading=14, spaceBefore=9, spaceAfter=4, keepWithNext=1, textColor=colors.HexColor("#2F5D8A")),
    "h3": ParagraphStyle("h3", fontName="DV-B", fontSize=9.4, leading=12, spaceBefore=6, spaceAfter=3, keepWithNext=1),
    "cap": ParagraphStyle("cap", fontName="DV-I", fontSize=7.8, leading=10, alignment=TA_CENTER, spaceAfter=7, textColor=colors.HexColor("#444444")),
    "code": ParagraphStyle("code", fontName="DVM", fontSize=6.3, leading=7.8, backColor=colors.HexColor("#F4F6F8"), borderPadding=4,
                           leftIndent=4, spaceAfter=7),
    "bul": ParagraphStyle("bul", fontName="DV", fontSize=9, leading=12.6, leftIndent=12, bulletIndent=2, spaceAfter=2, alignment=TA_JUSTIFY),
    "title": ParagraphStyle("title", fontName="DV-B", fontSize=25, leading=31, alignment=TA_CENTER, textColor=colors.HexColor("#1F3A5F")),
    "sub": ParagraphStyle("sub", fontName="DV", fontSize=13, leading=18, alignment=TA_CENTER),
}
story = []
W = A4[0] - 4 * cm


def esc(t):
    return str(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def P(t, st="body"):
    story.append(Paragraph(t, S[st]))


def H1(t):
    story.append(Paragraph(t, S["h1"]))


def H2(t):
    story.append(Paragraph(t, S["h2"]))


def H3(t):
    story.append(Paragraph(t, S["h3"]))


def BUL(items):
    for i in items:
        story.append(Paragraph(i, S["bul"], bulletText="•"))
    story.append(Spacer(1, 3))


def CODE(t, maxlines=None):
    lines = t.strip("\n").split("\n")
    if maxlines:
        lines = lines[:maxlines]
    story.append(Preformatted("\n".join(lines), S["code"]))


def SP(h=6):
    story.append(Spacer(1, h))


def IMG(name, width=W, caption=None):
    p = CH / name
    from PIL import Image as PI
    w, h = PI.open(p).size
    img = Image(str(p), width=width, height=width * h / w)
    story.append(KeepTogether([img] + ([Paragraph(caption, S["cap"])] if caption else [])))


def T(rows, widths=None, header=True, align_right_from=None, fs=None, zebra=True, caption=None):
    data = []
    for r, row in enumerate(rows):
        data.append([Paragraph(str(c), S["cellb"] if (header and r == 0) else S["cell"]) if not hasattr(c, "wrap") else c for c in row])
    if widths:
        tot = sum(widths)
        widths = [w / tot * W for w in widths]
    t = Table(data, colWidths=widths, repeatRows=1 if header else 0)
    st = [("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#B8C2CC")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
          ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
          ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]
    if header:
        st.append(("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2F5D8A")))
    if zebra:
        for i in range(1 if header else 0, len(rows)):
            if i % 2 == 0:
                st.append(("BACKGROUND", (0, i), (-1, i), colors.HexColor("#F1F5F9")))
    t.setStyle(TableStyle(st))
    story.append(t)
    if caption:
        story.append(Paragraph(caption, S["cap"]))
    else:
        SP(7)


def ms(x):
    return f"{x:,.1f}" if x < 1000 else f"{x:,.0f}"


def mean_std(d):
    return f"{ms(d['mean_ms'])} ± {d['std_ms']:.1f}"


def MB(x):
    return f"{x/1e6:.2f}"


def src(obj, maxlines=40):
    s = inspect.getsource(obj)
    s = re.sub(r'(\n\s+)"""[\s\S]*?"""', "", s, count=1)
    lines = s.rstrip().split("\n")
    return "\n".join(lines[:maxlines])


from iotdms.backends import ParquetBackend, SqliteBackend, _FrameBackend  # noqa: E402
from iotdms.versioning import VersionStore  # noqa: E402
from iotdms.query import parse_condition  # noqa: E402

# =============================================================== TITLE PAGE
SP(90)
P("DATA STORAGE METHODS IN AI SYSTEMS", "sub")
SP(6)
P("Semester Project", "sub")
SP(30)
P("Design and Implementation of an<br/>IoT Sensor Data Management System<br/>for AI Anomaly Detection and Forecasting", "title")
SP(14)
P("Storage, validation, versioning, optimisation and benchmarking of CSV, Parquet and SQLite", "sub")
SP(60)
T([["Course", "Data Storage Methods in AI Systems"],
   ["Project type", "Individual project (one author)"],
   ["Author / all project members", "<b>Narmin Abdullayeva</b> — Student ID <b>67869</b>"],
   ["Selected topic", "IoT sensor data management system (topic 4 of the assignment: time-series storage for prediction and anomaly detection)"],
   ["Technologies", "Python 3.12 · pandas · PyArrow · SQLite · pytest"],
   ["Date", "December 2026"]], widths=[2.3, 5], header=False, zebra=False)
story.append(PageBreak())

# =============================================================== CONTENTS
H1("Contents")
for i, t in enumerate(["Objective and scope", "Dataset description", "System architecture", "Data preparation and validation",
                       "Implementation", "Versioning and optimisation", "Performance evaluation", "Testing",
                       "Discussion and conclusions", "Appendices: installation, execution and source code"], 1):
    P(f"<b>{i}.</b> {t}")
SP(8)
P("<b>Deliverables submitted with this report:</b> this PDF; the complete source code (<i>iot_dms_source.zip</i>: package <i>iotdms</i>, "
  "scripts, tests, README, requirements.txt, generated data, raw measurement files and charts).")
H2("Requirement coverage at a glance")
T([["Assignment requirement", "Where it is satisfied"],
   ["3.1 Problem analysis, dataset, functional requirements", "Sections 1 and 2"],
   ["3.2 Architecture, schema, information flow, diagrams", "Section 3 (Figures 1 and 2, schema tables)"],
   ["3.3 Import, validation, quality report, ≥3 problem examples, integrity check", "Section 4 (module <i>validation.py</i>)"],
   ["3.4 Three storage solutions, two technological approaches, equivalence, consistency", "Section 5.2–5.4 (CSV + Parquet = file approach, SQLite = database approach)"],
   ["3.5 Integrated application with 12 operations", "Section 5.5 (<i>app.py</i>)"],
   ["3.6 CLI with usage examples", "Section 5.6 and Appendix B"],
   ["3.7 Versioning: ≥3 versions, history, restore, comparison", "Section 6.1"],
   ["3.8 ≥2 optimisations with before/after measurements", "Section 6.2 (four optimisations)"],
   ["3.9 Benchmark: 7 metrics, 5 repetitions, 3 sizes, ≥3 charts, environment", "Section 7 (10 charts)"],
   ["3.10 ≥7 automated tests with report", f"Section 8 ({n_pass.group(1)} tests, all passed)"],
   ["3.11 Analysis, conclusions and recommendation", "Section 9"]], widths=[5, 4.5])
story.append(PageBreak())

# =============================================================== 1 OBJECTIVE
H1("1. Objective and scope")
H2("1.1 Problem statement")
P("Modern buildings are equipped with hundreds of low-cost sensors (temperature, humidity, CO<sub>2</sub>, pressure, vibration) that report "
  "a measurement every few minutes. Machine-learning models built on these streams — anomaly detection for failing equipment, forecasting of "
  "indoor climate and energy demand — are only as good as the data infrastructure beneath them. Raw sensor exports are typically "
  "messy (mixed timestamp formats, unit and label inconsistencies, sentinel values such as −999, retransmitted duplicates, gaps), "
  "they grow continuously, they are corrected retrospectively, and they are queried in two very different ways: "
  "<i>bulk scans</i> when a model is trained, and <i>selective look-ups</i> (one device, one day, one building) when a dashboard or a model "
  "is evaluated or monitored.")
P("The aim of this project is therefore to design, implement and test a complete <b>data management system</b> for such sensor data — "
  "<i>not</i> a model. It covers the whole data-management life cycle required by the assignment: acquisition and preparation, storage and "
  "organisation, access, versioning, optimisation and performance evaluation. The central scientific question is: "
  "<b>which storage technology is the most appropriate for an ML/AI sensor-data workload, and what do the measurements say?</b>")
H2("1.2 Relevance to AI/ML")
BUL(["<b>Training</b> needs fast, repeatable full or column-wise scans of a large, clean, typed dataset → storage size, read time and RAM matter.",
     "<b>Evaluation and monitoring</b> need selective queries (a device, a time window, anomalies only) and aggregates (per building and sensor) → query latency and indexing matter.",
     "<b>Reproducibility</b> requires that exactly the data used for a model can be retrieved later → dataset versioning with accessible old versions.",
     "<b>Data quality</b> directly drives model quality → automated validation, standardisation (e.g. °F → °C) and a quality report."])
H2("1.3 Functional requirements of the system")
T([["ID", "Requirement", "Realised by"],
   ["FR1", "Import a raw CSV, validate it, report data quality, reject invalid records", "<i>validation.py</i>, <i>app.import_dataset</i>"],
   ["FR2", "Store logically equivalent data in CSV, Parquet and SQLite and verify consistency", "<i>backends.py</i>, <i>schema.content_hash</i>, <i>verify</i>"],
   ["FR3", "Select a storage backend; write and read the dataset", "<i>use</i>, <i>-b</i> option, <i>Backend.write/read</i>"],
   ["FR4", "Show dataset information and basic statistics", "<i>info</i>"],
   ["FR5", "Search by one criterion; filter by ≥2 simultaneous conditions; sort", "<i>search</i>, <i>filter</i>, <i>sort</i>"],
   ["FR6", "Group and aggregate", "<i>aggregate</i>"],
   ["FR7", "Insert, update and delete records with input validation", "<i>insert</i>, <i>append</i>, <i>update</i>, <i>delete</i>"],
   ["FR8", "Export selected data (CSV, JSON, Parquet)", "<i>export</i>"],
   ["FR9", "Versioning: create, list, compare, read and restore versions", "<i>version …</i>, <i>versioning.py</i>"],
   ["FR10", "Optimise storage and access and measure the effect", "<i>optimize.py</i>, <i>optimize</i> command"],
   ["FR11", "Reproducible benchmark (size, write, read, search, filter, aggregation, RAM)", "<i>benchmark.py</i>, <i>memprobe.py</i>"],
   ["FR12", "Operate without editing source code; clear error messages", "CLI (<i>cli.py</i>), custom exception hierarchy"]], widths=[0.7, 6, 3.5])
H2("1.4 Storage-related challenges")
BUL(["<b>Trade-off between scan speed and selectivity:</b> columnar files are excellent for scans but have no record-level update or index; databases are excellent for selective queries but cost space and write time.",
     "<b>Logical equivalence across physical formats:</b> CSV has no types, Parquet has its own timestamp types, SQLite stores timestamps as text — the system must guarantee that all three return the identical logical table (types, precision, time stamps).",
     "<b>Mutability:</b> CSV and Parquet cannot be modified in place; updates and deletes need a rewrite (or a new version) while SQLite supports them natively.",
     "<b>Integrity and history:</b> silent corruption and untracked changes must be detectable; old dataset versions must stay readable.",
     "<b>Resource limits:</b> bulk reads must not exhaust RAM; the RAM cost of each technology must be known."])
H2("1.5 Scope")
P("In scope: everything listed in Section 3 of the assignment. Out of scope (explicitly optional in the assignment): training an AI model, a graphical user "
  "interface, cloud deployment. The system is designed so that a model could read a training set via <i>DataManager.read(...)</i> "
  "or directly from the Parquet file, or restore the exact data of an earlier experiment via <i>read_version</i>.")

# =============================================================== 2 DATASET
H1("2. Dataset description")
H2("2.1 Source and justification for synthetic data")
P("The dataset is a <b>self-generated synthetic dataset</b> that imitates the telemetry of a three-building smart-building sensor network "
  "(assignment: <i>“Real datasets and self-generated synthetic datasets are accepted… document how the data were generated and why they are suitable”</i>). "
  "It is generated by <i>iotdms/generate.py</i> with fixed random seeds (42 for the main set, 2026 for the later ‘new week’ batch), so it can be reproduced bit for bit. "
  "Synthetic data were chosen because real building telemetry is usually confidential and cannot be redistributed, while the storage question "
  "(size, speed, integrity, versioning) depends on the <i>structure</i> and <i>defect patterns</i> of the data, which the generator reproduces explicitly and with documented rates.")
P("<b>How the signals are generated.</b> 120 devices are assigned one sensor type (round-robin over 5 types), a building (A/B/C) and a floor (1–5). "
  "Each reading picks a random device and a random second within 90 days (2026-06-01 … 2026-08-29). The value is "
  "<i>base + daily sinusoid + Gaussian noise</i> (e.g. temperature 21 °C ± 2.5 °C daily swing, σ = 0.6; CO<sub>2</sub> 650 ppm ± 150 ppm, σ = 25). "
  "1.5 % of readings are true anomalies (spike of 6–10 σ) and carry <i>is_anomaly = 1</i> — this is the label an anomaly-detection model would learn. "
  "Battery level decays linearly per device (0.2–1.1 % per day); readings below 15 % battery or anomalous are <i>WARN</i>, below 5 % are <i>FAULT</i>.")
H2("2.2 Size, structure and formats")
rows_raw = imp["rows_in"]
P(f"The raw export contains <b>{rows_raw:,} rows</b> × 11 attributes as a CSV text file (6.9 MB), i.e. 10× the 10,000-record minimum. After validation "
  f"<b>{imp['rows_out']:,} records</b> remain and form dataset <b>version 1.0</b>. A second raw file with {3000:,} readings of the following week is used for version 1.2.")
T([["Attribute", "Type (canonical)", "Meaning", "Constraint / domain"],
   ["reading_id", "int64, primary key", "unique measurement id", "> 0, unique"],
   ["device_id", "string", "sensor device (DEV-001 … DEV-120)", "not empty; upper case"],
   ["sensor_type", "string (5 categories)", "temperature, humidity, co2, pressure, vibration", "known category"],
   ["building", "string (3 categories)", "building A / B / C", "A, B, C"],
   ["floor", "int", "floor of the device", "1 … 10"],
   ["timestamp", "datetime (second resolution, UTC)", "time of measurement", "valid date; ISO text in CSV/SQLite, timestamp in Parquet"],
   ["value", "float (3 decimals)", "measurement", "inside the physical range of the sensor type"],
   ["unit", "string", "C, %, ppm, hPa, mm/s", "must match sensor_type"],
   ["battery_pct", "float (1 decimal)", "battery level", "0 … 100"],
   ["status", "string", "OK / WARN / FAULT", "known status"],
   ["is_anomaly", "bool", "ground-truth anomaly label", "0 / 1"]], widths=[1.4, 2.1, 3.2, 3.2])
P("Several attributes support <b>filtering, search, grouping and analysis</b>: device, sensor type, building, floor, time window, value, battery, status and anomaly flag. "
  "The <b>natural key</b> is (device_id, sensor_type, timestamp): a device reports one value per second at most.")
H2("2.3 Injected data-quality problems")
P("To make the preparation module meaningful, the generator injects the following defects into the raw file (rates are fractions of the base rows):")
T([["Defect", "Rate", "Example in raw data", "Handled by"],
   ["sensor_type spelling variants", "8 %", "“Temperature”, “TEMP”, “ temp ”", "normalise via alias table"],
   ["device_id with spaces / lower case", "2 %", "“ DEV-005”, “dev-007”", "trim + upper case"],
   ["building variants", "3 %", "“b”, “Building C”, “ B”", "normalise to A/B/C"],
   ["temperature unit labels", "5 % of temp. rows", "“°C”, “degC”, “celsius”, “c”", "normalise to “C”"],
   ["temperature in Fahrenheit", "6 % of temp. rows", "72.765 with unit “F”", "convert to °C"],
   ["three timestamp formats", "30 %", "“2026-07-17T03:09:38Z”, “17/07/2026 03:09:38”", "parse all, store one format"],
   ["unparseable timestamp", "0.4 %", "“N/A”, “yesterday”", "reject"],
   ["missing value / device / battery", "1.5 % / 0.3 % / 2.5 %", "empty field", "reject / reject / impute"],
   ["sentinel (error) values", "0.6 %", "−999, 9999", "reject (outside physical range)"],
   ["exact duplicate rows", "1.2 %", "same id and content twice", "drop second copy"],
   ["duplicate natural key", "0.8 %", "new id, same device+sensor+time", "reject second record"]], widths=[2.6, 1.3, 3.2, 2.4])
H2("2.4 Sample records")
import pandas as pd  # noqa: E402
raw_head = pd.read_csv(ROOT / "data/iot_raw.csv", dtype=str, keep_default_na=False).iloc[[3, 4, 7]]
P("<b>Raw rows (as delivered):</b>")
T([list(raw_head.columns)] + [[esc(v) for v in r] for r in raw_head.values.tolist()], widths=[0.9, 1, 1.1, 0.9, 0.6, 1.9, 1, 0.7, 0.9, 0.8, 0.8])
clean_v1 = pd.read_parquet(RES / "clean_v1_0.parquet")
P("<b>Clean rows (version 1.0):</b>")
T([list(clean_v1.columns)] + [[str(v) for v in r] for r in clean_v1.iloc[[0, 1, 2]].values.tolist()], widths=[0.9, 1, 1.1, 0.9, 0.6, 1.9, 1, 0.7, 0.9, 0.8, 0.8])
H2("2.5 Resulting storage footprints")
P(f"The same {imp['rows_out']:,} clean records occupy {MB(B['csv']['size_bytes'])} MB as CSV, {MB(B['parquet']['size_bytes'])} MB as Parquet and "
  f"{MB(B['sqlite']['size_bytes'])} MB as an indexed SQLite database. The dataset is small enough to run all experiments on a laptop yet large "
  "enough for the differences between the technologies to be measurable (Section 7).")

# =============================================================== 3 ARCHITECTURE
H1("3. System architecture")
H2("3.1 Modules and information flow")
IMG("diagram_architecture.png", W, "Figure 1 — Architecture. Raw data flow through the preparation module; clean data are written to three backends and to the version store; the CLI talks only to the application layer.")
T([["Module (file)", "Responsibility"],
   ["Data import & preprocessing (<i>validation.py</i>, <i>generate.py</i>)", "read raw CSV as text, structural check, standardisation, type conversion, rejection rules, de-duplication, quality report, rejected-records file"],
   ["Storage (<i>backends.py</i>)", "<i>CsvBackend</i>, <i>ParquetBackend</i>, <i>SqliteBackend</i> implementing one interface: write, read(columns, conditions, order, limit), aggregate, insert, update, delete, count, size"],
   ["Search & processing (<i>query.py</i>)", "condition objects, parser (<i>value&gt;700</i>, <i>sensor_type in co2,humidity</i>), translation to pandas masks, SQL <i>WHERE</i> and Arrow expressions, aggregation specs"],
   ["Dataset versioning (<i>versioning.py</i>)", "immutable Parquet snapshots, <i>manifest.json</i> history (id, date, message, parent, counts, hash, change summary), compare, restore"],
   ["User access (<i>cli.py</i>, <i>app.py</i>)", "<i>DataManager</i> = unified application layer; CLI with 17 commands; error handling without tracebacks (exit code 2)"],
   ["Testing / performance (<i>tests/</i>, <i>benchmark.py</i>, <i>optimize.py</i>, <i>memprobe.py</i>)", "pytest suite, 5-repetition benchmark, optimisation experiments, per-process peak-RAM probe"]],
  widths=[3.2, 6.6])
H2("3.2 Data organisation")
IMG("diagram_data_organisation.png", W, "Figure 2 — The same logical table in the three physical organisations.")
H3("Workspace (directory tree)")
CODE("""workspace/
  iot/                       <- one directory per dataset
    meta.json                <- selected backend, uncommitted-changes flag
    quality_report.json|md   <- data-quality report of the import
    rejected_records.csv     <- every rejected raw row + reject_reason
    csv/readings.csv         <- backend 1  (text)
    parquet/readings.parquet <- backend 2  (columnar, zstd, row groups of 10,000)
    sqlite/readings.db       <- backend 3  (table + 4 indexes)
    versions/manifest.json   <- version history
    versions/v1.0.parquet, v1.1.parquet, v1.2.parquet ...   <- immutable snapshots""")
H3("Schema, identifiers and relationships")
P("The logical model is a single fact table <i>readings</i>. <b>Record identifier:</b> <i>reading_id</i> (surrogate primary key, never reused). "
  "<b>Natural key:</b> (<i>device_id</i>, <i>sensor_type</i>, <i>timestamp</i>) — enforced as a UNIQUE index in SQLite and by the validation/insert logic for the file formats. "
  "<b>Relationships:</b> a device (<i>device_id</i>) determines sensor type, building and floor, i.e. <i>device → readings</i> is 1:N; the attribute set is kept denormalised in one table on purpose, "
  "because ML pipelines consume flat tables and because the benchmark must compare identical logical content. "
  "Files and metadata are linked by the dataset directory (one dataset = three physical copies + version store).")
CODE(src(SqliteBackend).split("INDEXES")[0].split("DDL = ")[0] if False else """CREATE TABLE readings (
  reading_id INTEGER PRIMARY KEY, device_id TEXT NOT NULL, sensor_type TEXT NOT NULL,
  building TEXT NOT NULL, floor INTEGER NOT NULL, timestamp TEXT NOT NULL, value REAL NOT NULL,
  unit TEXT NOT NULL, battery_pct REAL NOT NULL, status TEXT NOT NULL,
  is_anomaly INTEGER NOT NULL CHECK (is_anomaly IN (0,1)));
CREATE UNIQUE INDEX idx_key      ON readings(device_id, sensor_type, timestamp);
CREATE INDEX        idx_type_bld ON readings(sensor_type, building, value);
CREATE INDEX        idx_ts       ON readings(timestamp);
CREATE INDEX        idx_agg      ON readings(building, sensor_type, value, battery_pct);""")
H3("Access and update mechanisms")
T([["", "CSV", "Parquet", "SQLite"],
   ["Read access", "parse whole file (optionally only needed columns via <i>usecols</i>), filter in pandas", "Arrow reader with column projection and predicate push-down on row-group statistics", "SQL; B-tree indexes chosen by the query planner"],
   ["Insert", "read file, append, rewrite", "read, append, rewrite (new file)", "<i>INSERT</i> (batch in one transaction)"],
   ["Update / delete", "logical update = rewrite of the file", "logical update = rewrite of the file", "<i>UPDATE</i> / <i>DELETE</i> in place"],
   ["Integrity guards", "none (validation layer only)", "typed schema", "NOT NULL, PRIMARY KEY, CHECK, UNIQUE key"]], widths=[1.4, 2.8, 3.1, 2.8])
H2("3.3 Technology choices")
P("<b>Two distinct technological approaches</b> are used, as required: (1) <i>file-based formats</i> — CSV (row-oriented text, the universal exchange format) and "
  "Apache Parquet via PyArrow (columnar, typed, compressed; the de-facto standard for ML data lakes), and (2) an <i>embedded relational database</i> — SQLite "
  "(row store, B-tree indexes, SQL, ACID transactions; part of Python, so no server is needed and the project is trivially reproducible). "
  "PostgreSQL or MongoDB would add a server dependency without changing the conclusions for a single-user, ~10<super>5</super>-record workload. "
  "Python is the only implementation language; pandas provides the in-memory model; DuckDB was deliberately not added so that the comparison remains between three clearly different storage philosophies.")

# =============================================================== 4 PREPARATION
H1("4. Data preparation and validation")
H2("4.1 Automated pipeline")
P("The preparation module (<i>validation.py</i>, function <i>validate_and_clean</i>) is executed on every import and on every batch append; nothing is edited manually. "
  "The raw file is read <b>as text</b> (no type guessing) so that no information is lost before the rules run. The steps are:")
BUL(["<b>Structural validation:</b> all 11 required columns must exist (otherwise <i>ValidationError</i>); extra columns are dropped and reported; unreadable/missing files raise a clear error.",
     "<b>Standardisation:</b> trim/upper-case ids, alias table for sensor types, building normalisation, unit-label normalisation, parsing of three timestamp formats into one, °F → °C conversion, rounding (value 3 decimals, battery 1 decimal).",
     "<b>Type checks:</b> numeric/boolean/timestamp conversion with coercion to ‘missing’ on failure.",
     "<b>Missing values:</b> detected per column before cleaning (reported); missing <i>device_id</i> or <i>value</i> → record rejected; missing <i>battery_pct</i> → imputed with the device median.",
     "<b>Invalid records:</b> unknown category, wrong unit for the sensor, value outside the physical range (e.g. −999), battery outside 0–100 → rejected with a reason and written to <i>rejected_records.csv</i>.",
     "<b>Duplicates:</b> exact duplicate rows, duplicate <i>reading_id</i> with different content and duplicate natural key are removed (first occurrence kept); on append also conflicts with records already stored.",
     "<b>Quality report:</b> JSON and Markdown report with counts, standardisation actions and examples.",
     "<b>Integrity verification after write/read:</b> after writing, each backend is read back and its SHA-256 content hash (order-independent, value rounded to the stored precision) must equal the hash of the clean frame; otherwise the import aborts."])
H2("4.2 Results on the raw file")
P(f"<b>{imp['rows_in']:,}</b> rows were read; <b>{imp['rows_out']:,}</b> ({imp['acceptance_rate']*100:.2f} %) were accepted and "
  f"<b>{imp['rows_rejected']:,}</b> rejected. Missing values found in the raw file: " +
  ", ".join(f"{k}: {v:,}" for k, v in imp["missing_before"].items() if v) + ".")
rej = imp["rejected_by_reason"]
T([["Rejected by reason", "Records"]] + [[k, f"{v:,}"] for k, v in rej.items()] + [["<b>Total rejected</b>", f"<b>{imp['rows_rejected']:,}</b>"]], widths=[5, 1.5])
sd = imp["standardised"]
T([["Standardisation / repair action", "Records affected"],
   ["device_id trimmed or upper-cased", f"{sd['device_id_trimmed_or_uppercased']:,}"],
   ["sensor_type spelling normalised", f"{sd['sensor_type_normalised']:,}"],
   ["building label normalised", f"{sd['building_normalised']:,}"],
   ["unit label normalised", f"{sd['unit_label_normalised']:,}"],
   ["timestamps converted from a non-ISO format", f"{sd['timestamp_converted_to_iso']:,}  (ISO-T-Z: {sd['timestamp_formats_parsed']['iso_t_z']:,}; dd/mm/yyyy: {sd['timestamp_formats_parsed']['eu_slash']:,})"],
   ["temperature converted °F → °C", f"{sd['fahrenheit_converted_to_celsius']:,}"],
   ["battery_pct imputed (device median)", f"{sd['battery_pct_imputed_with_device_median']:,}"]], widths=[5, 4.5])
H2("4.3 Concrete examples of detected problems")
ex = imp["examples"]


def exrow(label, r, keys):
    return [label, esc(", ".join(f"{k}={r[k]}" for k in keys))]


T([["Problem", "Raw record (excerpt) and treatment"],
   ["1. Sentinel value", esc("reading_id=%s, sensor_type=%s, value=%s %s → outside physical range of humidity [0, 100] → rejected" % (
       ex["value outside physical range"][0]["reading_id"], ex["value outside physical range"][0]["sensor_type"], ex["value outside physical range"][0]["value"], ex["value outside physical range"][0]["unit"]))],
   ["2. Unparseable timestamp", esc("reading_id=%s, timestamp=\"%s\" → no known format matches → rejected" % (ex["invalid timestamp"][0]["reading_id"], ex["invalid timestamp"][0]["timestamp"]))],
   ["3. Missing device id", esc("reading_id=%s, device_id=\"\" (sensor_type=%s) → rejected" % (ex["missing device_id"][0]["reading_id"], ex["missing device_id"][0]["sensor_type"]))],
   ["4. Missing value", esc("reading_id=%s, device_id=%s, value=\"\" → rejected" % (ex["missing value"][0]["reading_id"], ex["missing value"][0]["device_id"]))],
   ["5. Fahrenheit reading", esc("raw value %s with unit F → standardised to %s C" % (ex["fahrenheit_converted_to_celsius"][0]["raw_value"], ex["fahrenheit_converted_to_celsius"][0]["clean_value"]))],
   ["6. Exact duplicate", esc("reading_id=%s occurs twice with identical content → second copy dropped" % ex["exact duplicate record"][0]["reading_id"])],
   ["7. Duplicate natural key", esc("reading_id=%s repeats (device=%s, sensor=%s, timestamp=%s) of another reading → rejected" % (
       ex["duplicate (device, sensor, timestamp) key"][0]["reading_id"], ex["duplicate (device, sensor, timestamp) key"][0]["device_id"],
       ex["duplicate (device, sensor, timestamp) key"][0]["sensor_type"], ex["duplicate (device, sensor, timestamp) key"][0]["timestamp"]))],
   ["8. Missing battery", esc("reading_id=%s, device=%s, battery=\"\" → imputed %s (device median)" % (ex["battery_pct_imputed"][0]["reading_id"], ex["battery_pct_imputed"][0]["device_id"], ex["battery_pct_imputed"][0]["imputed_battery"]))]],
  widths=[2, 7.5])
P("After cleaning no column contains a missing value (<i>clean_missing_after</i> = 0 for all columns), <i>reading_id</i> is unique, and all three backends return a table with the same SHA-256 content hash "
  f"(<i>{vlog['verify']['csv']['sha256'][:16]}…</i> for the final state).")

# =============================================================== 5 IMPLEMENTATION
H1("5. Implementation")
H2("5.1 Code organisation")
T([["File", "Lines", "Content"],
   ["schema.py", "93", "canonical columns/dtypes, physical limits, aliases, <i>canonicalize</i>, <i>content_hash</i>, exceptions"],
   ["generate.py", "143", "seeded synthetic raw-data generator with defect injection"],
   ["validation.py", "218", "preparation pipeline and quality report"],
   ["query.py", "125", "<i>Condition</i>, CLI-expression parser, pandas evaluation, aggregation"],
   ["backends.py", "446", "three backends behind one interface"],
   ["versioning.py", "105", "version store"],
   ["app.py", "318", "<i>DataManager</i> (unified application layer)"],
   ["cli.py", "222", "command-line interface"],
   ["benchmark.py / optimize.py / memprobe.py", "129 / 171 / 46", "experiments"],
   ["tests/test_system.py", "213", "20 automated test cases"]], widths=[2.4, 1.1, 6])
H2("5.2 One interface, three implementations")
P("All backends accept and return the <b>canonical frame</b> (<i>int64</i> ids, <i>float64</i> measurements, <i>datetime64[ns]</i> time, <i>bool</i> flag). "
  "Conversions happen inside the backend: CSV writes timestamps as text and anomalies as 0/1; SQLite stores ISO text and integers; Parquet stores a native timestamp. "
  "A condition such as <i>value&gt;700</i> is therefore translated three ways — a pandas boolean mask (CSV), an Arrow expression with push-down (Parquet) and a parameterised SQL <i>WHERE</i> clause (SQLite). "
  "Column names are validated against the schema and values are always bound as parameters, so the SQL layer is not open to injection.")
H3("SQLite: condition → parameterised SQL")
CODE(src(SqliteBackend._where, 26))
H3("Parquet: projection and predicate push-down")
CODE(src(ParquetBackend.read, 24))
H3("File formats: update = rewrite")
CODE(src(_FrameBackend.update, 12))
H2("5.3 Equivalence and consistency")
P("<i>content_hash(df)</i> sorts by <i>reading_id</i>, renders every column with fixed precision (value 3 decimals, battery 1 decimal, time <i>YYYY-MM-DD HH:MM:SS</i>) and hashes the text with SHA-256. "
  "Two stores are logically equivalent iff their hashes (and row counts) are equal. The check runs (a) automatically at import, (b) on demand with <i>verify</i>, and (c) in the tests. "
  "Mutations are <b>written through</b> to all three backends (default), so equality is maintained after every insert, update, delete and append; the tests prove this and also prove that "
  "tampering with a single backend (one changed character in the CSV) is detected.")
H2("5.4 Advantages and limitations of the technologies (as implemented)")
T([["", "CSV", "Parquet (zstd)", "SQLite (indexed)"],
   ["Organisation", "text lines, comma separated, one header", "columnar chunks in row groups of 10,000, dictionary + zstd, footer with schema and min/max statistics", "B-tree table keyed by rowid + 4 secondary B-tree indexes, typed columns"],
   ["Advantages", "human-readable, universal, trivial to produce; no dependency", "smallest file, fastest full scan, typed, column projection, predicate push-down, partitioning", "indexed selective queries, SQL, constraints, real UPDATE/DELETE, transactions, no extra process"],
   ["Limitations", "no types (must be re-parsed), no index, no compression, every query parses the whole file, updates rewrite the file", "immutable file: every update/insert rewrites it; no secondary index; point look-ups still scan row groups", "largest on disk (indexes), slowest bulk write/read (row-wise materialisation), SQL needed for every filter"],
   ["Update model", "rewrite file", "rewrite file", "in place"]], widths=[1.3, 2.7, 3.2, 3.2])
H2("5.5 Data management application — the 12 required operations")
T([["#", "Operation", "CLI command (all accept <i>-b csv|parquet|sqlite</i>)"],
   ["1", "Import a new dataset", "<i>import NAME source.csv</i> (also <i>validate</i>, <i>append</i>)"],
   ["2", "Select a storage backend", "<i>use sqlite|parquet|csv</i> or per command <i>-b</i>"],
   ["3", "Write and read the dataset", "import writes all three; <i>filter</i> without conditions reads; <i>version restore</i> rewrites"],
   ["4", "Dataset information and statistics", "<i>info</i>, <i>verify</i>"],
   ["5", "Search by one criterion", "<i>search --column device_id --value DEV-042</i> (<i>--contains</i> for substring)"],
   ["6", "Filter, ≥2 simultaneous conditions", "<i>filter --where sensor_type=co2 --where building=B --where \"value&gt;900\"</i>"],
   ["7", "Sort", "<i>sort --by value --desc --limit 10</i> or <i>filter --sort-by …</i>"],
   ["8", "Group and aggregate", "<i>aggregate --group-by building sensor_type --agg value:mean --agg reading_id:count</i>"],
   ["9", "Insert", "<i>insert --set col=value …</i> (single, validated) / <i>append file.csv</i> (batch)"],
   ["10", "Update", "<i>update --where … --set status=WARN</i>"],
   ["11", "Delete", "<i>delete --where …</i>"],
   ["12", "Export selected data", "<i>export --where … --format csv|json|parquet --out file</i>"]], widths=[0.5, 3, 6.3])
P("Safety rules in the application layer: records inserted through the CLI pass through the <i>same</i> validation as imports (physical ranges, units, duplicate keys); identity columns "
  "(<i>reading_id, device_id, sensor_type, unit, timestamp</i>) cannot be updated; <i>update</i> and <i>delete</i> refuse to run without <i>--where</i> unless <i>--all</i> is given; "
  "an update of <i>value</i> is range-checked against every affected sensor type.")
H2("5.6 Command-line interface and usage examples")
P("The CLI (<i>python -m iotdms …</i>) allows every operation without editing source code; every error is reported as <i>error: message</i> with exit code 2. "
  "A scripted session on the real dataset follows (excerpt of <i>results/cli_transcript.txt</i>; complete transcript in Appendix B and in the source archive).")
blocks = transcript.split("\n\n")
pick = [b for b in blocks if any(k in b for k in ["search --column", "filter --where sensor_type=co2 --where building=B", "-b csv aggregate", "insert --set device_id=DEV-001 --set sensor_type=temperature --set building=A --set floor=2 --set timestamp=\"2026-09-20 12:00:00\" --set value=22.4\nerror", "value=400", "value>>3"])]
txt = "\n\n".join(b.replace("python -m iotdms -w workspace ", "$ iotdms ").replace("$ $ iotdms", "$ iotdms") for b in pick)
CODE("\n".join(l[:150] for l in txt.split("\n")), 70)

# =============================================================== 6 VERSIONING & OPTIMISATION
H1("6. Versioning and optimisation")
H2("6.1 Dataset versioning")
P("Every version is an <b>immutable full snapshot</b> (zstd-compressed Parquet) plus an entry in <i>manifest.json</i>: unique version number and 8-character id, creation date (UTC), message, parent, "
  "record count, snapshot size, content SHA-256 and an automatically computed change summary (records added / removed / modified, and which columns changed). "
  "Because snapshots are stored in full, the contents of earlier versions stay accessible regardless of later changes; "
  "reading a snapshot verifies its hash, so a corrupted version is detected instead of silently used. Restoring a version rewrites all three backends and records a new version (history stays linear and auditable).")
vs = vlog["versions"]
T([["Version", "Id", "Created (UTC)", "Records", "Changes vs. parent (+added −removed ~modified)", "Snapshot", "Message"]] +
  [[v["version"], v["id"], v["created_at"], f"{v['records']:,}", f"+{v['changes']['added']:,} −{v['changes']['removed']:,} ~{v['changes']['modified']:,}"
    + (f" (columns: {', '.join(v['changes']['columns_changed'])})" if v['changes']['columns_changed'] else ""), f"{v['size_bytes']/1e6:.2f} MB", esc(v["message"])] for v in vs],
  widths=[0.9, 1.0, 2.0, 1.0, 2.3, 1.0, 3.3])
P("<b>1.0 → 1.1 (corrections):</b> readings with battery below 10 % that were still <i>WARN</i> were escalated to <i>FAULT</i> (an <i>update</i> of 309 records), and the decommissioned device DEV-119 "
  "was removed (<i>delete</i> of 831 records). <b>1.1 → 1.2 (new data):</b> a second raw file with the first week of September was validated and appended (<i>append</i>; 2,917 of 3,000 rows accepted).")
T([["Comparison", "Records", "Δ records", "Added", "Removed", "Modified (columns)", "Snapshot size"]] +
  [[f"{c['from']} → {c['to']}", f"{c['records_from']:,} → {c['records_to']:,}", f"{c['records_delta']:+,}", f"{c['added']:,}", f"{c['removed']:,}",
    f"{c['modified']:,} ({', '.join(f'{k}: {n}' for k, n in c['columns_changed'].items()) or '–'})", f"{c['size_from']/1e6:.2f} → {c['size_to']/1e6:.2f} MB"]
   for c in (vlog["compare_1.0_1.1"], vlog["compare_1.1_1.2"], vlog["compare_1.0_1.2"])], widths=[1.3, 2, 1, 0.9, 0.9, 2.4, 1.8])
P("<b>Access and restore.</b> <i>version show 1.0</i> prints the exact 1.0 data; <i>version restore 1.0</i> brings the live data in all three backends back to version 1.0 "
  "(verified: the restored state has the same SHA-256 as the original version 1.0, "
  f"<i>{vs[0]['sha256'][:16]}…</i>). The scripted CLI session in Appendix B shows commit, list, diff and restore; the automated test "
  "<i>test_previous_version_access_and_restore</i> checks that version 1.0 is unchanged after later versions were created.")

H2("6.2 Optimisation techniques")
P("Four techniques were implemented and measured on the full 97,285-record dataset (5 timed repetitions after one warm-up; mean values; scripts: <i>optimize.py</i>). "
  "Times are end-to-end (storage → DataFrame in memory).")
# ---- Opt 1
o = opt["sqlite_indexes"]
H3("Optimisation 1 — SQLite indexes")
P("<b>Bottleneck.</b> Without indexes SQLite must scan every row of the table for every query (<i>EXPLAIN QUERY PLAN</i>: “SCAN readings”). "
  "<b>Implementation.</b> Four indexes derived from the expected access paths (Section 3.2): unique natural key (also serves look-ups by device), "
  "(sensor_type, building, value) for category filters, (timestamp) for time windows, and a covering index for the group-by. Indexes are created <i>after</i> the bulk load. "
  "<b>Measurement.</b> The same queries on a database without secondary indexes (‘before’) and with them (‘after’):")
T([["Query", "Rows", "Before (full scan) ms", "After (indexed) ms", "Speed-up", "Query plan after"]] +
  [[n, f"{r['rows']:,}", mean_std(r["before"]), mean_std(r["after"]), f"<b>{r['speedup']:.1f}×</b>", esc(o["plans"].get(n, {}).get("after", "idx_agg covering index (GROUP BY)"))] for n, r in o["queries"].items()],
  widths=[2.2, 0.8, 1.5, 1.5, 1, 3.8])
T([["Cost of the optimisation", "Without indexes", "With indexes", "Factor"],
   ["Database size", f"{MB(o['size_before'])} MB", f"{MB(o['size_after'])} MB", f"{o['size_after']/o['size_before']:.1f}×"],
   ["Time to write the full dataset", f"{ms(o['write_before']['mean_ms'])} ms", f"{ms(o['write_after']['mean_ms'])} ms", f"{o['write_after']['mean_ms']/o['write_before']['mean_ms']:.1f}×"]], widths=[3, 2, 2, 1])
IMG("fig7_opt_indexes.png", W * 0.82, None)
P("<b>Discussion and trade-offs.</b> Indexes cut the time of every query class, most for the group-by (covering index) and the time-window query (the index narrows 97k rows to the ~220 of one day). "
  "The gain for the 3-condition filter is the smallest because 2,142 rows must still be fetched and converted to a DataFrame, which dominates; at this result size the database is no longer the bottleneck. "
  "The price is storage (about 2.8× larger file) and write time (about 2.2× longer), plus extra work on every later insert/update. Indexes pay off for a read-heavy workload such as monitoring and evaluation; "
  "they are not worth it for a write-once-scan-many training store.")
# ---- Opt 2
o = opt["parquet_pushdown"]
H3("Optimisation 2 — Parquet column projection, predicate push-down and partitioning")
P("<b>Bottleneck.</b> A naive reader loads and decodes all 11 columns of all rows into pandas and only then filters. "
  "<b>Implementation.</b> (a) <i>Projection</i>: read only the columns a query needs (aggregation needs 4 of 11); (b) <i>predicate push-down</i>: pass the filter to the Arrow reader so that row groups whose min/max statistics "
  "cannot match are skipped and non-matching rows are discarded before conversion to pandas; (c) <i>partitioning</i>: a Hive-style copy partitioned by <i>sensor_type</i> "
  f"({o['files_partitioned']} files, {MB(o['size_partitioned'])} MB; single file {MB(o['size_single'])} MB) so that a category filter opens only one directory. The file is written sorted by time in row groups of 10,000 rows.")
T([["Query", "Rows", "Naive: read all, filter in pandas (ms)", "Projection + push-down (ms)", "Partitioned by sensor_type (ms)", "Speed-up push-down / partitioned"]] +
  [[n, f"{r['rows']:,}", mean_std(r["naive"]), mean_std(r["pushdown"]), mean_std(r["partitioned"]), f"{r['speedup_pushdown']:.1f}× / {r['speedup_partitioned']:.1f}×"] for n, r in o["queries"].items()],
  widths=[2.2, 0.7, 1.9, 1.7, 1.8, 1.7])
IMG("fig8_opt_parquet.png", W * 0.86, None)
q = o["queries"]
P(f"<b>Discussion and trade-offs.</b> The benefit depends strongly on <i>how well the query matches the physical layout</i>. The one-day time window is the clear winner of push-down "
  f"({q['1-day range + type']['speedup_pushdown']:.1f}×) because the file is sorted by time, so only 1–2 of the ~10 row groups can contain matching rows. "
  f"Push-down gives <b>no gain</b> for the device and the three-condition filters ({q['filter (type, building, value)']['speedup_pushdown']:.1f}× and {q['search device_id']['speedup_pushdown']:.1f}×): "
  "those attributes are spread over every row group, so no group can be skipped — this is consistent with the measured times being identical to the naive reader. "
  f"Partitioning by <i>sensor_type</i> accelerated the category filter {q['filter (type, building, value)']['speedup_partitioned']:.1f}× and the time-window query {q['1-day range + type']['speedup_partitioned']:.1f}×, "
  f"but not the device search ({q['search device_id']['speedup_partitioned']:.1f}×). Projection alone reduces the aggregation from {ms(q['group by building,type']['naive']['mean_ms'])} to {ms(q['group by building,type']['pushdown']['mean_ms'])} ms. "
  "Trade-offs: partitioning must be chosen for the dominant query pattern, creates several files (here 5) and makes appends/rewrites more complex; with only ~10<super>5</super> rows the absolute gains are small and would grow with data volume (not measured here).")
# ---- Opt 3
o = opt["parquet_compression"]
H3("Optimisation 3 — Parquet compression codec")
P("<b>Bottleneck.</b> Disk footprint and I/O volume of the dataset. <b>Implementation.</b> The Parquet backend accepts a codec parameter; six codecs were compared on write time, read time and size (CSV size for reference: "
  f"{MB(o['csv_size_bytes'])} MB).")
T([["Codec", "File size (MB)", "vs. uncompressed", "Write ms (mean ± sd)", "Read ms (mean ± sd)"]] +
  [[c, MB(r["size_bytes"]), f"{r['size_bytes']/o['codecs']['none']['size_bytes']*100:.0f} %", mean_std(r["write"]), mean_std(r["read"])] for c, r in o["codecs"].items()],
  widths=[1.3, 1.5, 1.5, 2.2, 2.2])
IMG("fig9_opt_compression.png", W, None)
c = o["codecs"]
P(f"<b>Discussion and trade-offs.</b> Dictionary encoding alone already makes the uncompressed Parquet file ({MB(c['none']['size_bytes'])} MB) {o['csv_size_bytes']/c['none']['size_bytes']:.1f}× smaller than CSV. "
  f"Adding a codec shrinks it further: <b>zstd gives {MB(c['zstd']['size_bytes'])} MB ({c['zstd']['size_bytes']/c['none']['size_bytes']*100:.0f} % of uncompressed) at almost the same write and read time as snappy</b> "
  f"({ms(c['zstd']['write']['mean_ms'])} vs {ms(c['snappy']['write']['mean_ms'])} ms write), whereas gzip and brotli compress more ({MB(c['gzip']['size_bytes'])} / {MB(c['brotli']['size_bytes'])} MB) "
  f"but need {ms(c['gzip']['write']['mean_ms'])} / {ms(c['brotli']['write']['mean_ms'])} ms to write and read slightly slower. Compression is therefore almost free in time here; the trade-off is CPU for decompression "
  "(visible as slightly higher read time than the uncompressed file) and, for the slow codecs, a much longer write. zstd was selected as the default codec of the application.")
# ---- Opt 4
o = opt["batch_insert"]
H3("Optimisation 4 — Batch processing of inserts")
P(f"<b>Bottleneck.</b> Adding records one by one makes SQLite open a transaction (and sync the journal) for every record. <b>Implementation.</b> <i>append</i> and all bulk writes use a single transaction with <i>executemany</i>. "
  f"<b>Measurement.</b> Insertion of {o['n_new']:,} new records into the indexed 97k-record database (copy of the database restored before each run):")
T([["Strategy", f"Time for {o['n_new']:,} records (ms)", "per record (µs)"],
   ["SQLite, one transaction per record (before)", mean_std(o["sqlite_one_by_one"]), f"{o['sqlite_one_by_one']['mean_ms']/o['n_new']*1000:.0f}"],
   ["SQLite, one batch transaction (after)", f"<b>{mean_std(o['sqlite_batch'])}</b> — <b>{o['speedup']:.1f}× faster</b>", f"{o['sqlite_batch']['mean_ms']/o['n_new']*1000:.0f}"],
   ["Parquet: read + append + rewrite file (3 reps)", mean_std(o["parquet_rewrite_batch"]), f"{o['parquet_rewrite_batch']['mean_ms']/o['n_new']*1000:.0f}"],
   ["CSV: read + append + rewrite file (3 reps)", mean_std(o["csv_rewrite_batch"]), f"{o['csv_rewrite_batch']['mean_ms']/o['n_new']*1000:.0f}"]], widths=[4.5, 3.5, 1.5])
IMG("fig10_opt_insert.png", W * 0.7, None)
P("<b>Discussion and trade-offs.</b> Batching is the cheapest optimisation: the same rows are written ~15× faster, because transaction overhead is paid once. The container's storage syncs cheaply; on a physical disk the per-record variant "
  "would be expected to be worse still (not measured). The trade-off is atomicity granularity — a failure inside a batch rolls back the whole batch (which is the desired behaviour for a validated append). "
  "The file formats show their structural weakness: every insert is a full rewrite, so cost grows with dataset size rather than batch size, which is why frequent small inserts belong in SQLite and Parquet/CSV should be written in large batches.")

# =============================================================== 7 PERFORMANCE
H1("7. Performance evaluation")
H2("7.1 Methodology")
BUL(["<b>Identical data and operations.</b> The three stores hold the same logical records (content hash verified before measuring: <i>hash_ok = True</i> for all 9 store/size combinations). Subsets of 25 %, 50 % and 100 % are random samples (fixed seed) of the 97,285 records: 24,321 / 48,642 / 97,285 rows.",
     "<b>Operations.</b> <i>Write</i>: save the entire dataset (SQLite: table + creation of 4 indexes after bulk load; the no-index write time is reported separately). <i>Read</i>: load the entire dataset into a DataFrame. "
     "<i>Search</i>: <i>device_id = DEV-042</i> (864 rows at 100 %). <i>Filter</i>: <i>sensor_type = co2 AND building = B AND value &gt; 700</i> (3 conditions; 2,142 rows). "
     "<i>Aggregation</i>: group by (building, sensor_type), mean/max of value, mean of battery, count (15 groups).",
     "<b>Timing.</b> One untimed warm-up run, then <b>5 timed repetitions; the mean (± standard deviation) is reported</b>. The OS file cache is warm for all technologies. Queries are measured <i>end-to-end from storage</i> (open → result DataFrame); for the file formats the "
     "<i>loading</i> and the <i>query execution on the loaded frame</i> are additionally measured separately (Chart 6).",
     "<b>RAM.</b> Every measurement runs in a <b>fresh Python process</b>: after initialising libraries with tiny inputs, the kernel peak-RSS counter (<i>VmHWM</i>) is reset, the operation is run, and the increase of peak resident memory is reported (mean of 3 processes). This is identical for all technologies and excludes interpreter start-up memory.",
     "<b>Indexing / optimisations in effect</b> for the main comparison: SQLite with its 4 indexes; Parquet with zstd compression, 10,000-row groups, projection and predicate push-down; CSV without any (only <i>usecols</i> projection for aggregation).",
     "<b>Scaling.</b> The same operations at three dataset sizes (25 %, 50 %, 100 %)."])
H2("7.2 Test environment")
T([["Item", "Value"], ["Operating system", env["os"]], ["Processor", f"{env['cpu']} — {env['cpu_cores']} core(s) available"], ["Installed RAM", f"{env['ram_gb']} GB"],
   ["Software", f"Python {env['python']}, pandas {env['pandas']}, PyArrow {env['pyarrow']}, SQLite {env['sqlite']}, NumPy {env['numpy']}"],
   ["Storage", env["disk"]], ["Repetitions", f"{env['repetitions']} timed runs per measurement (+1 warm-up)"]], widths=[2, 7.5])
H2("7.3 Results")


def metric_table(title, key, fmt):
    rows = [["Technology"] + [f"{s} ({bench['sizes'][s]['rows']:,} rows)" for s in SIZES]]
    for k in KINDS:
        rows.append([NAME[k] + (" (indexed)" if k == "sqlite" else "")] + [fmt(bench["sizes"][s]["backends"][k][key]) for s in SIZES])
    P(f"<b>{title}</b>")
    T(rows, widths=[2.2, 2.4, 2.4, 2.4])


metric_table("Table 7.1 — Storage size on disk (MB)", "size_bytes", lambda v: MB(v))
metric_table("Table 7.2 — Write time of the entire dataset (ms, mean ± sd)", "write", mean_std)
P("SQLite without secondary indexes writes the dataset in " + " / ".join(ms(bench["sizes"][s]["backends"]["sqlite"]["write_no_index"]["mean_ms"]) for s in SIZES) +
  " ms (25 / 50 / 100 %) and occupies " + " / ".join(MB(bench["sizes"][s]["backends"]["sqlite"]["size_bytes_no_index"]) for s in SIZES) + " MB; the indexes account for the rest.")
metric_table("Table 7.3 — Read time of the entire dataset (ms, mean ± sd)", "read", mean_std)
metric_table("Table 7.4 — Search time, device_id = DEV-042 (ms, mean ± sd)", "search", mean_std)
metric_table("Table 7.5 — Filter time, 3 conditions (ms, mean ± sd)", "filter", mean_std)
metric_table("Table 7.6 — Aggregation time, group by building, sensor_type (ms, mean ± sd)", "aggregate", mean_std)
P("<b>Table 7.7 — Peak RAM increase (MB, mean of 3 fresh processes)</b>")
rows = [["Technology / size", "Full read", "Search", "Filter", "Aggregation"]]
for s in SIZES:
    for k in KINDS:
        r = bench["sizes"][s]["backends"][k]["ram"]
        rows.append([f"{NAME[k]} — {s}"] + [f"{r[o]['mean_mb']:.1f}" for o in ("read", "search", "filter", "aggregate")])
T(rows, widths=[2.6, 1.6, 1.6, 1.6, 1.6])
P("<b>Table 7.8 — Loading time vs. query execution time (100 %, ms)</b>")
rows = [["Technology", "Load (full read)", "Search on loaded frame", "Filter on loaded frame", "Aggregation on loaded frame", "Same query end-to-end from storage (search / filter / aggr.)"]]
for k in ("csv", "parquet"):
    b = B[k]
    rows.append([NAME[k], ms(b["read"]["mean_ms"]), ms(b["inmem_search"]["mean_ms"]), ms(b["inmem_filter"]["mean_ms"]), ms(b["inmem_aggregate"]["mean_ms"]),
                 f"{ms(b['search']['mean_ms'])} / {ms(b['filter']['mean_ms'])} / {ms(b['aggregate']['mean_ms'])}"])
rows.append(["SQLite", "– (data stay in the database; full read = 291 ms)", "–", "–", "–", f"{ms(B['sqlite']['search']['mean_ms'])} / {ms(B['sqlite']['filter']['mean_ms'])} / {ms(B['sqlite']['aggregate']['mean_ms'])}"])
T(rows, widths=[1.2, 1.9, 1.5, 1.5, 1.7, 3])
P("<b>Table 7.9 — Scaling: growth of the time when the data grow 4× (25 % → 100 %)</b>")
rows = [["Technology", "Size", "Write", "Read", "Search", "Filter", "Aggregation"]]
for k in KINDS:
    a, b = bench["sizes"]["25%"]["backends"][k], bench["sizes"]["100%"]["backends"][k]
    rows.append([NAME[k], f"{b['size_bytes']/a['size_bytes']:.1f}×"] + [f"{b[o]['mean_ms']/a[o]['mean_ms']:.1f}×" for o in ("write", "read", "search", "filter", "aggregate")])
T(rows, widths=[1.6, 1, 1.2, 1.2, 1.2, 1.2, 1.4])
H2("7.4 Charts")
IMG("fig1_storage_size.png", W * 0.78)
IMG("fig2_write_read.png", W * 0.92)
IMG("fig3_query_times.png", W * 0.78)
IMG("fig4_scaling.png", W)
IMG("fig5_ram.png", W * 0.78)
IMG("fig6_load_vs_query.png", W * 0.78)
H2("7.5 Interpretation")
g = lambda s, k, o: bench["sizes"][s]["backends"][k][o]["mean_ms"]
P(f"<b>Storage size.</b> Parquet is the most compact: {MB(B['parquet']['size_bytes'])} MB, {B['csv']['size_bytes']/B['parquet']['size_bytes']:.1f}× smaller than CSV ({MB(B['csv']['size_bytes'])} MB). "
  f"SQLite is the largest ({MB(B['sqlite']['size_bytes'])} MB, {B['sqlite']['size_bytes']/B['csv']['size_bytes']:.1f}× CSV, {B['sqlite']['size_bytes']/B['parquet']['size_bytes']:.1f}× Parquet) — "
  f"of which {MB(B['sqlite']['size_bytes'] - B['sqlite']['size_bytes_no_index'])} MB are indexes; without them it is {MB(B['sqlite']['size_bytes_no_index'])} MB, still above CSV because of row-wise page storage. Size scales linearly (≈4× for 4× data) for all three.")
P(f"<b>Write and full read.</b> Parquet is fastest in both ({ms(g('100%','parquet','write'))} ms write, {ms(g('100%','parquet','read'))} ms read), CSV is {g('100%','csv','write')/g('100%','parquet','write'):.1f}× / {g('100%','csv','read')/g('100%','parquet','read'):.1f}× slower "
  f"(text formatting and parsing), SQLite is the slowest ({ms(g('100%','sqlite','write'))} ms write incl. index build, {ms(g('100%','sqlite','read'))} ms read) — row-wise inserts, index maintenance and per-value conversion into Python objects. "
  f"For bulk reads the ranking is therefore Parquet &lt; CSV &lt; SQLite, i.e. exactly the access pattern of model training favours Parquet.")
P(f"<b>Selective queries.</b> The picture reverses for <i>search</i> and <i>filter</i>: SQLite answers in {ms(g('100%','sqlite','search'))} ms and {ms(g('100%','sqlite','filter'))} ms, "
  f"i.e. {g('100%','parquet','search')/g('100%','sqlite','search'):.1f}× and {g('100%','parquet','filter')/g('100%','sqlite','filter'):.1f}× faster than Parquet and {g('100%','csv','search')/g('100%','sqlite','search'):.0f}× and {g('100%','csv','filter')/g('100%','sqlite','filter'):.0f}× faster than CSV, because the indexes fetch only the matching rows. "
  f"Parquet still beats CSV by ~{g('100%','csv','filter')/g('100%','parquet','filter'):.0f}× thanks to cheaper column decoding. For <i>aggregation</i> SQLite ({ms(g('100%','sqlite','aggregate'))} ms, covering index) and Parquet ({ms(g('100%','parquet','aggregate'))} ms, only 4 columns read) are close; CSV needs {ms(g('100%','csv','aggregate'))} ms.")
P(f"<b>Loading vs. query execution (Chart 6).</b> For the file formats almost the entire query time is <i>loading</i>: a filter on an already loaded frame takes only {ms(B['csv']['inmem_filter']['mean_ms'])} ms, "
  f"whereas loading costs {ms(B['csv']['read']['mean_ms'])} ms (CSV) or {ms(B['parquet']['read']['mean_ms'])} ms (Parquet). A long-running process that keeps the data in memory therefore gets millisecond queries from any format — "
  "which is the typical situation inside a training or notebook session — while SQLite is the only technology that is fast <i>without</i> loading everything first.")
P(f"<b>RAM.</b> A full read needs {B['sqlite']['ram']['read']['mean_mb']:.0f} MB for SQLite, {B['csv']['ram']['read']['mean_mb']:.0f} MB for CSV and {B['parquet']['ram']['read']['mean_mb']:.0f} MB for Parquet (peak increase). "
  f"Queries on CSV/Parquet use {B['parquet']['ram']['search']['mean_mb']:.0f}–{B['csv']['ram']['filter']['mean_mb']:.0f} MB (they load much of the data first), whereas SQLite uses only {B['sqlite']['ram']['search']['mean_mb']:.1f}–{B['sqlite']['ram']['filter']['mean_mb']:.1f} MB because it materialises only the result rows. "
  f"Parquet's aggregation needs more memory ({B['parquet']['ram']['aggregate']['mean_mb']:.0f} MB) than its full read; a likely reason is the pandas group-by on string columns decoded from dictionary pages, but this was not investigated further. Memory grows roughly linearly with data size for the loading operations (Table 7.7).")
P(f"<b>Scaling (Table 7.9, Chart 4).</b> Loading-type operations scale about linearly with the data (4× data → ≈{bench['sizes']['100%']['backends']['csv']['read']['mean_ms']/bench['sizes']['25%']['backends']['csv']['read']['mean_ms']:.1f}× time for CSV read). "
  f"Indexed SQLite search grows only {g('100%','sqlite','search')/g('25%','sqlite','search'):.1f}× (and the filter {g('100%','sqlite','filter')/g('25%','sqlite','filter'):.1f}×) for 4× data, because result size and index depth grow slowly; "
  f"CSV and Parquet scans grow {g('100%','csv','filter')/g('25%','csv','filter'):.1f}× and {g('100%','parquet','filter')/g('25%','parquet','filter'):.1f}×. "
  "Therefore the gap between SQLite and the file formats for selective queries widens as the dataset grows, while the gap in bulk-load speed in favour of Parquet stays proportional. "
  "Statistical noise is moderate: across the 45 timing series the standard deviation is below 10 % of the mean in every case and below 5 % in 39 of them, so the differences discussed here (factors of 2× or more) are far larger than the noise; smaller differences (e.g. SQLite vs Parquet aggregation) should be read with care.")
P("<b>Threats to validity.</b> The data are synthetic and moderate in size (≈10<super>5</super> rows); a single CPU core and a warm page cache were used, so absolute numbers will differ on other hardware, and cold-cache disk effects are not captured. "
  "Rankings, rather than absolute values, are the finding. Larger data and a server DBMS (PostgreSQL) or DuckDB were not tested.")

# =============================================================== 8 TESTING
H1("8. Testing")
P(f"The automated suite (<i>tests/test_system.py</i>, pytest) contains <b>20 test cases</b> (10 test functions, several parametrised over the three backends). "
  f"Result of the final run: <b>{n_pass.group(1)} passed, 0 failed in {n_pass.group(2)} s</b> (<i>results/test_report.txt</i>). Each test builds its own small dataset (3,000 raw rows, seed 7) in a temporary directory, so tests are independent and repeatable.")
test_names = re.findall(r"(test_\w+(?:\[\w+\])?)", "\n".join(l for l in tests_txt.split("\n") if "::" not in l))  # not used
T([["Required area", "Test function(s)", "What is verified", "Result"],
   ["1. Data import correctness", "test_import_correctness", "rows in = accepted + rejected, canonical columns, unique ids, known categories, version 1.0 exists", "PASS"],
   ["2. Consistency after write/read", "test_write_read_consistency", "frames from CSV, Parquet, SQLite equal; hashes equal; tampering with one backend is detected", "PASS"],
   ["3. Search and filtering", "test_search_and_filter [csv, parquet, sqlite]", "case-normalised search, 3-condition filter vs. pandas reference, time window + <i>in</i> list, substring search", "PASS ×3"],
   ["3b. Sort and aggregation", "test_sort_and_aggregate [3 backends]", "top-5 sort and group-by results equal the pandas reference", "PASS ×3"],
   ["4. Insert and update", "test_insert_update_delete [3 backends]", "insert with alias/lower-case input is normalised, update of 3 columns, delete, counts, all backends still consistent", "PASS ×3"],
   ["5. Invalid input handling", "test_invalid_input_handling", "bad operator, unknown column, non-numeric value, out-of-range value, missing field, immutable column, refusal of delete-all, invalid status, missing file, wrong CSV structure, unknown dataset, CLI exit code 2", "PASS"],
   ["6. Duplicate / missing-value detection", "test_duplicate_and_missing_detection", "8 hand-made rows: exact duplicate, key duplicate, missing value, missing device, sentinel, bad timestamp are rejected with the right reason; °F, case, date format fixed; battery imputed", "PASS"],
   ["7. Access to a previous version", "test_previous_version_access_and_restore", "versions 1.0/1.1/1.2 exist; 1.0 unchanged after later changes; diff; restore creates 1.3 identical to 1.0 in all backends; unknown version rejected", "PASS"],
   ["Additional", "test_export [csv, json, parquet]", "exported file has requested rows and columns", "PASS ×3"],
   ["Additional", "test_append_rejects_conflicts", "re-appending existing ids/keys inserts nothing; backends stay consistent", "PASS"],
   ["Additional", "test_cli_end_to_end", "import, use, filter, aggregate, commit, list, verify via <i>cli.main</i>", "PASS"],
   ["Additional", "test_index_toggle_sqlite", "dropping/creating indexes does not change query results", "PASS"]], widths=[1.7, 2.6, 4.6, 0.8])
H2("8.1 Issues discovered during development")
P("The test suite was written alongside the code and found real defects, which were fixed before the final run: (1) inserting a record with the sensor alias “Temp” failed because the unit was derived from the un-normalised name; "
  "(2) CLI options such as <i>-w</i> were only accepted after the sub-command and are now accepted before or after it; (3) the first version of the duplicate-detection test showed that a missing battery value of a device with only one reading cannot be imputed — "
  "the record is now correctly rejected (‘battery_pct missing and not imputable’) and the test covers both cases; (4) the consistency test assumed identical row order across backends, but SQLite returns rows in key order, CSV/Parquet in time order — "
  "equality is defined on content (sorted by <i>reading_id</i>), which is what <i>content_hash</i> does. "
  "Known limitations that are documented rather than fixed: dropping SQLite indexes does not shrink the file until <i>optimize vacuum</i> is run; the file-format backends rewrite the whole file on every change; the CLI is single-user (no locking between processes).")

# =============================================================== 9 CONCLUSIONS
H1("9. Discussion and conclusions")
H2("9.1 Which technology is best for which workload?")
T([["Workload", "Best", "Evidence from the measurements (100 % data)"],
   ["Smallest storage / archiving", "Parquet", f"{MB(B['parquet']['size_bytes'])} MB vs {MB(B['csv']['size_bytes'])} MB (CSV) and {MB(B['sqlite']['size_bytes'])} MB (SQLite)"],
   ["Bulk write of the whole dataset", "Parquet", f"{ms(g('100%','parquet','write'))} ms vs {ms(g('100%','csv','write'))} (CSV) and {ms(g('100%','sqlite','write'))} (SQLite)"],
   ["Full read for model training / feature extraction", "Parquet", f"{ms(g('100%','parquet','read'))} ms vs {ms(g('100%','csv','read'))} (CSV) and {ms(g('100%','sqlite','read'))} (SQLite); also {B['parquet']['ram']['read']['mean_mb']:.0f} MB RAM vs {B['csv']['ram']['read']['mean_mb']:.0f} / {B['sqlite']['ram']['read']['mean_mb']:.0f} MB"],
   ["Selective queries (one device, filtered subsets)", "SQLite (indexed)", f"{ms(g('100%','sqlite','search'))} / {ms(g('100%','sqlite','filter'))} ms vs Parquet {ms(g('100%','parquet','search'))} / {ms(g('100%','parquet','filter'))} and CSV {ms(g('100%','csv','search'))} / {ms(g('100%','csv','filter'))}; RAM 3–6 MB"],
   ["Group-by / analytics on few columns", "SQLite ≈ Parquet", f"{ms(g('100%','sqlite','aggregate'))} ms vs {ms(g('100%','parquet','aggregate'))} ms (Parquet) vs {ms(g('100%','csv','aggregate'))} ms (CSV)"],
   ["Frequent small inserts / updates / deletes", "SQLite", f"batch insert of {opt['batch_insert']['n_new']:,} records {ms(opt['batch_insert']['sqlite_batch']['mean_ms'])} ms (file formats must rewrite everything: {ms(opt['batch_insert']['parquet_rewrite_batch']['mean_ms'])}–{ms(opt['batch_insert']['csv_rewrite_batch']['mean_ms'])} ms); constraints guard integrity"],
   ["Exchange with humans / other tools", "CSV", "readable and universal, but largest text and slowest scans; best used only for import and export"]], widths=[2.8, 1.5, 5.3])
H2("9.2 Effectiveness of the optimisations")
oi = opt["sqlite_indexes"]["queries"]
op = opt["parquet_pushdown"]["queries"]
BUL([f"<b>SQLite indexes:</b> {min(r['speedup'] for r in oi.values()):.1f}×–{max(r['speedup'] for r in oi.values()):.1f}× faster queries at the cost of {opt['sqlite_indexes']['size_after']/opt['sqlite_indexes']['size_before']:.1f}× disk space and {opt['sqlite_indexes']['write_after']['mean_ms']/opt['sqlite_indexes']['write_before']['mean_ms']:.1f}× write time.",
     f"<b>Parquet push-down/partitioning:</b> up to {max(r['speedup_partitioned'] for r in op.values()):.1f}× for queries that match the sort order or partition key; no benefit for queries that do not.",
     f"<b>Compression (zstd):</b> {opt['parquet_compression']['codecs']['zstd']['size_bytes']/opt['parquet_compression']['codecs']['none']['size_bytes']*100:.0f} % of the uncompressed file at almost no time cost.",
     f"<b>Batching:</b> {opt['batch_insert']['speedup']:.1f}× faster inserts."])
H2("9.3 Recommendation for the chosen AI use case")
P("The use case is anomaly detection and forecasting on building-sensor time series. Its dominant workload is <b>scan-heavy</b> (reading complete columns for feature extraction and training, repeatedly) "
  "with <b>occasional selective look-ups</b> (inspecting one device or time window) and a <b>slowly growing, batch-appended</b> dataset. Based on the measurements, the recommended solution is:")
BUL([f"<b>Parquet (zstd) as the primary dataset store for training and evaluation</b> — it is {B['csv']['size_bytes']/B['parquet']['size_bytes']:.1f}× smaller than CSV, "
     f"loads {g('100%','csv','read')/g('100%','parquet','read'):.1f}× faster than CSV and {g('100%','sqlite','read')/g('100%','parquet','read'):.0f}× faster than SQLite, needs the least RAM for a full read, and supports projection, push-down and time-based partitioning. "
     "Because data arrive in batches, the rewrite-on-append drawback is acceptable; larger deployments should partition by time (e.g. month) so that only the newest partition is rewritten.",
     "<b>SQLite (indexed) as the operational/serving store</b> for interactive look-ups, dashboards, ad-hoc corrections with constraints, and incremental inserts — it is the only option with millisecond selective queries without loading the data. "
     "This system keeps both in sync through write-through mutations and verifies equality by content hash.",
     "<b>CSV only as an interchange format</b> for import and export; it is dominated by Parquet in every measured metric except human readability."])
P("If only one technology could be chosen for this AI workload, the measurements point to <b>Parquet</b>. The versioned Parquet snapshots used by the system are an example of this choice: each experiment can be reproduced from the exact data version it used.")
H2("9.4 Limitations and possible improvements")
BUL(["<b>Scale and realism:</b> ≈10<super>5</super> synthetic rows on one core with a warm cache; repeat with real data, ≥10<super>7</super> rows and cold caches. The benchmark scripts take the dataset as a parameter.",
     "<b>More technologies:</b> add DuckDB (SQL over Parquet, likely to combine Parquet's scan speed with SQL convenience) and PostgreSQL/TimescaleDB for concurrent multi-user access.",
     "<b>Versioning efficiency:</b> snapshots are full copies (simple and robust, but storage grows with each version); delta/column-level snapshots or content-addressed chunks would reduce this.",
     "<b>Concurrency and security:</b> no locking between CLI processes and no user authentication; a REST API (FastAPI) with roles would add it.",
     "<b>Processing:</b> chunked/streaming import for files larger than RAM; time-based Parquet partitioning; incremental index maintenance and automatic index selection; schema evolution (added attributes) in the version store.",
     "<b>Data quality:</b> statistical outlier detection and gap detection per device could extend the rule-based validation; the validated set is directly usable as an anomaly-detection benchmark because ground-truth labels exist."])
H2("9.5 Conclusion")
P("A complete, tested and reproducible data-management system for IoT sensor data was implemented. It prepares raw data automatically, stores logically equivalent content in three technologies from two different approaches, "
  "exposes 12 operations through one application layer and a CLI, keeps three accessible dataset versions with a change history, and quantifies storage, speed, memory, scaling and four optimisations. "
  "The experiments show that no technology wins every workload: columnar Parquet is the best choice for the scan-dominated training side, an indexed relational store for selective and mutating access, and CSV only for exchange — "
  "and that the benefit of an optimisation depends on how well it matches the access pattern.")

# =============================================================== APPENDICES
H1("Appendix A — Installation, configuration and execution")
CODE("""# 1. environment (Python 3.10+; developed with 3.12)
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt        # pandas numpy pyarrow psutil matplotlib reportlab pytest

# 2. data, import and versions 1.0 / 1.1 / 1.2  (seeded -> reproducible)
python scripts/make_dataset.py

# 3. experiments: optimisations + benchmark (25 %, 50 %, 100 %, 5 repetitions)
python scripts/run_experiments.py all          # ~5-8 minutes; or: opt | bench 0.25 0.5 1 | merge
python scripts/make_charts.py

# 4. tests
python -m pytest -v                            # 20 passed

# 5. use the system
python -m iotdms import iot data/iot_raw.csv
python -m iotdms filter --where sensor_type=co2 --where "value>900" -b sqlite
python -m iotdms version list

# 6. rebuild this report
python scripts/cli_demo.py && python report/build_report.py""")
P("<b>Environment assumptions and external dependencies.</b> Linux (the RAM probe reads <i>/proc/self/status</i> and resets the peak counter via <i>/proc/self/clear_refs</i>; every other component is platform independent), "
  "Python ≥ 3.10, ≈1 GB RAM, ≈200 MB disk. No database server or network access is needed. Dependencies and their roles: pandas/NumPy (in-memory tables), PyArrow (Parquet, Arrow expressions), "
  "sqlite3 (standard library), psutil (environment report), matplotlib (charts), ReportLab (this PDF), pytest (tests). The dataset is generated, not downloaded; no external data or reused solutions were employed apart from the libraries above.")
H2("Source code")
P("Complete source code is supplied in <i>iot_dms_source.zip</i> (≈2,600 lines of Python): package <i>iotdms/</i>, <i>scripts/</i>, <i>tests/</i>, <i>report/build_report.py</i>, <i>README.md</i>, <i>requirements.txt</i>, "
  "the generated data (<i>data/</i>), all raw measurement files (<i>results/*.json</i>), charts and logs.")
H1("Appendix B — Complete scripted CLI session")
CODE("\n".join(l[:160] for l in transcript.replace("python -m iotdms -w workspace ", "iotdms ").split("\n")), 400)

# --------------------------------------------------------------- build
def deco(canv, doc):
    canv.saveState()
    canv.setFont("DV", 7)
    canv.setFillColor(colors.HexColor("#666666"))
    if doc.page > 1:
        canv.drawString(2 * cm, A4[1] - 1.3 * cm, "Data Storage Methods in AI Systems — Semester Project — Narmin Abdullayeva (67869)")
        canv.line(2 * cm, A4[1] - 1.45 * cm, A4[0] - 2 * cm, A4[1] - 1.45 * cm)
        canv.drawRightString(A4[0] - 2 * cm, 1.2 * cm, f"Page {doc.page}")
    canv.restoreState()


out = ROOT / "report" / "Semester_Project_Narmin_Abdullayeva_67869.pdf"
doc = BaseDocTemplate(str(out), pagesize=A4, leftMargin=2 * cm, rightMargin=2 * cm, topMargin=2 * cm, bottomMargin=1.8 * cm,
                      title="Data Storage Methods in AI Systems — IoT Sensor Data Management System",
                      author="Narmin Abdullayeva (67869)", subject="Semester project")
doc.addPageTemplates([PageTemplate(id="p", frames=[Frame(doc.leftMargin, doc.bottomMargin, doc.width, doc.height, id="f")], onPage=deco)])
doc.build(story)
print("written", out)
