"""Cost dashboards and explorer, anomaly detection and forecasts. All read-only (viewer and above)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.analytics import anomaly as anomaly_mod
from app.analytics import budgets as budget_mod
from app.analytics import forecast as forecast_mod
from app.analytics import queries as q
from app.config import get_settings
from app.db import get_db
from app.deps import WorkspaceContext, workspace_context
from app.models import Budget, CostRecord

router = APIRouter(prefix="/api/workspaces/{workspace_id}", tags=["costs"])


def filters(
    ctx: WorkspaceContext = Depends(workspace_context),
    db: Session = Depends(get_db),
    currency: str | None = Query(None, max_length=3),
    start: date | None = None,
    end: date | None = None,
    provider: str | None = Query(None, max_length=10),
    service: str | None = Query(None, max_length=200),
    account: str | None = Query(None, max_length=200),
    region: str | None = Query(None, max_length=80),
    charge_type: str | None = Query(None, max_length=20),
    tag_key: str | None = Query(None, max_length=128),
    tag_value: str | None = Query(None, max_length=256),
) -> q.Filters | None:
    if start and end and start > end:
        raise HTTPException(status_code=422, detail="start must be on or before end.")
    cur = q.resolve_currency(db, ctx.workspace_id, currency)
    if cur is None:
        return None
    return q.Filters(
        workspace_id=ctx.workspace_id, currency=cur, start=start, end=end, provider=provider, service=service,
        account=account, region=region, charge_type=charge_type, tag_key=tag_key, tag_value=tag_value,
    )  # fmt: skip


EMPTY = {"empty": True, "message": "No billing data yet. Import a billing CSV or sync a connected account."}


@router.get("/costs/currencies")
def currencies(
    ctx: WorkspaceContext = Depends(workspace_context), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    return q.currencies(db, ctx.workspace_id)


@router.get("/costs/options")
def options(
    ctx: WorkspaceContext = Depends(workspace_context), db: Session = Depends(get_db)
) -> dict[str, list[str]]:
    """Distinct values for the explorer filters (top 300 each)."""
    out: dict[str, list[str]] = {}
    for name, col in (
        ("provider", CostRecord.provider),
        ("service", CostRecord.service),
        ("account", CostRecord.account_id),
        ("region", CostRecord.region),
        ("charge_type", CostRecord.charge_type),
    ):
        out[name] = [
            v for (v,) in db.execute(
                select(col).where(CostRecord.workspace_id == ctx.workspace_id, col != "").group_by(col).order_by(col).limit(300)
            ).all()
        ]  # fmt: skip
    keys = db.execute(
        select(func.jsonb_object_keys(CostRecord.tags).label("k"))
        .where(CostRecord.workspace_id == ctx.workspace_id)
        .distinct()
        .limit(200)
    ).all()
    out["tag_keys"] = sorted(k for (k,) in keys)
    return out


@router.get("/costs/overview")
def overview(
    f: q.Filters | None = Depends(filters),
    ctx: WorkspaceContext = Depends(workspace_context),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if f is None:
        return EMPTY
    first, last = q.data_range(db, f)
    if last is None:
        return {**EMPTY, "currency": f.currency}
    end = f.end or last
    start = f.start or end.replace(day=1)
    period = f.with_dates(start, end)
    month_start = last.replace(day=1)
    prev_month_end = month_start - timedelta(days=1)
    prev_month_start = prev_month_end.replace(day=1)
    same_day_prev = min(prev_month_start + timedelta(days=(last - month_start).days), prev_month_end)
    budgets = [
        {"id": b.id, "name": b.name, **budget_mod.status(db, b)}
        for b in db.scalars(
            select(Budget).where(Budget.workspace_id == ctx.workspace_id, Budget.currency == f.currency)
        ).all()[:6]
    ]
    return {
        "currency": f.currency,
        "data_range": {"first": first, "last": last},
        "period": {"start": start, "end": end},
        "totals": q.totals(db, period),
        "month_to_date": q.totals(db, f.with_dates(month_start, last)),
        "previous_month_same_days": q.totals(db, f.with_dates(prev_month_start, same_day_prev)),
        "by_provider": q.breakdown(db, period, "provider", limit=5),
        "by_service": q.breakdown(db, period, "service", limit=8),
        "by_region": q.breakdown(db, period, "region", limit=8),
        "by_account": q.breakdown(db, period, "account", limit=8),
        "daily": q.timeseries(db, f.with_dates(last - timedelta(days=59), last), granularity="day"),
        "monthly": q.timeseries(
            db,
            f.with_dates(month_start.replace(year=month_start.year - 1), last),
            granularity="month",
            group_by="provider",
        ),
        "changes": q.largest_changes(db, f, dimension="service", days=30, limit=6),
        "budgets": budgets,
        "currencies": q.currencies(db, ctx.workspace_id),
    }


@router.get("/costs/summary")
def summary(f: q.Filters | None = Depends(filters), db: Session = Depends(get_db)) -> dict[str, Any]:
    if f is None:
        return EMPTY
    return q.totals(db, f)


@router.get("/costs/breakdown")
def breakdown(
    f: q.Filters | None = Depends(filters),
    db: Session = Depends(get_db),
    dimension: str = Query("service", max_length=140),
    metric: str = Query("net", pattern="^(net|gross|discount|tax)$"),
    limit: int = Query(20, ge=1, le=500),
) -> dict[str, Any]:
    if f is None:
        return EMPTY
    return q.breakdown(db, f, dimension, metric=metric, limit=limit)


@router.get("/costs/timeseries")
def timeseries(
    f: q.Filters | None = Depends(filters),
    db: Session = Depends(get_db),
    granularity: str = Query("day", pattern="^(day|month)$"),
    group_by: str | None = Query(None, max_length=140),
    metric: str = Query("net", pattern="^(net|gross|discount|tax)$"),
    top: int = Query(6, ge=1, le=20),
) -> dict[str, Any]:
    if f is None:
        return EMPTY
    return q.timeseries(db, f, granularity=granularity, group_by=group_by, metric=metric, top=top)


@router.get("/costs/changes")
def changes(
    f: q.Filters | None = Depends(filters),
    db: Session = Depends(get_db),
    dimension: str = Query("service", max_length=140),
    days: int = Query(30, ge=1, le=366),
    limit: int = Query(10, ge=1, le=100),
) -> dict[str, Any]:
    if f is None:
        return EMPTY
    return q.largest_changes(db, f, dimension=dimension, days=days, limit=limit)


@router.get("/costs/records")
def records(
    f: q.Filters | None = Depends(filters),
    db: Session = Depends(get_db),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0, le=1_000_000),
    sort: str = Query("-usage_date", pattern="^-?(usage_date|net|service)$"),
) -> dict[str, Any]:
    if f is None:
        return {**EMPTY, "total": 0, "items": []}
    net = q.metric_expr("net")
    order_col = {"usage_date": CostRecord.usage_date, "net": net, "service": CostRecord.service}[
        sort.lstrip("-")
    ]
    order = order_col.desc() if sort.startswith("-") else order_col.asc()
    total = db.scalar(select(func.count()).where(*f.conditions())) or 0
    rows = db.scalars(
        select(CostRecord).where(*f.conditions()).order_by(order, CostRecord.id).limit(limit).offset(offset)
    ).all()
    return {
        "currency": f.currency,
        "total": total,
        "items": [
            {
                "id": r.id, "import_id": r.import_id, "provider": r.provider, "account_id": r.account_id,
                "account_name": r.account_name, "service": r.service, "resource_id": r.resource_id, "region": r.region,
                "usage_date": r.usage_date, "usage_quantity": q.s(r.usage_quantity) if r.usage_quantity is not None else None,
                "unit": r.unit, "currency": r.currency, "cost": q.s(r.cost), "discount": q.s(r.discount), "tax": q.s(r.tax),
                "net": q.s(r.cost + r.discount + r.tax), "charge_type": r.charge_type, "tags": r.tags, "source_line": r.source_line,
            }
            for r in rows
        ],
    }  # fmt: skip


@router.get("/anomalies")
def anomalies(
    f: q.Filters | None = Depends(filters),
    ctx: WorkspaceContext = Depends(workspace_context),
    db: Session = Depends(get_db),
    dimension: str = Query("service", pattern="^(service|account|region|provider)$"),
    window_days: int = Query(30, ge=1, le=180),
    min_amount: Decimal | None = Query(None, ge=0, le=1_000_000_000),
    z_threshold: float | None = Query(None, ge=2.0, le=20.0),
) -> dict[str, Any]:
    if f is None:
        return EMPTY
    params = anomaly_mod.params_from_settings(
        min_amount if min_amount is not None else ctx.workspace.anomaly_min_amount,
        dimension=dimension,
        window_days=window_days,
        z_threshold=z_threshold,
    )
    return anomaly_mod.detect(db, f.with_dates(None, None), params, end=f.end)


@router.get("/forecast")
def forecast(
    f: q.Filters | None = Depends(filters),
    db: Session = Depends(get_db),
    months_ahead: int = Query(1, ge=0, le=3),
    history_days: int | None = Query(None, ge=14, le=730),
    method: str = Query("auto", pattern="^(auto|run_rate|linear_trend)$"),
) -> dict[str, Any]:
    if f is None:
        return EMPTY
    return forecast_mod.forecast(
        db, f.with_dates(None, None), months_ahead=months_ahead,
        history_days=history_days or get_settings().forecast_history_days, method=method,
    )  # fmt: skip
