"""Explainable spending forecasts from daily history (one currency at a time).

Two simple models are fitted on the daily net cost of the last ``FORECAST_HISTORY_DAYS`` days:

* **run rate** - the mean of the last 28 days with data, plus a weekday adjustment;
* **linear trend** - an ordinary least-squares line through the history, plus a weekday adjustment.

Both are scored on held-out data (the most recent 7-14 days are hidden, the model is refitted on the rest and its
predictions compared with what was actually billed). The model with the lower held-out error is used, and the
scores of both are returned. The 80 % range assumes independent, normally distributed daily errors; real billing
errors are often correlated, so the true uncertainty can be larger. Days without any data in the currency are
treated as missing, not as zero.

A forecast is an estimate from past usage. It is not a bill and not a quote from any cloud provider.
"""

from __future__ import annotations

import calendar
import math
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy.orm import Session

from app.analytics.queries import Filters, daily_series, data_range, days_with_data, s

Z80 = 1.2816
MIN_HISTORY = 14
DISCLAIMER = (
    "Estimate based on past billing data only. It is not a bill, a quote or a guarantee: prices, usage, credits, "
    "taxes and late charges can all change the actual amount."
)


@dataclass
class Fit:
    name: str
    predict: Any  # callable: (t: np.ndarray, weekday: np.ndarray) -> np.ndarray
    sd: float
    var_scale: Any  # callable: t -> extra variance factor (>=1)


def _weekday_offsets(t: np.ndarray, y: np.ndarray, wd: np.ndarray, base: np.ndarray) -> np.ndarray:
    offsets = np.zeros(7)
    if t.size >= 28:
        resid = y - base
        for k in range(7):
            mask = wd == k
            if mask.sum() >= 3:
                offsets[k] = float(np.mean(resid[mask]))
        offsets -= offsets.mean()
    return offsets


def fit_run_rate(t: np.ndarray, y: np.ndarray, wd: np.ndarray) -> Fit:
    recent = y[-28:]
    level = float(np.mean(recent))
    offsets = _weekday_offsets(t, y, wd, np.full_like(y, level))
    fitted = level + offsets[wd]
    resid = y[-28:] - fitted[-28:]
    sd = float(np.std(resid, ddof=1)) if resid.size > 1 else 0.0
    n = recent.size

    def predict(tt: np.ndarray, wdd: np.ndarray) -> np.ndarray:
        return level + offsets[wdd]

    return Fit("run_rate", predict, sd, lambda tt: np.full(tt.shape, 1 + 1 / max(n, 1)))


def fit_linear(t: np.ndarray, y: np.ndarray, wd: np.ndarray) -> Fit:
    slope, intercept = np.polyfit(t, y, 1)
    base = intercept + slope * t
    offsets = _weekday_offsets(t, y, wd, base)
    fitted = base + offsets[wd]
    resid = y - fitted
    dof = max(t.size - 2, 1)
    sd = float(math.sqrt(float(np.sum(resid**2)) / dof))
    tbar = float(np.mean(t))
    sxx = float(np.sum((t - tbar) ** 2)) or 1.0
    n = t.size

    def predict(tt: np.ndarray, wdd: np.ndarray) -> np.ndarray:
        return intercept + slope * tt + offsets[wdd]

    return Fit("linear_trend", predict, sd, lambda tt: 1 + 1 / n + (tt - tbar) ** 2 / sxx)


FITTERS = {"run_rate": fit_run_rate, "linear_trend": fit_linear}
LABELS = {
    "run_rate": "Run rate: mean daily cost of the last 28 days with data, adjusted by weekday",
    "linear_trend": "Linear trend: least-squares line through the daily history, adjusted by weekday",
}


def _series(db: Session, f: Filters, end: date, history_days: int) -> tuple[pd.Series, date]:
    start = end - timedelta(days=history_days - 1)
    present = days_with_data(db, f.workspace_id, f.currency, start, end)
    values = dict(daily_series(db, f.with_dates(start, end)))
    days = [start + timedelta(days=i) for i in range(history_days)]
    data = [float(values.get(d, Decimal(0))) if d in present else math.nan for d in days]
    series = pd.Series(data, index=pd.Index(days), dtype=float)
    first_valid = series.first_valid_index()
    if first_valid is not None:
        series = series.loc[first_valid:]  # type: ignore[misc]
    return series, start


