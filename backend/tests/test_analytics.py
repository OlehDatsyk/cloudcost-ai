"""Aggregations, date boundaries, currencies, anomaly detection, forecasting, budgets and alerts."""

from __future__ import annotations

import math
import random
from datetime import date, timedelta
from decimal import Decimal

from tests.conftest import Account, daily_rows, row

START = date(2026, 8, 1)


# --------------------------------------------------------------------------- aggregations


def test_totals_and_breakdowns_are_exact(account: Account) -> None:
    account.import_rows(
        [
            row("2026-11-01", "0.1", service="A", region="eu-west-2"),
            row("2026-11-01", "0.2", service="A", region="eu-west-2", discount="-0.05"),
            row("2026-11-02", "0.3", service="B", region="us-east-1", tax="0.06"),
            row("2026-11-02", "-0.1", service="B", charge_type="refund"),
        ]
    )
    t = account.get("/costs/summary").json()
    # 0.1 + 0.2 + 0.3 - 0.1 = 0.5 exactly (no float drift), minus 0.05 credit, plus 0.06 tax
    assert (t["gross"], t["discount"], t["tax"], t["refunds"], t["net"]) == (
        "0.5",
        "-0.05",
        "0.06",
        "-0.1",
        "0.51",
    )
    b = account.get("/costs/breakdown", params={"dimension": "service"}).json()
    assert {i["key"]: i["value"] for i in b["items"]} == {"A": "0.25", "B": "0.26"}
    assert sum(Decimal(i["value"]) for i in b["items"]) == Decimal(b["total"])
    regions = account.get("/costs/breakdown", params={"dimension": "region"}).json()
    assert {i["key"] for i in regions["items"]} == {"eu-west-2", "us-east-1", "(no region)"}
    gross = account.get("/costs/breakdown", params={"dimension": "service", "metric": "gross"}).json()
    assert {i["key"]: i["value"] for i in gross["items"]} == {"A": "0.3", "B": "0.2"}


def test_date_filters_are_inclusive_and_month_boundaries_exact(account: Account) -> None:
    account.import_rows(
        [row("2026-10-31", "1"), row("2026-11-01", "10"), row("2026-11-30", "100"), row("2026-12-01", "1000")]
    )
    nov = account.get("/costs/summary", params={"start": "2026-11-01", "end": "2026-11-30"}).json()
    assert nov["net"] == "110"
    monthly = account.get("/costs/timeseries", params={"granularity": "month"}).json()
    assert [(p["period"], p["Total"]) for p in monthly["points"]] == [
        ("2026-10", "1"), ("2026-11", "110"), ("2026-12", "1000")
    ]  # fmt: skip
    r = account.get("/costs/summary", params={"start": "2026-11-30", "end": "2026-11-01"})
    assert r.status_code == 422


def test_daily_series_keeps_missing_days_visible(account: Account) -> None:
    account.import_rows([row("2026-11-01", "1"), row("2026-11-03", "3")])
    daily = account.get("/costs/timeseries", params={"granularity": "day"}).json()
    assert [p["period"] for p in daily["points"]] == ["2026-11-01", "2026-11-03"]


def test_breakdown_compares_with_the_previous_period(account: Account) -> None:
    account.import_rows(
        [
            row("2026-10-25", "10", service="A"),
            row("2026-11-01", "15", service="A"),
            row("2026-11-01", "5", service="B"),
        ]
    )
    b = account.get("/costs/breakdown", params={"start": "2026-11-01", "end": "2026-11-07"}).json()
    items = {i["key"]: i for i in b["items"]}
    assert b["previous_period"] == {"start": "2026-10-25", "end": "2026-10-31"}
    assert (items["A"]["previous"], items["A"]["change"], items["A"]["change_pct"]) == ("10", "5", 50.0)
    assert items["B"]["change_pct"] is None  # new: no percentage from zero


