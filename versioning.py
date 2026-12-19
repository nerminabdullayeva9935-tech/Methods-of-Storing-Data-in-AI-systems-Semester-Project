"""Dataset versioning: immutable full snapshots + manifest with change history."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from .schema import COLUMNS, ID_COL, VersionError, canonicalize, content_hash


def _diff(old: pd.DataFrame | None, new: pd.DataFrame) -> dict:
    """Record-level change summary between two canonical frames (keyed on reading_id)."""
    if old is None:
        return {"added": int(len(new)), "removed": 0, "modified": 0, "columns_changed": {}}
    a = old.set_index(ID_COL)
    b = new.set_index(ID_COL)
    added = b.index.difference(a.index)
    removed = a.index.difference(b.index)
    common = a.index.intersection(b.index)
    ac, bc = a.loc[common], b.loc[common]
    changed_cols, any_change = {}, pd.Series(False, index=common)
    for col in COLUMNS[1:]:
        ne = ac[col] != bc[col]
        if ne.any():
            changed_cols[col] = int(ne.sum())
            any_change |= ne
    return {"added": int(len(added)), "removed": int(len(removed)), "modified": int(any_change.sum()),
            "columns_changed": changed_cols}


class VersionStore:
    def __init__(self, root):
        self.root = Path(root)
        self.manifest_path = self.root / "manifest.json"

    # -- persistence -------------------------------------------------------------------------
    def list(self) -> list[dict]:
        if not self.manifest_path.exists():
            return []
        return json.loads(self.manifest_path.read_text())

    def _save(self, items):
        self.root.mkdir(parents=True, exist_ok=True)
        self.manifest_path.write_text(json.dumps(items, indent=2))

    def _find(self, version: str) -> dict:
        for v in self.list():
            if v["version"] == str(version):
                return v
        known = ", ".join(v["version"] for v in self.list()) or "none"
        raise VersionError(f"version '{version}' not found (available: {known})")

    def _snapshot_path(self, version: str) -> Path:
        return self.root / f"v{version}.parquet"

    # -- operations ----------------------------------------------------------------------------
    def next_version(self) -> str:
        items = self.list()
        if not items:
            return "1.0"
        major, minor = items[-1]["version"].split(".")
        return f"{major}.{int(minor) + 1}"

    def create(self, df: pd.DataFrame, message: str) -> dict:
        df = canonicalize(df).sort_values(ID_COL).reset_index(drop=True)
        items = self.list()
        parent = items[-1]["version"] if items else None
        old = self.get(parent) if parent else None
        ver = self.next_version()
        path = self._snapshot_path(ver)
        self.root.mkdir(parents=True, exist_ok=True)
        pq.write_table(pa.Table.from_pandas(df, preserve_index=False), path, compression="zstd")
        entry = {
            "version": ver, "id": uuid.uuid4().hex[:8],
            "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
            "message": message, "parent": parent, "records": int(len(df)),
            "size_bytes": path.stat().st_size, "sha256": content_hash(df),
            "changes": _diff(old, df), "snapshot": path.name,
        }
        items.append(entry)
        self._save(items)
        return entry

    def get(self, version: str) -> pd.DataFrame:
        entry = self._find(version)
        path = self.root / entry["snapshot"]
        if not path.exists():
            raise VersionError(f"snapshot file for version {version} is missing")
        df = canonicalize(pq.read_table(path).to_pandas())
        if content_hash(df) != entry["sha256"]:
            raise VersionError(f"snapshot of version {version} is corrupted (hash mismatch)")
        return df

    def compare(self, a: str, b: str) -> dict:
        ea, eb = self._find(a), self._find(b)
        da, db = self.get(a), self.get(b)
        d = _diff(da, db)
        return {"from": a, "to": b, "records_from": ea["records"], "records_to": eb["records"],
                "records_delta": eb["records"] - ea["records"], "size_from": ea["size_bytes"],
                "size_to": eb["size_bytes"], "identical": ea["sha256"] == eb["sha256"], **d}
