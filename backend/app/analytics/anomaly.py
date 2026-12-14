"""Transparent anomaly detection on daily net cost, per service (or account / region / provider).

Method (every result carries its own explanation):

1. Build the daily net-cost series of each key for one currency. A day on which the *workspace* has no records in
   that currency at all is **missing data** (excluded); a day with records for other keys but none for this key
   is **zero spend**.
2. For each evaluated day, the expected value is the median of the same weekday over the previous 4 weeks (when at
   least 3 of those days have data - this absorbs weekly seasonality) or else the median of the previous 14 days
   with data. At least ``ANOMALY_MIN_HISTORY_DAYS`` days of history are required.
3. The spread is 1.4826 × the median absolute deviation of the history's residuals (a robust standard deviation),
   floored at 5 % of the expected value so flat series do not turn cents into "anomalies".
4. A day is flagged only when all hold: |robust z| >= ``ANOMALY_Z_THRESHOLD`` (3.5), |change| >= the workspace's
   minimum amount, and |change| >= ``ANOMALY_MIN_PCT_CHANGE`` (20 %) of the expected value. Spend appearing for a
   key that was observed with no spend (at least the minimum history of days with data, within 70 days) is
   reported as "new spend" for its first 7 days when a day exceeds the minimum amount. Its statistical history
   starts on its first day of spend. A key with spend earlier in the 70-day look-back but none in the last 4 weeks
   (an intermittent or monthly charge) is not compared statistically.
5. Consecutive flagged days of the same key and direction are merged into one anomaly.

Statistical quantities (median, MAD, z) use floating point; the reported current amounts are exact sums.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.analytics.queries import Filters, days_with_data, dec, dimension_expr, metric_expr, s
from app.config import get_settings
from app.models import CostRecord

HISTORY_WINDOW = 28
LOOKBACK_DAYS = 70  # data loaded before the window, so monthly charges are recognised as recurring
NEW_SPEND_DAYS = 7  # the first days of a new key are reported together as one "new spend" anomaly


@dataclass
class AnomalyParams:
    window_days: int = 30
    dimension: str = "service"
    min_amount: Decimal = Decimal(10)
    z_threshold: float = 3.5
    min_pct_change: float = 20.0
    min_history_days: int = 14
    max_keys: int = 50


def params_from_settings(min_amount: Decimal, **overrides: Any) -> AnomalyParams:
    st = get_settings()
    p = AnomalyParams(
        min_amount=min_amount,
        z_threshold=st.anomaly_z_threshold,
        min_pct_change=st.anomaly_min_pct_change,
        min_history_days=st.anomaly_min_history_days,
    )
    for k, v in overrides.items():
        if v is not None:
            setattr(p, k, v)
    return p


def _robust_spread(values: np.ndarray) -> float:
    if values.size == 0:
        return 0.0
    med = float(np.median(values))
    return 1.4826 * float(np.median(np.abs(values - med)))


def _expected(history: pd.Series, day: date) -> tuple[float, str, np.ndarray]:
    """Expected value for ``day`` from ``history`` (indexed by date, NaN = missing), method text, residuals."""
    valid = history.dropna()
    same_weekday = [day - timedelta(days=7 * k) for k in range(1, 5)]
    raw_vals = [history.get(d) for d in same_weekday]
    weekday_vals: list[float] = [float(v) for v in raw_vals if v is not None and not math.isnan(v)]
    if len(weekday_vals) >= 3:
        expected = float(np.median(weekday_vals))
        frame = valid.to_frame("v")
        frame["wd"] = [d.weekday() for d in frame.index]
        residuals = (frame["v"] - frame.groupby("wd")["v"].transform("median")).to_numpy(dtype=float)
        return expected, "median of the same weekday over the previous 4 weeks", residuals
    recent = valid.iloc[-14:]
    expected = float(np.median(recent.to_numpy(dtype=float))) if len(recent) else 0.0
    residuals = recent.to_numpy(dtype=float) - expected
    return expected, "median of the previous 14 days with data", residuals


def _severity(kind: str, z: float, change: float, p: AnomalyParams) -> str:
    amount = float(p.min_amount) or 1.0
    if kind == "new_spend":
        return "high" if change >= 10 * amount else "medium" if change >= 3 * amount else "low"
    if abs(z) >= 2 * p.z_threshold and abs(change) >= 5 * amount:
        return "high"
    if abs(z) >= 1.5 * p.z_threshold or abs(change) >= 3 * amount:
        return "medium"
    return "low"


def detect(db: Session, f: Filters, p: AnomalyParams, *, end: date | None = None) -> dict[str, Any]:
    first_day, last_day = db.execute(
        select(func.min(CostRecord.usage_date), func.max(CostRecord.usage_date)).where(
            *f.conditions(with_dates=False)
        )
    ).one()
    result: dict[str, Any] = {
        "currency": f.currency,
        "dimension": p.dimension,
        "parameters": {
            "window_days": p.window_days,
            "z_threshold": p.z_threshold,
            "min_amount": s(p.min_amount),
            "min_pct_change": p.min_pct_change,
            "min_history_days": p.min_history_days,
        },
        "anomalies": [],
        "evaluated_keys": 0,
        "skipped_insufficient_history": 0,
        "missing_days": [],
        "window": None,
    }
    if last_day is None:
        result["note"] = "No cost data in this currency."
        return result
    end = min(end or last_day, last_day)
    eval_start = end - timedelta(days=p.window_days - 1)
    load_start = eval_start - timedelta(days=LOOKBACK_DAYS)
    result["window"] = {"start": eval_start, "end": end}

    present = days_with_data(db, f.workspace_id, f.currency, load_start, end)
    all_days = [load_start + timedelta(days=i) for i in range((end - load_start).days + 1)]
    result["missing_days"] = [d for d in all_days if d >= eval_start and d not in present and d >= first_day]

    dim = dimension_expr(p.dimension).label("key")
    lf = f.with_dates(load_start, end)
    top_keys = [
        k
        for (k,) in db.execute(
            select(dim)
            .where(*f.with_dates(eval_start, end).conditions())
            .group_by(dim)
            .order_by(func.sum(func.abs(metric_expr("net"))).desc())
            .limit(p.max_keys)
        ).all()
    ]
    if not top_keys:
        return result
    rows = db.execute(
        select(dim, CostRecord.usage_date, func.sum(metric_expr("net")))
        .where(*lf.conditions(), dim.in_(top_keys))
        .group_by(dim, CostRecord.usage_date)
    ).all()
    per_key: dict[str, dict[date, Decimal]] = defaultdict(dict)
    for key, d, v in rows:
        per_key[key][d] = dec(v)

    index = pd.Index(all_days)
    flagged: list[dict[str, Any]] = []
    for key in top_keys:
        exact = per_key.get(key, {})
        values = [float(exact.get(d, Decimal(0))) if d in present else math.nan for d in all_days]
        series = pd.Series(values, index=index, dtype=float)
        result["evaluated_keys"] += 1
        spend_days = sorted(d for d, v in exact.items() if v != 0)
        first_spend = spend_days[0] if spend_days else None
        # "New" only when the key was observed to be absent: enough days with data before its first spend.
        observed_before = sum(1 for d in present if first_spend and load_start <= d < first_spend)
        is_new = (
            first_spend is not None and first_spend >= eval_start and observed_before >= p.min_history_days
        )
        evaluated_any = False
        for day in all_days:
            if day < eval_start or day not in present or first_spend is None or day < first_spend:
                continue
            if is_new and (day - first_spend).days < NEW_SPEND_DAYS:
                evaluated_any = True
                if exact.get(day, Decimal(0)) >= p.min_amount:
                    flagged.append(
                        {"key": key, "day": day, "kind": "new_spend", "x": exact.get(day, Decimal(0)),
                         "expected": 0.0, "z": None, "method": f"no spend for this key on the previous "
                         f"{observed_before} days with data", "history_days": observed_before}
                    )  # fmt: skip
                continue
            # History starts when the key first had spend: days before it existed are not "zero spend".
            hist_start = max(first_spend, day - timedelta(days=HISTORY_WINDOW))
            history = series.loc[hist_start : day - timedelta(days=1)]  # type: ignore[misc]
            if history.notna().sum() < p.min_history_days:
                continue
            evaluated_any = True
            if float(np.nansum(np.abs(history.to_numpy(dtype=float)))) == 0.0:
                # Spend earlier in the look-back but none in the last 4 weeks: an intermittent or monthly charge
                # (for example a support fee on the 1st). Not compared statistically; budgets still cover it.
                continue
            x = float(series.loc[day])
            expected, method, residuals = _expected(history, day)
            change = x - expected
            spread = max(_robust_spread(residuals), 0.05 * abs(expected), 0.01)
            z = change / spread
            pct = abs(change) / abs(expected) * 100 if expected else math.inf
            if abs(z) < p.z_threshold or abs(change) < float(p.min_amount) or pct < p.min_pct_change:
                continue
            kind = "spike" if change > 0 else "drop"
            flagged.append(
                {"key": key, "day": day, "kind": kind, "x": exact.get(day, Decimal(0)), "expected": expected,
                 "z": z, "method": method, "history_days": int(history.notna().sum())}
            )  # fmt: skip
        if not evaluated_any:
            result["skipped_insufficient_history"] += 1

    result["anomalies"] = _merge(flagged, p, f.currency)
    result["anomalies"].sort(
        key=lambda a: ({"high": 0, "medium": 1, "low": 2}[a["severity"]], -abs(float(a["change"])))
    )
    return result


def _merge(flagged: list[dict[str, Any]], p: AnomalyParams, currency: str) -> list[dict[str, Any]]:
    flagged.sort(key=lambda a: (a["key"], a["kind"], a["day"]))
    groups: list[list[dict[str, Any]]] = []
    for item in flagged:
        last = groups[-1][-1] if groups else None
        if (
            last
            and last["key"] == item["key"]
            and last["kind"] == item["kind"]
            and item["day"] - last["day"] == timedelta(days=1)
        ):
            groups[-1].append(item)
        else:
            groups.append([item])
    out = []
    for g in groups:
        current = sum((i["x"] for i in g), Decimal(0))
        expected = Decimal(str(round(sum(i["expected"] for i in g), 2)))
        change = current - expected
        zs = [i["z"] for i in g if i["z"] is not None]
        z_max = max(zs, key=abs) if zs else None
        kind = g[0]["kind"]
        severity = _severity(kind, z_max or 0.0, float(change), p)
        start, end = g[0]["day"], g[-1]["day"]
        period = str(start) if start == end else f"{start} to {end}"
        if kind == "new_spend":
            explanation = (
                f"{g[0]['key']} had no spend on the previous {g[0]['history_days']} days with data and cost "
                f"{s(current)} {currency} on {period}."
            )
        else:
            direction = "above" if kind == "spike" else "below"
            explanation = (
                f"{g[0]['key']} cost {s(current)} {currency} on {period}, {s(abs(change))} {currency} {direction} the "
                f"expected {s(expected)} {currency} ({g[0]['method']}). Robust z-score {z_max:.1f} "
                f"(threshold {p.z_threshold}); change {abs(float(change) / float(expected) * 100) if expected else 0:.0f} %."
            )
            if kind == "drop":
                explanation += " A drop can also mean late or missing billing data for this key."
        out.append(
            {
                "key": g[0]["key"],
                "dimension": p.dimension,
                "type": kind,
                "start": start,
                "end": end,
                "days": len(g),
                "current": s(current),
                "expected": s(expected),
                "change": s(change),
                "change_pct": round(float(change) / float(expected) * 100, 1) if expected else None,
                "z_score": round(z_max, 2) if z_max is not None else None,
                "severity": severity,
                "method": g[0]["method"],
                "history_days": g[0]["history_days"],
                "currency": currency,
                "explanation": explanation,
            }
        )
    return out