def test_breakdown_by_tag_and_filters(account: Account) -> None:
    account.import_rows(
        [
            row("2026-11-01", "3", tags='{"team":"web"}'),
            row("2026-11-01", "4", tags='{"team":"data"}'),
            row("2026-11-01", "5"),
        ]
    )
    b = account.get("/costs/breakdown", params={"dimension": "tag:team"}).json()
    assert {i["key"]: i["value"] for i in b["items"]} == {"web": "3", "data": "4", "(untagged)": "5"}
    assert account.get("/costs/summary", params={"tag_key": "team", "tag_value": "web"}).json()["net"] == "3"
    assert account.get("/costs/breakdown", params={"dimension": "tag:bad key!"}).status_code == 422
    assert account.get("/costs/breakdown", params={"dimension": "password"}).status_code == 422


def test_largest_changes(account: Account) -> None:
    rows = daily_rows(date(2026, 10, 1), [1] * 30, service="Flat") + daily_rows(
        date(2026, 10, 1), [1] * 15 + [5] * 15, service="Rising"
    )
    account.import_rows(rows)
    ch = account.get("/costs/changes", params={"days": 15}).json()
    assert ch["items"][0]["key"] == "Rising" and ch["items"][0]["change"] == "60"
    assert "compared with" in ch["method"]


def test_records_listing_and_options(account: Account) -> None:
    account.import_rows(
        [row("2026-11-01", "1", service="A", resource_id="i-1"), row("2026-11-02", "2", service="B")]
    )
    recs = account.get("/costs/records", params={"sort": "-net"}).json()
    assert recs["total"] == 2 and recs["items"][0]["net"] == "2" and recs["items"][1]["source_line"] == 1
    opts = account.get("/costs/options").json()
    assert opts["service"] == ["A", "B"] and opts["provider"] == ["aws"]


def test_currencies_are_listed_and_never_combined(account: Account) -> None:
    account.import_rows(
        [
            row("2026-11-01", "1", currency="GBP"),
            row("2026-11-01", "2", currency="USD"),
            row("2026-11-02", "3", currency="USD"),
        ]
    )
    cur = account.get("/costs/currencies").json()
    assert {c["currency"]: c["records"] for c in cur} == {"USD": 2, "GBP": 1}
    overview = account.get("/costs/overview")
    assert overview.status_code == 422  # must choose
    o = account.get("/costs/overview", params={"currency": "USD"}).json()
    assert o["totals"]["net"] == "5" and o["currency"] == "USD"


def test_empty_workspace_returns_an_empty_state(account: Account) -> None:
    o = account.get("/costs/overview").json()
    assert o["empty"] is True
    assert account.get("/anomalies").json()["empty"] is True
    assert account.get("/forecast").json()["empty"] is True


# --------------------------------------------------------------------------- anomalies


def _noisy(n: int, base: float = 100.0, noise: float = 4.0, seed: int = 1) -> list[str]:
    rnd = random.Random(seed)
    return [f"{base + rnd.uniform(-noise, noise):.2f}" for _ in range(n)]


def test_spike_is_flagged_with_its_calculation(account: Account) -> None:
    values = _noisy(60)
    values[55] = "400.00"
    account.import_rows(daily_rows(START, values, service="Amazon EC2"))
    res = account.get("/anomalies").json()
    assert len(res["anomalies"]) == 1
    a = res["anomalies"][0]
    assert (a["key"], a["type"], a["start"], a["severity"]) == (
        "Amazon EC2",
        "spike",
        str(START + timedelta(days=55)),
        "high",
    )
    assert a["current"] == "400" and a["z_score"] > 10 and "median" in a["method"]
    assert "400" in a["explanation"]


def test_normal_fluctuation_is_not_flagged(account: Account) -> None:
    account.import_rows(daily_rows(START, _noisy(90, noise=10, seed=7)))
    assert account.get("/anomalies", params={"window_days": 60}).json()["anomalies"] == []


def test_weekly_pattern_is_not_flagged(account: Account) -> None:
    values = ["40" if (START + timedelta(days=i)).weekday() >= 5 else "100" for i in range(70)]
    account.import_rows(daily_rows(START, values))
    res = account.get("/anomalies", params={"window_days": 40}).json()
    assert res["anomalies"] == []