def _arrays(series: pd.Series, origin: date) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    valid = series.dropna()
    t = np.array([(d - origin).days for d in valid.index], dtype=float)
    wd = np.array([d.weekday() for d in valid.index], dtype=int)
    return t, valid.to_numpy(dtype=float), wd


def backtest(series: pd.Series, origin: date) -> dict[str, Any]:
    t, y, wd = _arrays(series, origin)
    hold = min(14, max(7, y.size // 4))
    if y.size - hold < MIN_HISTORY:
        return {"available": False, "reason": f"Needs at least {MIN_HISTORY + 7} days with data."}
    scores: dict[str, Any] = {}
    for name, fitter in FITTERS.items():
        fit = fitter(t[:-hold], y[:-hold], wd[:-hold])
        pred = fit.predict(t[-hold:], wd[-hold:])
        actual = y[-hold:]
        mae = float(np.mean(np.abs(pred - actual)))
        total_actual = float(np.sum(actual))
        total_pred = float(np.sum(pred))
        half = Z80 * fit.sd * np.sqrt(fit.var_scale(t[-hold:]))
        covered = float(np.mean((actual >= pred - half) & (actual <= pred + half))) if fit.sd > 0 else None
        scores[name] = {
            "mae_daily": round(mae, 4),
            "mape_daily_pct": round(float(np.mean(np.abs(pred - actual) / np.abs(actual))) * 100, 2)
            if np.all(actual != 0)
            else None,
            "total_error_pct": round((total_pred - total_actual) / abs(total_actual) * 100, 2)
            if total_actual
            else None,
            "interval_coverage_pct": round(covered * 100, 1) if covered is not None else None,
        }
    best = min(scores, key=lambda k: scores[k]["mae_daily"])
    return {"available": True, "holdout_days": hold, "scores": scores, "best": best}


def month_end(d: date) -> date:
    return d.replace(day=calendar.monthrange(d.year, d.month)[1])


def add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    return date(d.year + y, m + 1, 1)


def forecast(
    db: Session, f: Filters, *, months_ahead: int = 1, history_days: int = 90, method: str = "auto"
) -> dict[str, Any]:
    _, last = data_range(db, f)
    base: dict[str, Any] = {"currency": f.currency, "disclaimer": DISCLAIMER, "points": [], "months": []}
    if last is None:
        return {**base, "available": False, "reason": "No cost data in this currency."}
    series, _start = _series(db, f, last, history_days)
    valid_days = int(series.notna().sum())
    if valid_days < MIN_HISTORY:
        return {
            **base,
            "available": False,
            "reason": f"A forecast needs at least {MIN_HISTORY} days with data; this scope has {valid_days}.",
        }
    origin = series.index[0]
    t, y, wd = _arrays(series, origin)
    bt = backtest(series, origin)
    chosen = method if method in FITTERS else (bt["best"] if bt.get("available") else "run_rate")
    fit = FITTERS[chosen](t, y, wd)
    clamp = bool(np.all(y >= 0))

    horizon_end = month_end(add_months(last.replace(day=1), months_ahead))
    future = [last + timedelta(days=i) for i in range(1, (horizon_end - last).days + 1)]
    tf = np.array([(d - origin).days for d in future], dtype=float)
    wdf = np.array([d.weekday() for d in future], dtype=int)
    pred = fit.predict(tf, wdf)
    var = (fit.sd**2) * fit.var_scale(tf)
    half = Z80 * np.sqrt(var)
    lower, upper = pred - half, pred + half
    if clamp:
        pred, lower, upper = np.maximum(pred, 0), np.maximum(lower, 0), np.maximum(upper, 0)

    points = [
        {
            "date": d,
            "actual": None if math.isnan(v) else round(v, 2),
            "forecast": None,
            "lower": None,
            "upper": None,
        }
        for d, v in series.items()
    ]
    points += [
        {
            "date": d,
            "actual": None,
            "forecast": round(float(p), 2),
            "lower": round(float(lo), 2),
            "upper": round(float(hi), 2),
        }
        for d, p, lo, hi in zip(future, pred, lower, upper, strict=True)
    ]

    months = []
    m = last.replace(day=1)
    while m <= horizon_end:
        m_end = month_end(m)
        actual_exact = (
            sum((v for _d, v in daily_series(db, f.with_dates(m, min(m_end, last)))), Decimal(0))
            if m <= last
            else Decimal(0)
        )
        mask = np.array([(m <= d <= m_end) for d in future])
        fc = float(np.sum(pred[mask])) if mask.any() else 0.0
        sd_sum = float(math.sqrt(float(np.sum(var[mask])))) if mask.any() else 0.0
        est = float(actual_exact) + fc
        lo = float(actual_exact) + max(fc - Z80 * sd_sum, 0 if clamp else -math.inf)
        months.append(
            {
                "month": m.strftime("%Y-%m"),
                "actual_to_date": s(actual_exact),
                "actual_through": min(m_end, last) if m <= last else None,
                "forecast_remaining": round(fc, 2),
                "estimate": round(est, 2),
                "lower": round(lo, 2),
                "upper": round(float(actual_exact) + fc + Z80 * sd_sum, 2),
                "forecast_days": int(mask.sum()),
            }
        )
        m = add_months(m, 1)

    missing = [d for d, v in series.items() if math.isnan(v)]
    assumptions = [
        f"Uses {valid_days} days with data from {series.index[0]} to {last} (net cost: cost + credits + tax, in {f.currency}).",
        "Future usage follows the recent pattern; no price changes, commitments, credits or one-off charges are anticipated.",
        "Days without any billing data in this currency are treated as missing, not as zero spend."
        + (f" {len(missing)} such day(s) in the history." if missing else ""),
        f"The 80 % range assumes independent daily errors (residual standard deviation {fit.sd:.2f} {f.currency}/day); "
        "correlated errors would make the true range wider.",
        f"Billing data ends on {last}. Charges after that date are not yet known, even for past days.",
    ]
    if clamp:
        assumptions.append(
            "Forecast values are not allowed below zero because the history has no negative days."
        )
    return {
        **base,
        "available": True,
        "method": chosen,
        "method_description": LABELS[chosen],
        "history": {
            "start": series.index[0],
            "end": last,
            "days_with_data": valid_days,
            "missing_days": len(missing),
        },
        "horizon": {"start": last + timedelta(days=1), "end": horizon_end},
        "backtest": bt,
        "assumptions": assumptions,
        "points": points,
        "months": months,
    }


def month_projection(db: Session, f: Filters, month_start: date) -> dict[str, Any]:
    """Actual spend in a month plus a projection of the remaining days (used by budgets)."""
    m_end = month_end(month_start)
    _, last = data_range(db, f.with_dates(None, None))
    actual = sum((v for _d, v in daily_series(db, f.with_dates(month_start, m_end))), Decimal(0))
    out: dict[str, Any] = {"month": month_start.strftime("%Y-%m"), "actual": actual, "data_through": None}
    if last is None or last < month_start:
        out.update(
            projected=None, method="no data for this month yet", remaining_days=(m_end - month_start).days + 1
        )
        return out
    through = min(last, m_end)
    remaining = (m_end - through).days
    out["data_through"] = through
    out["remaining_days"] = remaining
    if remaining == 0:
        out.update(projected=actual, method="the month is complete in the data")
        return out
    # The month being projected is the month of the last data day, so the forecast horizon is its end.
    fc = forecast(db, f.with_dates(None, None), months_ahead=0)
    if fc.get("available"):
        month_row = next((r for r in fc["months"] if r["month"] == out["month"]), None)
        if month_row is not None:
            out.update(
                projected=Decimal(str(month_row["estimate"])),
                projected_lower=Decimal(str(month_row["lower"])),
                projected_upper=Decimal(str(month_row["upper"])),
                method=f"{fc['method_description']} ({fc['history']['days_with_data']} days of history)",
            )
            return out
    days_in = (through - month_start).days + 1
    daily = actual / days_in if days_in else Decimal(0)
    out.update(
        projected=actual + daily * remaining,
        method=f"average daily spend so far this month ({days_in} days) × {remaining} remaining days "
        "(not enough history for a model)",
    )
    return out
