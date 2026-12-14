"""End-to-end smoke test against a running CloudCost AI server (Docker, Render or local).

    python backend/scripts/smoke_test.py http://127.0.0.1:8101

It creates two throwaway accounts and checks, through the public API only: health and readiness, the web UI,
a CSV import of the *synthetic* sample billing file (samples/synthetic_multi_cloud_gbp.csv), duplicate-file
refusal, totals that match the file exactly, the dashboard, anomaly detection, a forecast, a budget with an
explained alert, a rule-based analysis (no AI provider is called), CSV export, that a cloud account without
credentials is reported as not connected, and that one workspace cannot read another's data.

No real billing data, cloud provider or AI provider is used. Needs only httpx.
"""

from __future__ import annotations

import csv
import io
import secrets
import sys
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx

SAMPLE = Path(__file__).resolve().parents[2] / "samples" / "synthetic_multi_cloud_gbp.csv"


class Smoke:
    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/")
        self.http = httpx.Client(base_url=self.base, timeout=90, follow_redirects=False)
        self.passed = 0

    def check(self, label: str, ok: bool, detail: Any = "") -> None:
        if not ok:
            print(f"FAIL  {label}  {str(detail)[:500]}")
            sys.exit(1)
        self.passed += 1
        print(f"ok    {label}")

    def account(self) -> dict[str, Any]:
        email = f"smoke-{secrets.token_hex(4)}@example.com"
        r = self.http.post(
            "/api/auth/register",
            json={
                "email": email,
                "password": "Smoke-" + secrets.token_urlsafe(12),
                "full_name": "Smoke Test",
            },
        )
        self.check(f"register {email}", r.status_code == 201, r.text)
        headers = {"Authorization": f"Bearer {r.json()['access_token']}"}
        workspaces = self.http.get("/api/workspaces", headers=headers).json()
        return {"headers": headers, "ws": f"/api/workspaces/{workspaces[0]['id']}"}

    def call(self, acc: dict[str, Any], method: str, path: str, **kw: Any) -> httpx.Response:
        return self.http.request(method, acc["ws"] + path, headers=acc["headers"], **kw)

    def wait_import(self, acc: dict[str, Any], imp: dict[str, Any]) -> dict[str, Any]:
        for _ in range(120):
            if imp["status"] not in ("pending", "processing"):
                return imp
            time.sleep(1)
            imp = self.call(acc, "GET", f"/imports/{imp['id']}").json()
        return imp


def expected_totals(content: bytes) -> tuple[Decimal, int]:
    total, n = Decimal(0), 0
    for row in csv.DictReader(io.StringIO(content.decode("utf-8"))):
        total += Decimal(row["cost"]) + Decimal(row["discount"] or "0") + Decimal(row["tax"] or "0")
        n += 1
    return total, n


def main() -> None:
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    s = Smoke(sys.argv[1])

    r = s.http.get("/api/health")
    s.check("GET /api/health", r.status_code == 200, r.text)
    ready = s.http.get("/api/health/ready").json()
    s.check("database ready and migrated", ready.get("status") == "ok", ready)
    r = s.http.get("/")
    s.check("web UI served", r.status_code == 200 and '<div id="root">' in r.text, r.status_code)
    r = s.http.get("/app/costs")
    s.check("client-side routes fall back to the UI", r.status_code == 200, r.status_code)
    s.check("API requires authentication", s.http.get("/api/workspaces").status_code == 401)
    meta = s.http.get("/api/meta").json()
    s.check(
        "meta lists import formats",
        {"aws_cur", "azure_cost", "gcp_export", "focus"} <= {f["name"] for f in meta["import_formats"]},
        meta,
    )

    alice = s.account()
    content = SAMPLE.read_bytes()
    want_net, want_rows = expected_totals(content)
    r = s.call(alice, "POST", "/imports", files={"file": (SAMPLE.name, content, "text/csv")})
    s.check("upload synthetic billing CSV", r.status_code == 202, r.text)
    imp = s.wait_import(alice, r.json())
    s.check("import completed", imp["status"] == "completed", imp)
    s.check(f"all {want_rows} rows imported", imp["rows_imported"] == want_rows, imp)
    r = s.call(alice, "POST", "/imports", files={"file": ("again.csv", content, "text/csv")})
    s.check("same file twice is refused", r.status_code == 409, r.status_code)

    summary = s.call(alice, "GET", "/costs/summary").json()
    s.check(f"net total matches the file exactly ({want_net})", Decimal(summary["net"]) == want_net, summary)
    overview = s.call(alice, "GET", "/costs/overview").json()
    s.check("overview has providers, services and daily series",
            len(overview["by_provider"]["items"]) == 3 and overview["by_service"]["items"] and overview["daily"]["points"], overview.keys())  # fmt: skip

    anomalies = s.call(alice, "GET", "/anomalies").json()["anomalies"]
    kinds = {(a["key"], a["type"]) for a in anomalies}
    s.check("anomaly detection finds the EC2 spike and new SageMaker spend",
            ("Amazon EC2", "spike") in kinds and ("Amazon SageMaker", "new_spend") in kinds, kinds)  # fmt: skip
    fc = s.call(alice, "GET", "/forecast").json()
    s.check("forecast available with a disclaimer and backtest",
            fc.get("available") and fc["backtest"]["available"] and "not a bill" in fc["disclaimer"].lower(), fc.get("reason"))  # fmt: skip

    r = s.call(alice, "POST", "/budgets", json={"name": "Smoke budget", "currency": "GBP", "amount": "500"})
    s.check("budget created", r.status_code == 201, r.text)
    alerts = s.call(alice, "GET", "/alerts").json()["items"]
    s.check("budget alert explains its calculation",
            any(a["kind"].startswith("budget") and "% of the budget" in " ".join(a["explanation"] if isinstance(a["explanation"], list) else [a["explanation"]]) for a in alerts), alerts[:2])  # fmt: skip

    r = s.call(alice, "POST", "/ai/analyses", json={"task": "recommendations", "use_ai": False})
    s.check(
        "rule-based recommendations (no AI call)",
        r.status_code == 201 and r.json()["source"] == "rules",
        r.text[:300],
    )
    r = s.call(alice, "GET", "/reports/records.csv")
    s.check("records CSV export", r.status_code == 200 and r.text.count("\n") == want_rows + 1, r.status_code)

    acct = s.call(
        alice,
        "POST",
        "/cloud-accounts",
        json={"provider": "aws", "name": "No credentials", "connection_type": "api"},
    ).json()
    s.check("account without credentials is not connected", acct.get("status") == "not_connected", acct)
    r = s.call(
        alice, "POST", f"/cloud-accounts/{acct['id']}/sync", json={"start": "2026-11-01", "end": "2026-11-02"}
    )
    s.check("sync without credentials is refused", r.status_code == 409, r.status_code)

    bob = s.account()
    r = s.http.get(f"{alice['ws']}/costs/summary", headers=bob["headers"])
    s.check("other workspace cannot read costs", r.status_code in (403, 404), r.status_code)
    r = s.call(bob, "GET", f"/imports/{imp['id']}")
    s.check("import id in another workspace is refused", r.status_code in (403, 404), r.status_code)

    print(f"\nAll {s.passed} smoke checks passed against {s.base}")


if __name__ == "__main__":
    main()