def test_small_absolute_changes_are_ignored(account: Account) -> None:
    values = ["0.50"] * 40
    values[35] = "3.00"  # 6x, but only 2.50 above normal: under the 10.00 minimum
    account.import_rows(daily_rows(START, values))
    assert account.get("/anomalies").json()["anomalies"] == []
    flagged = account.get("/anomalies", params={"min_amount": "1"}).json()["anomalies"]
    assert len(flagged) == 1 and flagged[0]["type"] == "spike"


def test_new_service_is_reported_as_new_spend(account: Account) -> None:
    rows = daily_rows(START, _noisy(40)) + daily_rows(
        START + timedelta(days=37), ["50", "52", "51"], service="Amazon SageMaker"
    )
    account.import_rows(rows)
    res = account.get("/anomalies").json()
    new = [a for a in res["anomalies"] if a["type"] == "new_spend"]
    assert len(new) == 1 and new[0]["key"] == "Amazon SageMaker" and new[0]["days"] == 3


def test_missing_days_are_not_treated_as_zero_spend(account: Account) -> None:
    rows = daily_rows(START, _noisy(30)) + daily_rows(START + timedelta(days=35), _noisy(10, seed=3))
    account.import_rows(rows)
    res = account.get("/anomalies").json()
    assert not [a for a in res["anomalies"] if a["type"] == "drop"]
    assert len(res["missing_days"]) == 5


def test_genuine_drop_to_zero_is_flagged(account: Account) -> None:
    values = _noisy(40) + ["0"] * 3
    rows = daily_rows(START, values) + daily_rows(
        START, ["5"] * 43, service="Other"
    )  # keeps the days "present"
    account.import_rows(rows)
    drops = [a for a in account.get("/anomalies").json()["anomalies"] if a["type"] == "drop"]
    assert len(drops) == 1 and drops[0]["days"] == 3 and drops[0]["key"] == "Amazon EC2"


def test_monthly_charge_is_not_flagged_every_month(account: Account) -> None:
    rows = daily_rows(START, _noisy(100))
    rows += [
        row(d, "250", service="Support")
        for d in (date(2026, 8, 1), date(2026, 9, 1), date(2026, 10, 1), date(2026, 11, 1))
    ]
    account.import_rows(rows)
    res = account.get("/anomalies", params={"window_days": 60}).json()
    assert [a for a in res["anomalies"] if a["key"] == "Support"] == []


def test_short_history_is_skipped_not_guessed(account: Account) -> None:
    values = ["10"] * 8 + ["500"]
    account.import_rows(daily_rows(START, values))
    res = account.get("/anomalies").json()
    assert res["anomalies"] == [] and res["skipped_insufficient_history"] == 1


# --------------------------------------------------------------------------- forecasting


def test_forecast_needs_enough_history(account: Account) -> None:
    account.import_rows(daily_rows(START, ["10"] * 10))
    fc = account.get("/forecast").json()
    assert fc["available"] is False and "at least 14" in fc["reason"]


def test_flat_history_forecasts_the_run_rate(account: Account) -> None:
    account.import_rows(daily_rows(date(2026, 9, 1), ["10"] * 75))  # 1 Sep .. 14 Nov
    fc = account.get("/forecast", params={"months_ahead": 1}).json()
    assert fc["available"] is True and "not a bill" in fc["disclaimer"].lower()
    nov = next(m for m in fc["months"] if m["month"] == "2026-11")
    assert nov["actual_to_date"] == "140" and abs(nov["estimate"] - 300) < 1
    dec = next(m for m in fc["months"] if m["month"] == "2026-12")
    assert abs(dec["estimate"] - 310) < 1 and dec["lower"] <= dec["estimate"] <= dec["upper"]
    assert fc["backtest"]["available"] is True
    assert any("history" in a.lower() for a in fc["assumptions"])


def test_trending_history_prefers_the_linear_trend(account: Account) -> None:
    values = [f"{50 + i * 2:.2f}" for i in range(90)]
    account.import_rows(daily_rows(date(2026, 8, 1), values))
    fc = account.get("/forecast").json()
    assert fc["method"] == "linear_trend"
    scores = fc["backtest"]["scores"]
    assert scores["linear_trend"]["mae_daily"] < scores["run_rate"]["mae_daily"]
    future = [p for p in fc["points"] if p["forecast"] is not None]
    assert future[0]["forecast"] > 225  # continues upward from the last actual (228)


