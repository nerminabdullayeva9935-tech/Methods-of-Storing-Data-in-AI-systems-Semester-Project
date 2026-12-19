"""Command line interface:  python -m iotdms.cli <command> [options]"""
from __future__ import annotations

import argparse
import json
import os
import sys

import pandas as pd

from .app import DataManager
from .backends import BACKENDS
from .schema import COLUMNS, IoTError, ValidationError

pd.set_option("display.width", 200)
pd.set_option("display.max_columns", 30)


def _kv(items):
    out = {}
    for it in items or []:
        if "=" not in it:
            raise ValidationError(f"expected key=value, got '{it}'")
        k, v = it.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def _show(df, limit=20):
    if df.empty:
        print("(no records)")
        return
    print(df.head(limit).to_string(index=False))
    if len(df) > limit:
        print(f"... {len(df)} records in total, showing first {limit}")
    else:
        print(f"({len(df)} records)")


def _resolve_dataset(dm, args):
    if args.dataset:
        return args.dataset
    names = dm.datasets()
    if len(names) == 1:
        return names[0]
    raise ValidationError("specify --dataset NAME (available: %s)" % (", ".join(names) or "none"))


def build_parser():
    def opts(parser, default):
        parser.add_argument("-w", "--workspace", default=default("workspace"),
                            help="workspace directory (default ./workspace)")
        parser.add_argument("-d", "--dataset", default=default(None), help="dataset name (optional if only one exists)")
        parser.add_argument("-b", "--backend", choices=sorted(BACKENDS), default=default(None),
                            help="storage backend (default: the selected one)")

    common = argparse.ArgumentParser(add_help=False)
    opts(common, lambda d: argparse.SUPPRESS)        # options may follow the command ...
    p = argparse.ArgumentParser(prog="iotdms", description="IoT sensor data management for AI/ML pipelines")
    opts(p, lambda d: os.environ.get("IOTDMS_WORKSPACE", d) if d == "workspace" else d)  # ... or precede it
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, help_, **kw):
        return sub.add_parser(name, parents=[common], help=help_, description=help_, **kw)

    s = add("import", "validate a raw CSV and import it into all three backends (creates version 1.0)")
    s.add_argument("name"), s.add_argument("source"), s.add_argument("--replace", action="store_true")
    s = add("validate", "run validation only and print the data-quality report")
    s.add_argument("source"), s.add_argument("--report-dir")
    add("datasets", "list datasets")
    s = add("use", "select the default storage backend for a dataset")
    s.add_argument("select", choices=sorted(BACKENDS))
    add("info", "dataset information and basic statistics")
    s = add("search", "search records by one criterion")
    s.add_argument("--column", required=True), s.add_argument("--value", required=True)
    s.add_argument("--contains", action="store_true"), s.add_argument("--limit", type=int, default=20)
    s = add("filter", "filter with several conditions (AND); e.g. --where sensor_type=co2 --where 'value>700'")
    s.add_argument("--where", action="append", default=[]), s.add_argument("--columns", nargs="+")
    s.add_argument("--sort-by", nargs="+"), s.add_argument("--desc", action="store_true")
    s.add_argument("--limit", type=int, default=20)
    s = add("sort", "sort records")
    s.add_argument("--by", nargs="+", required=True), s.add_argument("--desc", action="store_true")
    s.add_argument("--limit", type=int, default=20), s.add_argument("--where", action="append", default=[])
    s = add("aggregate", "group and aggregate (functions: count, mean, min, max, sum)")
    s.add_argument("--group-by", nargs="+", required=True)
    s.add_argument("--agg", action="append", required=True, help="column:function, repeatable")
    s.add_argument("--where", action="append", default=[])
    s = add("insert", "insert one record, e.g. --set device_id=DEV-001 --set value=21.5 ...")
    s.add_argument("--set", action="append", default=[], dest="fields")
    s.add_argument("--no-sync", action="store_true", help="only write to the selected backend")
    s = add("append", "batch-insert a raw CSV file (validated like an import)")
    s.add_argument("source"), s.add_argument("--no-sync", action="store_true")
    s = add("update", "update records matching --where")
    s.add_argument("--where", action="append", default=[]), s.add_argument("--set", action="append", default=[], dest="changes")
    s.add_argument("--all", action="store_true"), s.add_argument("--no-sync", action="store_true")
    s = add("delete", "delete records matching --where")
    s.add_argument("--where", action="append", default=[]), s.add_argument("--all", action="store_true")
    s.add_argument("--no-sync", action="store_true")
    s = add("export", "export (selected) records to csv/json/parquet")
    s.add_argument("--out", required=True), s.add_argument("--format", choices=["csv", "json", "parquet"])
    s.add_argument("--where", action="append", default=[]), s.add_argument("--columns", nargs="+")
    add("verify", "check that all backends still contain identical data")
    s = add("optimize", "SQLite maintenance")
    s.add_argument("action", choices=["create-indexes", "drop-indexes", "vacuum"])
    v = add("version", "dataset version management")
    v.add_argument("vcmd", choices=["commit", "list", "show", "diff", "restore"])
    v.add_argument("args", nargs="*", help="show V | diff A B | restore V")
    v.add_argument("-m", "--message", help="commit message")
    return p


