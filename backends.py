"""Three storage backends with one common interface.

CSV      - plain text, row oriented, no types, no index  (file approach)
Parquet  - columnar, typed, compressed, statistics       (file approach)
SQLite   - relational DB, row store, B-tree indexes, SQL (database approach)
"""
from __future__ import annotations

import os
import shutil
import sqlite3
from abc import ABC, abstractmethod
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from .query import Condition, aggregate_frame, apply_conditions, check_column
from .schema import (BOOL_COLS, COLUMNS, FLOAT_COLS, INT_COLS, STR_COLS, TS_COL, TS_FMT, BackendError,
                     canonicalize)


def _file_size(path: Path) -> int:
    path = Path(path)
    if path.is_dir():
        return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
    return path.stat().st_size if path.exists() else 0


class Backend(ABC):
    name = "base"

    def __init__(self, path):
        self.path = Path(path)

    # --- life cycle ---------------------------------------------------------------------
    def exists(self) -> bool:
        return self.path.exists()

    def size_bytes(self) -> int:
        return _file_size(self.path)

    def _require(self):
        if not self.exists():
            raise BackendError(f"{self.name} storage not found at {self.path} (import a dataset first)")

    @abstractmethod
    def write(self, df: pd.DataFrame) -> None: ...

    @abstractmethod
    def read(self, columns=None, conditions=None, order_by=None, ascending=True, limit=None) -> pd.DataFrame: ...

    @abstractmethod
    def aggregate(self, group_by, aggs, conditions=None) -> pd.DataFrame: ...

    @abstractmethod
    def insert(self, df: pd.DataFrame) -> int: ...

    @abstractmethod
    def update(self, conditions, changes: dict) -> int: ...

    @abstractmethod
    def delete(self, conditions) -> int: ...

    # --- derived operations ----------------------------------------------------------------
    def count(self, conditions=None) -> int:
        return len(self.read(columns=["reading_id"], conditions=conditions))

    def search(self, column, value, mode="eq"):
        op = "==" if mode == "eq" else "contains"
        return self.read(conditions=[Condition(column, op, value)])

    def filter(self, conditions, **kw):
        return self.read(conditions=conditions, **kw)

    def sort(self, by, ascending=True, limit=None, conditions=None):
        return self.read(conditions=conditions, order_by=by, ascending=ascending, limit=limit)


def _normalise_order(order_by):
    if order_by is None:
        return None
    by = [order_by] if isinstance(order_by, str) else list(order_by)
    for c in by:
        check_column(c)
    return by


# ==========================================================================================
class _FrameBackend(Backend):
    """Shared logic for file formats that cannot be modified in place (rewrite on change)."""

    def _load(self, columns=None) -> pd.DataFrame:  # pragma: no cover - overridden
        raise NotImplementedError

    def _store(self, df) -> None:  # pragma: no cover - overridden
        raise NotImplementedError

    def read(self, columns=None, conditions=None, order_by=None, ascending=True, limit=None):
        self._require()
        by = _normalise_order(order_by)
        need = None
        if columns is not None:
            for c in columns:
                check_column(c)
            need = list(dict.fromkeys(list(columns) + [c.column for c in (conditions or [])] + (by or [])))
        df = self._load(need)
        df = apply_conditions(df, conditions or [])
        if by:
            df = df.sort_values(by + ["reading_id"] if "reading_id" in df.columns and "reading_id" not in by else by,
                                ascending=ascending, kind="stable")
        if limit:
            df = df.head(limit)
        if columns is not None:
            df = df[list(columns)]
        return df.reset_index(drop=True)

    def aggregate(self, group_by, aggs, conditions=None):
        self._require()
        cols = list(dict.fromkeys(list(group_by) + [c for c, _ in aggs] + [c.column for c in (conditions or [])]))
        df = apply_conditions(self._load(cols), conditions or [])
        return aggregate_frame(df, group_by, aggs)

    def insert(self, df):
        self._require()
        cur = self._load()
        self._store(pd.concat([cur, canonicalize(df)], ignore_index=True))
        return len(df)

    def update(self, conditions, changes):
        self._require()
        cur = self._load()
        mask = apply_conditions(cur, conditions or []).index
        for col, val in changes.items():
            cur.loc[mask, col] = val
        self._store(canonicalize(cur))
        return len(mask)

    def delete(self, conditions):
        self._require()
        cur = self._load()
        drop = apply_conditions(cur, conditions or []).index
        self._store(cur.drop(index=drop).reset_index(drop=True))
        return len(drop)


