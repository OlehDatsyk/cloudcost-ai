"""The synthetic sample files in /samples import cleanly and demonstrate the analytics."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.conftest import Account

SAMPLES = Path(__file__).resolve().parents[2] / "samples"


@pytest.mark.parametrize("path", sorted(SAMPLES.glob("*.csv")), ids=lambda p: p.name)
def test_sample_imports_cleanly(account: Account, path: Path) -> None:
    imp = account.upload(path.read_bytes(), filename=path.name)
    assert imp["status"] == "completed", imp
    assert imp["rows_rejected"] == 0


def test_multi_cloud_sample_demonstrates_anomalies_and_forecast(account: Account) -> None:
    account.upload((SAMPLES / "synthetic_multi_cloud_gbp.csv").read_bytes())
    kinds = {(a["key"], a["type"]) for a in account.get("/anomalies").json()["anomalies"]}
    assert ("Amazon EC2", "spike") in kinds and ("Amazon SageMaker", "new_spend") in kinds
    assert not any(k == "AWS Support (Business)" for k, _ in kinds)  # monthly fee is not an anomaly
    assert account.get("/forecast").json()["available"] is True