def run(args) -> int:
    dm = DataManager(args.workspace)
    c = args.cmd
    if c == "datasets":
        for n in dm.datasets():
            print(n)
        return 0
    if c == "validate":
        clean, rej, rep = dm.validate_file(args.source, args.report_dir)
        from .validation import report_to_markdown
        print(report_to_markdown(rep))
        return 0
    if c == "import":
        res = dm.import_dataset(args.name, args.source, replace=args.replace, backend=args.backend or "sqlite")
        r = res["report"]
        print(f"imported '{args.name}': {r['rows_out']} accepted, {r['rows_rejected']} rejected "
              f"of {r['rows_in']} rows ({res['total_seconds']} s)")
        print("rejected by reason:", json.dumps(r["rejected_by_reason"], indent=2))
        print("write seconds per backend:", res["write_seconds"])
        print(f"version {res['version']['version']} created (id {res['version']['id']})")
        return 0

    name = _resolve_dataset(dm, args)
    if c == "use":
        print("selected backend:", dm.select_backend(name, args.select))
    elif c == "info":
        i = dm.info(name, args.backend)
        print(f"dataset {i['dataset']} | backend {i['backend']} | rows {i['rows']} | devices {i['devices']} "
              f"| latest version {i['latest_version']} | uncommitted changes: {i['dirty']}")
        print("time range:", i["time_range"][0], "->", i["time_range"][1])
        print("columns:", ", ".join(f"{k}({v})" for k, v in i["columns"].items()))
        print("size on disk (bytes):", i["size_bytes"])
        print("sensors:", i["sensor_counts"], "| status:", i["status_counts"], "| anomalies:", i["anomalies"])
        print(i["numeric_stats"].to_string())
    elif c == "search":
        _show(dm.search(name, args.column, args.value, args.backend, args.contains, args.limit), args.limit)
    elif c == "filter":
        df = dm.read(name, args.backend, args.columns, args.where, args.sort_by, args.desc)
        _show(df, args.limit)
    elif c == "sort":
        _show(dm.read(name, args.backend, None, args.where, args.by, args.desc, args.limit), args.limit)
    elif c == "aggregate":
        _show(dm.aggregate(name, args.group_by, args.agg, args.backend, args.where).round(3), 100)
    elif c == "insert":
        r = dm.insert_record(name, _kv(args.fields), args.backend, sync=not args.no_sync)
        print(f"inserted record reading_id={r['reading_id']}")
    elif c == "append":
        r = dm.append(name, args.source, sync=not args.no_sync)
        print(f"appended {r['inserted']} records, rejected {r['rejected']}: {r['rejected_by_reason']}")
    elif c == "update":
        n = dm.update(name, args.where, _kv(args.changes), args.backend, not args.no_sync, args.all)
        print(f"updated {n} records")
    elif c == "delete":
        n = dm.delete(name, args.where, args.backend, not args.no_sync, args.all)
        print(f"deleted {n} records")
    elif c == "export":
        n = dm.export(name, args.out, args.format, args.where, args.columns, args.backend)
        print(f"exported {n} records to {args.out}")
    elif c == "verify":
        r = dm.verify(name)
        for k in BACKENDS:
            print(f"{k:8s} rows={r[k]['rows']:>7} sha256={r[k]['sha256'][:16]}...")
        print("CONSISTENT" if r["consistent"] else "INCONSISTENT")
        return 0 if r["consistent"] else 1
    elif c == "optimize":
        print(dm.optimize(name, args.action))
    elif c == "version":
        store = dm.versions_store(name)
        if args.vcmd == "commit":
            if not args.message:
                raise ValidationError("commit needs -m MESSAGE")
            e = dm.commit(name, args.message, args.backend)
            print(f"created version {e['version']} (id {e['id']}) with {e['records']} records; changes: {e['changes']}")
        elif args.vcmd == "list":
            for e in store.list():
                ch = e["changes"]
                print(f"{e['version']:5s} {e['id']} {e['created_at']}  records={e['records']:>7}  "
                      f"+{ch['added']} -{ch['removed']} ~{ch['modified']}  size={e['size_bytes']}B  {e['message']}")
        elif args.vcmd == "show":
            if not args.args:
                raise ValidationError("usage: version show V")
            e = [x for x in store.list() if x["version"] == args.args[0]]
            if not e:
                store.get(args.args[0])
            print(json.dumps(e[0], indent=2))
            _show(dm.read_version(name, args.args[0]))
        elif args.vcmd == "diff":
            if len(args.args) != 2:
                raise ValidationError("usage: version diff A B")
            print(json.dumps(store.compare(*args.args), indent=2))
        elif args.vcmd == "restore":
            if not args.args:
                raise ValidationError("usage: version restore V")
            e = dm.restore(name, args.args[0])
            print(f"restored; new version {e['version']} created ({e['records']} records)")
    return 0


def main(argv=None) -> int:
    try:
        args = build_parser().parse_args(argv)
        return run(args)
    except IoTError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