class CsvBackend(_FrameBackend):
    name = "csv"

    def write(self, df):
        df = canonicalize(df)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        out = df.assign(timestamp=df[TS_COL].dt.strftime(TS_FMT), is_anomaly=df["is_anomaly"].astype(int))
        out.to_csv(self.path, index=False)

    _store = write

    _DT = {**{c: "int64" for c in INT_COLS}, **{c: "float64" for c in FLOAT_COLS},
           **{c: "str" for c in STR_COLS}, "timestamp": "str", "is_anomaly": "int8"}

    def _load(self, columns=None):
        dtypes = {c: t for c, t in self._DT.items() if columns is None or c in columns}
        df = pd.read_csv(self.path, usecols=columns, dtype=dtypes)
        if TS_COL in df.columns:
            df[TS_COL] = pd.to_datetime(df[TS_COL], format=TS_FMT).astype("datetime64[ns]")
        if "is_anomaly" in df.columns:
            df["is_anomaly"] = df["is_anomaly"].astype(bool)
        return df


class ParquetBackend(_FrameBackend):
    name = "parquet"

    def __init__(self, path, compression="zstd", row_group_size=10_000):
        super().__init__(path)
        self.compression = compression
        self.row_group_size = row_group_size

    def write(self, df):
        df = canonicalize(df)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        table = pa.Table.from_pandas(df, preserve_index=False)
        comp = None if self.compression in (None, "none") else self.compression
        pq.write_table(table, self.path, compression=comp, row_group_size=self.row_group_size, version="2.6")

    _store = write

    def _load(self, columns=None):
        return pq.read_table(self.path, columns=columns).to_pandas()

    @staticmethod
    def _expr(c: Condition):
        import pyarrow.dataset as ds
        f = ds.field(c.column)
        v = c.value
        if isinstance(v, pd.Timestamp):
            v = pa.scalar(v, type=pa.timestamp("ns"))
        if c.op == "==":
            return f == v
        if c.op == "!=":
            return f != v
        if c.op == ">":
            return f > v
        if c.op == ">=":
            return f >= v
        if c.op == "<":
            return f < v
        if c.op == "<=":
            return f <= v
        if c.op == "in":
            vals = [pa.scalar(x, type=pa.timestamp("ns")) if isinstance(x, pd.Timestamp) else x for x in v]
            return f.isin(vals)
        return pc.match_substring(f, str(v), ignore_case=True)

    def _filter_expr(self, conditions):
        expr = None
        for c in conditions or []:
            e = self._expr(c)
            expr = e if expr is None else (expr & e)
        return expr

    # predicate push-down + column projection (the Parquet optimisation, see optimize.py)
    def read(self, columns=None, conditions=None, order_by=None, ascending=True, limit=None):
        self._require()
        by = _normalise_order(order_by)
        if columns is not None:
            for c in columns:
                check_column(c)
        expr = self._filter_expr(conditions)
        need = None
        if columns is not None:
            need = list(dict.fromkeys(list(columns) + (by or [])))
        table = pq.read_table(self.path, columns=need, filters=expr)
        df = table.to_pandas()
        if by:
            keys = by + (["reading_id"] if "reading_id" in df.columns and "reading_id" not in by else [])
            df = df.sort_values(keys, ascending=ascending, kind="stable")
        if limit:
            df = df.head(limit)
        if columns is not None:
            df = df[list(columns)]
        return df.reset_index(drop=True)

    def aggregate(self, group_by, aggs, conditions=None):
        self._require()
        cols = list(dict.fromkeys(list(group_by) + [c for c, _ in aggs]))
        df = pq.read_table(self.path, columns=cols, filters=self._filter_expr(conditions)).to_pandas()
        return aggregate_frame(df, group_by, aggs)


