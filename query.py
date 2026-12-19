"""Query helpers: conditions, parsing of CLI expressions and aggregation specs."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import pandas as pd

from .schema import (BOOL_COLS, COLUMNS, FLOAT_COLS, INT_COLS, TS_COL, ValidationError)

OPS = {"==", "!=", ">", ">=", "<", "<=", "in", "contains"}
AGG_FUNCS = {"count", "mean", "min", "max", "sum"}
_BOOL = {"1": True, "0": False, "true": True, "false": False, "yes": True, "no": False}


@dataclass(frozen=True)
class Condition:
    column: str
    op: str
    value: Any


def check_column(col: str):
    if col not in COLUMNS:
        raise ValidationError(f"unknown column '{col}'. Valid columns: {', '.join(COLUMNS)}")


def cast_value(column: str, raw):
    """Convert a user supplied value to the column's logical type (and normalise categories)."""
    check_column(column)
    try:
        if column in INT_COLS:
            return int(raw)
        if column in FLOAT_COLS:
            return float(raw)
        if column in BOOL_COLS:
            if isinstance(raw, bool):
                return raw
            return _BOOL[str(raw).strip().lower()]
        if column == TS_COL:
            ts = pd.Timestamp(str(raw).strip())
            if pd.isna(ts):
                raise ValueError
            return ts.tz_localize(None) if ts.tzinfo else ts
    except (ValueError, KeyError, TypeError) as exc:
        raise ValidationError(f"invalid value '{raw}' for column '{column}'") from exc
    s = str(raw).strip()
    return {"device_id": s.upper(), "sensor_type": s.lower(), "building": s.upper(),
            "status": s.upper()}.get(column, s)


_PAT = re.compile(r"^\s*(\w+)\s*(>=|<=|!=|==|=|>|<|~|\s+in\s+)\s*(.+?)\s*$", re.IGNORECASE)


def parse_condition(text: str) -> Condition:
    """'value>1000', 'building=B', 'sensor_type in co2,humidity', 'device_id~DEV-01'."""
    m = _PAT.match(text or "")
    if not m:
        raise ValidationError(f"cannot parse condition '{text}'. Use e.g. value>1000, building=B, "
                              "sensor_type in co2,humidity, device_id~DEV-01")
    col, op, raw = m.group(1), m.group(2).strip().lower(), m.group(3)
    check_column(col)
    op = {"=": "==", "~": "contains"}.get(op, op)
    if op == "in":
        return Condition(col, "in", [cast_value(col, v) for v in raw.split(",") if v.strip()])
    if op == "contains":
        return Condition(col, "contains", str(raw).strip())
    return Condition(col, op, cast_value(col, raw))


def make_conditions(items) -> list[Condition]:
    out = []
    for it in items or []:
        out.append(it if isinstance(it, Condition) else (Condition(*it) if isinstance(it, tuple) else parse_condition(it)))
    for c in out:
        check_column(c.column)
        if c.op not in OPS:
            raise ValidationError(f"unsupported operator '{c.op}'")
    return out


def parse_agg(spec: str):
    m = re.match(r"^(\w+):(\w+)$", spec or "")
    if not m:
        raise ValidationError(f"bad aggregation '{spec}', expected column:function (e.g. value:mean)")
    col, fn = m.groups()
    check_column(col)
    fn = fn.lower()
    if fn not in AGG_FUNCS:
        raise ValidationError(f"unsupported aggregate '{fn}', choose from {sorted(AGG_FUNCS)}")
    return col, fn


def apply_conditions(df: pd.DataFrame, conds: list[Condition]) -> pd.DataFrame:
    """Boolean-mask evaluation used by all pandas based (file) backends."""
    if not conds:
        return df
    mask = pd.Series(True, index=df.index)
    for c in conds:
        col = df[c.column]
        if c.op == "==":
            m = col == c.value
        elif c.op == "!=":
            m = col != c.value
        elif c.op == ">":
            m = col > c.value
        elif c.op == ">=":
            m = col >= c.value
        elif c.op == "<":
            m = col < c.value
        elif c.op == "<=":
            m = col <= c.value
        elif c.op == "in":
            m = col.isin(c.value)
        else:  # contains (case-insensitive substring)
            m = col.astype(str).str.contains(str(c.value), case=False, regex=False)
        mask &= m
    return df[mask]


def aggregate_frame(df: pd.DataFrame, group_by, aggs) -> pd.DataFrame:
    named = {f"{c}_{f}": (c, f) for c, f in aggs}
    g = df.groupby(list(group_by), sort=True)
    return g.agg(**named).reset_index()
