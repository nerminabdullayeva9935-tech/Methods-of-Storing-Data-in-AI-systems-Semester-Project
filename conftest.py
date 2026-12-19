import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from iotdms.app import DataManager  # noqa: E402
from iotdms.generate import generate_raw  # noqa: E402


@pytest.fixture(scope="session")
def raw_csv(tmp_path_factory):
    p = tmp_path_factory.mktemp("raw") / "raw.csv"
    generate_raw(p, n_records=3000, seed=7, n_devices=20, days=30)
    return p


@pytest.fixture()
def dm(tmp_path, raw_csv):
    m = DataManager(tmp_path / "ws")
    m.import_dataset("t", raw_csv)
    return m