# ==========================================================================================
class SqliteBackend(Backend):
    name = "sqlite"

    DDL = """CREATE TABLE IF NOT EXISTS readings (
        reading_id INTEGER PRIMARY KEY, device_id TEXT NOT NULL, sensor_type TEXT NOT NULL,
        building TEXT NOT NULL, floor INTEGER NOT NULL, timestamp TEXT NOT NULL, value REAL NOT NULL,
        unit TEXT NOT NULL, battery_pct REAL NOT NULL, status TEXT NOT NULL,
        is_anomaly INTEGER NOT NULL CHECK (is_anomaly IN (0,1)))"""
    INDEXES = {
        "idx_key": "CREATE UNIQUE INDEX IF NOT EXISTS idx_key ON readings(device_id, sensor_type, timestamp)",
        "idx_type_bld": "CREATE INDEX IF NOT EXISTS idx_type_bld ON readings(sensor_type, building, value)",
        "idx_ts": "CREATE INDEX IF NOT EXISTS idx_ts ON readings(timestamp)",
        "idx_agg": "CREATE INDEX IF NOT EXISTS idx_agg ON readings(building, sensor_type, value, battery_pct)",
    }

    def __init__(self, path, indexed=True):
        super().__init__(path)
        self.indexed = indexed

    def _conn(self):
        self._require()
        return sqlite3.connect(self.path)

    # -- maintenance -----------------------------------------------------------------------
    def create_indexes(self):
        with self._conn() as c:
            for ddl in self.INDEXES.values():
                c.execute(ddl)
            c.execute("ANALYZE")

    def drop_indexes(self):
        with self._conn() as c:
            for name in self.INDEXES:
                c.execute(f"DROP INDEX IF EXISTS {name}")

    def has_indexes(self) -> bool:
        with self._conn() as c:
            return c.execute("SELECT count(*) FROM sqlite_master WHERE type='index' AND name LIKE 'idx_%'").fetchone()[0] > 0

    @staticmethod
    def _rows(df):
        df = canonicalize(df)
        out = df.assign(timestamp=df[TS_COL].dt.strftime(TS_FMT), is_anomaly=df["is_anomaly"].astype(int))
        return out[COLUMNS].astype(object).values.tolist()

    _INS = "INSERT INTO readings VALUES (?,?,?,?,?,?,?,?,?,?,?)"

    def write(self, df):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            self.path.unlink()
        rows = self._rows(df)
        con = sqlite3.connect(self.path)
        try:
            with con:
                con.execute(self.DDL)
                con.executemany(self._INS, rows)           # batch insert, one transaction
                if self.indexed:
                    for ddl in self.INDEXES.values():       # indexes built after bulk load
                        con.execute(ddl)
                    con.execute("ANALYZE")
        finally:
            con.close()

    # -- SQL generation ---------------------------------------------------------------------
    @staticmethod
    def _sql_val(v):
        if isinstance(v, pd.Timestamp):
            return v.strftime(TS_FMT)
        if isinstance(v, bool):
            return int(v)
        return v

    def _where(self, conditions):
        parts, params = [], []
        for c in conditions or []:
            check_column(c.column)
            if c.op == "in":
                parts.append(f"{c.column} IN ({','.join('?' * len(c.value))})")
                params += [self._sql_val(x) for x in c.value]
            elif c.op == "contains":
                esc = str(c.value).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                parts.append(f"{c.column} LIKE ? ESCAPE '\\'")
                params.append(f"%{esc}%")
            else:
                op = {"==": "=", "!=": "<>"}.get(c.op, c.op)
                parts.append(f"{c.column} {op} ?")
                params.append(self._sql_val(c.value))
        return (" WHERE " + " AND ".join(parts)) if parts else "", params

    @staticmethod
    def _finish(df):
        if TS_COL in df.columns:
            df[TS_COL] = pd.to_datetime(df[TS_COL], format=TS_FMT).astype("datetime64[ns]")
        for c in BOOL_COLS:
            if c in df.columns:
                df[c] = df[c].astype(bool)
        for c in STR_COLS:
            if c in df.columns:
                df[c] = df[c].astype(str)
        return df

    def read(self, columns=None, conditions=None, order_by=None, ascending=True, limit=None):
        by = _normalise_order(order_by)
        cols = "*" if columns is None else ", ".join(columns)
        if columns is not None:
            for c in columns:
                check_column(c)
        where, params = self._where(conditions)
        sql = f"SELECT {cols} FROM readings{where}"
        if by:
            d = "ASC" if ascending else "DESC"
            keys = by + (["reading_id"] if "reading_id" not in by else [])
            sql += " ORDER BY " + ", ".join(f"{k} {d}" for k in keys)
        if limit:
            sql += f" LIMIT {int(limit)}"
        con = self._conn()
        try:
            df = pd.read_sql_query(sql, con, params=params)
        finally:
            con.close()
        return self._finish(df)

    def aggregate(self, group_by, aggs, conditions=None):
        for c in group_by:
            check_column(c)
        fn = {"mean": "AVG", "count": "COUNT", "min": "MIN", "max": "MAX", "sum": "SUM"}
        sel = ", ".join(list(group_by) + [f"{fn[f]}({c}) AS {c}_{f}" for c, f in aggs])
        where, params = self._where(conditions)
        sql = f"SELECT {sel} FROM readings{where} GROUP BY {', '.join(group_by)} ORDER BY {', '.join(group_by)}"
        con = self._conn()
        try:
            df = pd.read_sql_query(sql, con, params=params)
        finally:
            con.close()
        return self._finish(df)

    def count(self, conditions=None):
        where, params = self._where(conditions)
        con = self._conn()
        try:
            return con.execute(f"SELECT COUNT(*) FROM readings{where}", params).fetchone()[0]
        finally:
            con.close()

    def insert(self, df):
        rows = self._rows(df)
        con = self._conn()
        try:
            with con:
                con.executemany(self._INS, rows)
        except sqlite3.IntegrityError as exc:
            raise BackendError(f"insert rejected by database constraints: {exc}") from exc
        finally:
            con.close()
        return len(rows)

    def update(self, conditions, changes):
        where, params = self._where(conditions)
        sets = ", ".join(f"{c} = ?" for c in changes)
        vals = [self._sql_val(v) for v in changes.values()]
        con = self._conn()
        try:
            with con:
                return con.execute(f"UPDATE readings SET {sets}{where}", vals + params).rowcount
        finally:
            con.close()

    def delete(self, conditions):
        where, params = self._where(conditions)
        con = self._conn()
        try:
            with con:
                return con.execute(f"DELETE FROM readings{where}", params).rowcount
        finally:
            con.close()

    def vacuum(self):
        con = self._conn()
        try:
            con.execute("VACUUM")
        finally:
            con.close()


BACKENDS = {"csv": CsvBackend, "parquet": ParquetBackend, "sqlite": SqliteBackend}
FILENAMES = {"csv": "readings.csv", "parquet": "readings.parquet", "sqlite": "readings.db"}


def make_backend(kind: str, path, **kw) -> Backend:
    if kind not in BACKENDS:
        raise BackendError(f"unknown backend '{kind}', choose from {sorted(BACKENDS)}")
    return BACKENDS[kind](path, **kw)
