"""Unified application layer: one API over the three storage backends."""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from .backends import BACKENDS, FILENAMES, SqliteBackend, make_backend
from .query import Condition, cast_value, make_conditions, parse_agg
from .schema import (SENSOR_ALIASES, BUILDINGS, COLUMNS, FLOOR_RANGE, ID_COL, KEY_COLS, SENSOR_SPECS, STATUSES, TS_COL,
                     UPDATABLE_COLS, BackendError, IoTError, ValidationError, canonicalize, content_hash)
from .validation import read_raw_csv, save_report, validate_and_clean
from .versioning import VersionStore

DEFAULT_BACKEND = "sqlite"


class DataManager:
    def __init__(self, workspace=None):
        self.root = Path(workspace or os.environ.get("IOTDMS_WORKSPACE", "workspace"))

    # ----------------------------------------------------------------- dataset bookkeeping
    def datasets(self):
        if not self.root.exists():
            return []
        return sorted(p.name for p in self.root.iterdir() if (p / "meta.json").exists())

    def _dir(self, name):
        return self.root / name

    def _meta(self, name) -> dict:
        p = self._dir(name) / "meta.json"
        if not p.exists():
            raise IoTError(f"dataset '{name}' does not exist. Existing datasets: {self.datasets() or 'none'}")
        return json.loads(p.read_text())

    def _save_meta(self, name, meta):
        (self._dir(name) / "meta.json").write_text(json.dumps(meta, indent=2))

    def backend(self, name, kind=None, **kw):
        meta = self._meta(name)
        kind = kind or meta.get("backend", DEFAULT_BACKEND)
        return make_backend(kind, self._dir(name) / kind / FILENAMES[kind], **kw)

    def versions_store(self, name) -> VersionStore:
        self._meta(name)
        return VersionStore(self._dir(name) / "versions")

    def select_backend(self, name, kind):
        if kind not in BACKENDS:
            raise BackendError(f"unknown backend '{kind}', choose from {sorted(BACKENDS)}")
        meta = self._meta(name)
        meta["backend"] = kind
        self._save_meta(name, meta)
        return kind

    # ----------------------------------------------------------------------- import / append
    def validate_file(self, source, outdir=None):
        raw = read_raw_csv(source)
        clean, rejected, rep = validate_and_clean(raw)
        if outdir:
            save_report(rep, rejected, outdir)
        return clean, rejected, rep

    def import_dataset(self, name, source, replace=False, backend=DEFAULT_BACKEND):
        if not name or not name.replace("_", "").replace("-", "").isalnum():
            raise ValidationError("dataset name must be alphanumeric (with - or _)")
        d = self._dir(name)
        if (d / "meta.json").exists() and not replace:
            raise IoTError(f"dataset '{name}' already exists (use --replace to overwrite)")
        t0 = time.perf_counter()
        raw = read_raw_csv(source)
        clean, rejected, rep = validate_and_clean(raw)
        if clean.empty:
            raise ValidationError("no valid records after validation - nothing to import")
        import shutil
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True)
        timings = {}
        for kind in BACKENDS:
            b = make_backend(kind, d / kind / FILENAMES[kind])
            t = time.perf_counter()
            b.write(clean)
            timings[kind] = round(time.perf_counter() - t, 3)
        save_report(rep, rejected, d)
        # integrity: read every backend back and compare hashes with the clean source
        h = content_hash(clean)
        for kind in BACKENDS:
            back = make_backend(kind, d / kind / FILENAMES[kind]).read()
            if content_hash(back) != h:
                raise BackendError(f"integrity check failed after writing {kind}")
        rep["integrity_verified"] = {k: True for k in BACKENDS}
        meta = {"name": name, "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "source": str(source), "backend": backend, "dirty": False, "rows": int(len(clean))}
        self._save_meta(name, meta)
        entry = VersionStore(d / "versions").create(clean, f"Initial import of {Path(source).name} "
                                                        f"(validated, {rep['rows_rejected']} records rejected)")
        return {"report": rep, "write_seconds": timings, "version": entry,
                "total_seconds": round(time.perf_counter() - t0, 2)}

    def append(self, name, source, sync=True):
        raw = read_raw_csv(source)
        return self._insert_raw(name, raw, sync=sync)

    def _existing(self, name, kind):
        b = self.backend(name, kind)
        df = b.read(columns=[ID_COL] + KEY_COLS)
        return df[ID_COL], df[KEY_COLS]

    def _insert_raw(self, name, raw, sync=True, backend=None, strict=False):
        kind = backend or self._meta(name)["backend"]
        ids, keys = self._existing(name, kind)
        clean, rejected, rep = validate_and_clean(raw, existing_ids=ids, existing_keys=keys)
        if strict and len(clean) == 0:
            raise ValidationError("record rejected: " + "; ".join(rejected["reject_reason"].unique()))
        if len(clean):
            self._apply(name, kind, sync, lambda b: b.insert(clean))
            self._mark_dirty(name)
        return {"inserted": int(len(clean)), "rejected": int(len(rejected)),
                "rejected_by_reason": rep["rejected_by_reason"], "report": rep}

    # ------------------------------------------------------------------------- core helpers
    def _mark_dirty(self, name):
        m = self._meta(name)
        m["dirty"] = True
        self._save_meta(name, m)

    def _apply(self, name, kind, sync, fn):
        """Run a mutation on the selected backend and (default) on all others to keep them equal."""
        kinds = [kind] + ([k for k in BACKENDS if k != kind] if sync else [])
        results = {k: fn(self.backend(name, k)) for k in kinds}
        return results[kind]

    # --------------------------------------------------------------------------- read paths
    def read(self, name, backend=None, columns=None, where=None, sort_by=None, desc=False, limit=None):
        b = self.backend(name, backend)
        return b.read(columns=columns, conditions=make_conditions(where), order_by=sort_by,
                      ascending=not desc, limit=limit)

    def search(self, name, column, value, backend=None, contains=False, limit=None):
        cond = Condition(column, "contains" if contains else "==",
                         str(value) if contains else cast_value(column, value))
        return self.backend(name, backend).read(conditions=[cond], limit=limit)

    def aggregate(self, name, group_by, aggs, backend=None, where=None):
        specs = [parse_agg(a) if isinstance(a, str) else a for a in aggs]
        if not specs:
            raise ValidationError("at least one aggregation is required (e.g. value:mean)")
        for g in group_by:
            from .query import check_column
            check_column(g)
        return self.backend(name, backend).aggregate(list(group_by), specs, make_conditions(where))

    def info(self, name, backend=None):
        meta = self._meta(name)
        kind = backend or meta["backend"]
        df = self.backend(name, kind).read()
        num = df[["value", "battery_pct", "floor"]].describe().round(3)
        store = self.versions_store(name)
        vers = store.list()
        return {
            "dataset": name, "backend": kind, "rows": int(len(df)), "dirty": meta.get("dirty", False),
            "columns": {c: str(t) for c, t in df.dtypes.items()},
            "time_range": [str(df[TS_COL].min()), str(df[TS_COL].max())],
            "devices": int(df["device_id"].nunique()),
            "size_bytes": {k: self.backend(name, k).size_bytes() for k in BACKENDS},
            "numeric_stats": num, "sensor_counts": df["sensor_type"].value_counts().to_dict(),
            "status_counts": df["status"].value_counts().to_dict(),
            "building_counts": df["building"].value_counts().to_dict(),
            "anomalies": int(df["is_anomaly"].sum()), "latest_version": vers[-1]["version"] if vers else None,
        }

    # ------------------------------------------------------------------------- mutations
    def insert_record(self, name, fields: dict, backend=None, sync=True):
        kind = backend or self._meta(name)["backend"]
        fields = {k: str(v) for k, v in fields.items()}
        for k in fields:
            if k not in COLUMNS:
                raise ValidationError(f"unknown field '{k}'")
        need = ["device_id", "sensor_type", "building", "floor", "timestamp", "value"]
        miss = [k for k in need if not fields.get(k)]
        if miss:
            raise ValidationError(f"missing required fields: {miss}")
        st = SENSOR_ALIASES.get(fields["sensor_type"].strip().lower(), "")
        if "unit" not in fields and st in SENSOR_SPECS:
            fields["unit"] = SENSOR_SPECS[st]["unit"]
        fields.setdefault("status", "OK")
        fields.setdefault("is_anomaly", "0")
        if "battery_pct" not in fields:
            prev = self.backend(name, kind).read(columns=["battery_pct"], conditions=[
                Condition("device_id", "==", cast_value("device_id", fields["device_id"]))])
            if prev.empty:
                raise ValidationError("battery_pct is required for a device without earlier readings")
            fields["battery_pct"] = str(round(float(prev["battery_pct"].mean()), 1))
        if ID_COL not in fields:
            ids, _ = self._existing(name, kind)
            fields[ID_COL] = str(int(ids.max()) + 1 if len(ids) else 1)
        raw = pd.DataFrame([{c: fields.get(c, "") for c in COLUMNS}])
        res = self._insert_raw(name, raw, sync=sync, backend=kind, strict=True)
        res["reading_id"] = int(fields[ID_COL])
        return res

    def _clean_changes(self, changes: dict) -> dict:
        if not changes:
            raise ValidationError("nothing to update (use --set column=value)")
        out = {}
        for col, raw in changes.items():
            if col not in UPDATABLE_COLS:
                raise ValidationError(f"column '{col}' cannot be updated; updatable: {UPDATABLE_COLS}")
            v = cast_value(col, raw)
            if col == "status" and v not in STATUSES:
                raise ValidationError(f"status must be one of {STATUSES}")
            if col == "building" and v not in BUILDINGS:
                raise ValidationError(f"building must be one of {BUILDINGS}")
            if col == "floor" and not FLOOR_RANGE[0] <= v <= FLOOR_RANGE[1]:
                raise ValidationError(f"floor must be within {FLOOR_RANGE}")
            if col == "battery_pct" and not 0 <= v <= 100:
                raise ValidationError("battery_pct must be within 0-100")
            if col == "battery_pct":
                v = round(v, 1)
            if col == "value":
                v = round(v, 3)
            out[col] = v
        return out

    def update(self, name, where, changes, backend=None, sync=True, allow_all=False):
        conds = make_conditions(where)
        if not conds and not allow_all:
            raise ValidationError("refusing to update every record: add --where or pass --all")
        ch = self._clean_changes(changes)
        kind = backend or self._meta(name)["backend"]
        if "value" in ch:  # per sensor-type physical range check on the affected rows
            sub = self.backend(name, kind).read(columns=["sensor_type"], conditions=conds)
            for st in sub["sensor_type"].unique():
                lo, hi = SENSOR_SPECS[st]["lo"], SENSOR_SPECS[st]["hi"]
                if not lo <= ch["value"] <= hi:
                    raise ValidationError(f"value {ch['value']} outside physical range [{lo}, {hi}] of {st}")
        n = self._apply(name, kind, sync, lambda b: b.update(conds, ch))
        if n:
            self._mark_dirty(name)
        return n

    def delete(self, name, where, backend=None, sync=True, allow_all=False):
        conds = make_conditions(where)
        if not conds and not allow_all:
            raise ValidationError("refusing to delete every record: add --where or pass --all")
        kind = backend or self._meta(name)["backend"]
        n = self._apply(name, kind, sync, lambda b: b.delete(conds))
        if n:
            self._mark_dirty(name)
        return n

    # --------------------------------------------------------------------------- export
    def export(self, name, out, fmt=None, where=None, columns=None, backend=None):
        out = Path(out)
        fmt = (fmt or out.suffix.lstrip(".") or "csv").lower()
        df = self.read(name, backend, columns=columns, where=where)
        out.parent.mkdir(parents=True, exist_ok=True)
        if fmt == "csv":
            df.to_csv(out, index=False)
        elif fmt == "json":
            df.assign(**({TS_COL: df[TS_COL].astype(str)} if TS_COL in df.columns else {})).to_json(
                out, orient="records", indent=2)
        elif fmt == "parquet":
            df.to_parquet(out, index=False)
        else:
            raise ValidationError(f"unsupported export format '{fmt}' (csv, json, parquet)")
        return len(df)

    # ------------------------------------------------------------------- integrity / indexes
    def verify(self, name):
        res = {}
        for k in BACKENDS:
            b = self.backend(name, k)
            df = b.read()
            res[k] = {"rows": int(len(df)), "sha256": content_hash(df)}
        res["consistent"] = len({(v["rows"], v["sha256"]) for v in res.values()}) == 1
        return res

    def optimize(self, name, action):
        b = self.backend(name, "sqlite")
        if action == "create-indexes":
            b.create_indexes()
        elif action == "drop-indexes":
            b.drop_indexes()
        elif action == "vacuum":
            b.vacuum()
        else:
            raise ValidationError("action must be create-indexes, drop-indexes or vacuum")
        return {"sqlite_indexed": b.has_indexes(), "sqlite_size_bytes": b.size_bytes()}

    # ----------------------------------------------------------------------- versioning
    def commit(self, name, message, backend=None):
        df = self.backend(name, backend).read()
        entry = self.versions_store(name).create(df, message)
        m = self._meta(name)
        m["dirty"] = False
        self._save_meta(name, m)
        return entry

    def restore(self, name, version):
        store = self.versions_store(name)
        df = store.get(version)
        for k in BACKENDS:
            self.backend(name, k).write(df)
        entry = store.create(df, f"Restore of version {version}")
        m = self._meta(name)
        m["dirty"] = False
        self._save_meta(name, m)
        return entry

    def read_version(self, name, version):
        return self.versions_store(name).get(version)