def test_forecast_is_never_negative(account: Account) -> None:
    values = [f"{max(200 - i * 3, 1):.2f}" for i in range(70)]
    account.import_rows(daily_rows(date(2026, 8, 1), values))
    fc = account.get("/forecast", params={"months_ahead": 3, "method": "linear_trend"}).json()
    assert all(p["forecast"] >= 0 and p["lower"] >= 0 for p in fc["points"] if p["forecast"] is not None)


def test_forecast_backtest_accuracy_on_held_out_data(account: Account) -> None:
    rnd = random.Random(11)
    values = [f"{100 + 15 * math.sin(i / 7 * 2 * math.pi) + rnd.uniform(-5, 5):.2f}" for i in range(84)]
    account.import_rows(daily_rows(date(2026, 8, 1), values))
    bt = account.get("/forecast").json()["backtest"]
    best = bt["scores"][bt["best"]]
    assert abs(best["total_error_pct"]) < 5 and best["interval_coverage_pct"] >= 50


# --------------------------------------------------------------------------- budgets and alerts


def test_budget_consumption_thresholds_and_explanation(account: Account) -> None:
    account.import_rows(
        daily_rows(date(2026, 11, 1), ["10"] * 20) + daily_rows(date(2026, 10, 1), ["10"] * 31)
    )
    r = account.post(
        "/budgets", json={"name": "Monthly", "currency": "GBP", "amount": "250", "thresholds": [50, 80, 100]}
    )
    assert r.status_code == 201, r.text
    st = r.json()["status"]
    assert (st["month"], st["actual"], st["consumed_pct"], st["thresholds_crossed"]) == (
        "2026-11",
        "200",
        80.0,
        [50, 80],
    )
    assert st["projected_overspend"] is not None and Decimal(st["projected"]) > 250
    assert any("200 / 250" in line for line in st["explanation"])
    alerts = account.get("/alerts").json()
    kinds = sorted(a["kind"] for a in alerts["items"])
    assert kinds == ["budget_forecast", "budget_threshold", "budget_threshold"]
    explained = alerts["items"][0]
    assert explained["explanation"] and explained["data"]
    # Re-evaluating does not duplicate alerts.
    assert account.post("/alerts/evaluate").json()["created"] == 0


def test_scoped_budgets_and_other_currencies(account: Account) -> None:
    account.import_rows(
        [
            row("2026-11-01", "30", service="A"),
            row("2026-11-01", "70", service="B"),
            row("2026-11-01", "99", service="A", currency="USD"),
        ]
    )
    r = account.post(
        "/budgets",
        json={
            "name": "A only",
            "scope_type": "service",
            "scope_value": "A",
            "currency": "GBP",
            "amount": "100",
        },
    )
    st = r.json()["status"]
    assert st["actual"] == "30" and st["excluded_other_currencies"] == [{"currency": "USD", "records": 1}]
    assert any("never converted" in line for line in st["explanation"])


def test_budget_validation(account: Account) -> None:
    bad = [
        {"name": "x", "currency": "GBP", "amount": "0"},
        {"name": "x", "currency": "QQQ", "amount": "10"},
        {"name": "x", "currency": "GBP", "amount": "10", "scope_type": "service"},
        {"name": "x", "currency": "GBP", "amount": "10", "scope_type": "provider", "scope_value": "oracle"},
        {"name": "x", "currency": "GBP", "amount": "10", "thresholds": [0]},
    ]
    for body in bad:
        assert account.post("/budgets", json=body).status_code == 422, body


def test_alert_acknowledge_and_anomaly_alerts_after_import(account: Account) -> None:
    values = _noisy(60)
    values[-1] = "500"
    account.import_rows(daily_rows(date(2026, 9, 15), values))
    alerts = account.get("/alerts").json()
    anomaly = next(a for a in alerts["items"] if a["kind"] == "anomaly")
    assert "500" in anomaly["explanation"]
    ack = account.post(f"/alerts/{anomaly['id']}/acknowledge").json()
    assert ack["status"] == "acknowledged"
    assert account.get("/alerts", params={"status": "open"}).json()["total"] == alerts["open"] - 1
