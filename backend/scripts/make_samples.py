"""Generate the synthetic sample billing files in ../samples (deterministic; no real billing data).

Usage: python scripts/make_samples.py [--end YYYY-MM-DD]
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "samples"

# provider, account id, account name, service, region, base daily cost (GBP), tags
SERVICES = [
    (
        "aws",
        "111111111111",
        "Demo production",
        "Amazon EC2",
        "eu-west-2",
        38.0,
        {"team": "web", "env": "prod"},
    ),
    (
        "aws",
        "111111111111",
        "Demo production",
        "Amazon RDS",
        "eu-west-2",
        21.0,
        {"team": "web", "env": "prod"},
    ),
    (
        "aws",
        "111111111111",
        "Demo production",
        "Amazon S3",
        "eu-west-2",
        6.5,
        {"team": "data", "env": "prod"},
    ),
    (
        "aws",
        "222222222222",
        "Demo staging",
        "Amazon EC2",
        "eu-west-1",
        9.0,
        {"team": "web", "env": "staging"},
    ),
    ("aws", "111111111111", "Demo production", "AWS Data Transfer", "eu-west-2", 4.0, {}),
    (
        "azure",
        "00000000-0000-4000-8000-000000000001",
        "Demo analytics",
        "Virtual Machines",
        "uksouth",
        17.0,
        {"team": "data"},
    ),
    (
        "azure",
        "00000000-0000-4000-8000-000000000001",
        "Demo analytics",
        "Storage",
        "uksouth",
        3.2,
        {"team": "data"},
    ),
    ("gcp", "demo-ml-project", "Demo ML", "Compute Engine", "europe-west2", 12.0, {"team": "ml"}),
    ("gcp", "demo-ml-project", "Demo ML", "BigQuery", "europe-west2", 5.5, {"team": "ml"}),
]

HEADER = ["provider", "account_id", "account_name", "service", "resource_id", "region", "usage_date", "usage_quantity",
          "unit", "currency", "cost", "discount", "tax", "charge_type", "tags"]  # fmt: skip


def generic(end: date, days: int = 100) -> list[list[str]]:
    rnd = random.Random(42)
    start = end - timedelta(days=days - 1)
    rows: list[list[str]] = []
    for i in range(days):
        d = start + timedelta(days=i)
        weekend = d.weekday() >= 5
        for n, (prov, acct, name, svc, region, base, tags) in enumerate(SERVICES):
            trend = 1 + 0.002 * i if svc == "Amazon RDS" else 1.0
            weekly = 0.75 if weekend and svc in ("Amazon EC2", "Virtual Machines") else 1.0
            cost = base * trend * weekly * (1 + rnd.uniform(-0.06, 0.06))
            if svc == "Amazon EC2" and acct == "111111111111" and i == days - 6:
                cost *= 3.4  # a deliberate spike for the anomaly demo
            discount = -round(cost * 0.12, 4) if svc == "Amazon EC2" and acct == "111111111111" else 0.0
            rows.append([prov, acct, name, svc, f"demo-{prov}-{n:02d}", region, d.isoformat(), f"{24 * (1 + n % 3)}",
                         "Hrs", "GBP", f"{cost:.4f}", f"{discount:.4f}", "0", "usage", json.dumps(tags) if tags else ""])  # fmt: skip
        if i >= days - 9:  # a new service appears near the end
            rows.append(["aws", "111111111111", "Demo production", "Amazon SageMaker", "demo-aws-sm", "eu-west-2",
                         d.isoformat(), "8", "Hrs", "GBP", f"{26 + rnd.uniform(-2, 2):.4f}", "0", "0", "usage", '{"team":"ml"}'])  # fmt: skip
        if d.day == 1:
            rows.append(["aws", "111111111111", "Demo production", "AWS Support (Business)", "", "", d.isoformat(), "",
                         "", "GBP", "100.0000", "0", "20.0000", "fee", ""])  # fmt: skip
    rows.append(["aws", "111111111111", "Demo production", "Amazon EC2", "", "eu-west-2", (end - timedelta(days=20)).isoformat(),
                 "", "", "GBP", "-15.0000", "0", "0", "refund", ""])  # fmt: skip
    return rows


def usd_sample(end: date) -> list[list[str]]:
    rnd = random.Random(7)
    rows = []
    for i in range(30):
        d = end - timedelta(days=29 - i)
        cost = 14 + 3 * math.sin(i / 7 * 2 * math.pi) + rnd.uniform(-1, 1)
        rows.append(["aws", "333333333333", "Demo US account", "AWS Lambda", "", "us-east-1", d.isoformat(), "", "",
                     "USD", f"{cost:.4f}", "0", "0", "usage", '{"team":"api"}'])  # fmt: skip
    return rows


def write(name: str, header: list[str], rows: list[list[str]]) -> None:
    path = OUT / name
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(header)
        w.writerows(rows)
    print(f"wrote {path.relative_to(ROOT)} ({len(rows)} rows)")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--end", type=date.fromisoformat, default=date(2026, 12, 10))
    args = parser.parse_args()
    OUT.mkdir(exist_ok=True)
    write("synthetic_multi_cloud_gbp.csv", HEADER, generic(args.end))
    write("synthetic_usd_account.csv", HEADER, usd_sample(args.end))


if __name__ == "__main__":
    main()
