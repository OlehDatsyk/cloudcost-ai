"""Cost aggregations, computed in PostgreSQL with exact NUMERIC arithmetic.

Every aggregation is for exactly one currency. Amounts in different currencies are never summed, and no exchange
rate is applied anywhere. When a workspace holds several currencies, callers must say which one to show
(``resolve_currency``).

Metrics: ``net`` = cost + discount + tax (what the bill amounts to), ``gross`` = cost before credits and tax,
``discount`` and ``tax``. Date ranges are inclusive and refer to the UTC usage date.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from fastapi import HTTPException
from sqlalchemy import ColumnElement, Select, and_, case, func, literal, select
from sqlalchemy.orm import Session

from app.models import CostRecord

METRICS = ("net", "gross", "discount", "tax")
DIMENSIONS = ("provider", "service", "region", "account", "resource", "charge_type", "usage_date")
TAG_KEY = re.compile(r"^[\w.:\-/@ +=]{1,128}$")
ZERO = Decimal(0)


def metric_expr(metric: str) -> Any:
    if metric == "gross":
        return CostRecord.cost
    if metric == "discount":
        return CostRecord.discount
    if metric == "tax":
        return CostRecord.tax
    return CostRecord.cost + CostRecord.discount + CostRecord.tax


def dimension_expr(dimension: str) -> Any:
    if dimension.startswith("tag:"):
        key = dimension[4:]
        if not TAG_KEY.match(key):
            raise HTTPException(status_code=422, detail="Invalid tag key.")
        return func.coalesce(CostRecord.tags[key].astext, literal("(untagged)"))
    mapping: dict[str, Any] = {
        "provider": CostRecord.provider,
        "service": CostRecord.service,
        "region": func.coalesce(func.nullif(CostRecord.region, ""), literal("(no region)")),
        "account": func.coalesce(func.nullif(CostRecord.account_id, ""), literal("(no account)")),
        "resource": func.coalesce(func.nullif(CostRecord.resource_id, ""), literal("(no resource id)")),
        "charge_type": CostRecord.charge_type,
        "usage_date": func.to_char(CostRecord.usage_date, "YYYY-MM-DD"),
    }
    if dimension not in mapping:
        raise HTTPException(status_code=422, detail=f"Unknown dimension '{dimension}'.")
    return mapping[dimension]


@dataclass
class Filters:
    workspace_id: uuid.UUID
    currency: str
    start: date | None = None
    end: date | None = None
    provider: str | None = None
    service: str | None = None
    account: str | None = None
    region: str | None = None
    charge_type: str | None = None
    tag_key: str | None = None
    tag_value: str | None = None

    def conditions(self, *, with_dates: bool = True) -> list[ColumnElement[bool]]:
        c: list[ColumnElement[bool]] = [
            CostRecord.workspace_id == self.workspace_id,
            CostRecord.currency == self.currency,
        ]
        if with_dates and self.start:
            c.append(CostRecord.usage_date >= self.start)
        if with_dates and self.end:
            c.append(CostRecord.usage_date <= self.end)
        if self.provider:
            c.append(CostRecord.provider == self.provider)
        if self.service:
            c.append(CostRecord.service == self.service)
        if self.account:
            c.append(CostRecord.account_id == self.account)
        if self.region:
            c.append(CostRecord.region == self.region)
        if self.charge_type:
            c.append(CostRecord.charge_type == self.charge_type)
        if self.tag_key:
            if not TAG_KEY.match(self.tag_key):
                raise HTTPException(status_code=422, detail="Invalid tag key.")
            if self.tag_value is not None and self.tag_value != "":
                c.append(CostRecord.tags[self.tag_key].astext == self.tag_value)
            else:
                c.append(CostRecord.tags.has_key(self.tag_key))
        return c

    def with_dates(self, start: date | None, end: date | None) -> Filters:
        return Filters(**{**self.__dict__, "start": start, "end": end})


def dec(value: Any) -> Decimal:
    if value is None:
        return ZERO
    return value if isinstance(value, Decimal) else Decimal(str(value))


def s(value: Any) -> str:
    """Exact decimal string."""
    d = dec(value)
    if d == 0:
        return "0"
    return format(d.normalize(), "f")


# --------------------------------------------------------------------------- currencies


def currencies(db: Session, workspace_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = db.execute(
        select(
            CostRecord.currency,
            func.count(),
            func.sum(metric_expr("net")),
            func.min(CostRecord.usage_date),
            func.max(CostRecord.usage_date),
        )
        .where(CostRecord.workspace_id == workspace_id)
        .group_by(CostRecord.currency)
        .order_by(func.count().desc(), CostRecord.currency)
    ).all()
    return [
        {"currency": cur, "records": n, "net": s(net), "first_date": first, "last_date": last}
        for cur, n, net, first, last in rows
    ]


def resolve_currency(db: Session, workspace_id: uuid.UUID, requested: str | None) -> str | None:
    """The currency to report in. Refuses to pick one when the workspace has several and none was requested."""
    if requested:
        code = requested.strip().upper()
        if not re.fullmatch(r"[A-Z]{3}", code):
            raise HTTPException(status_code=422, detail="currency must be a 3-letter ISO 4217 code.")
        return code
    found = [c["currency"] for c in currencies(db, workspace_id)]
    if not found:
        return None
    if len(found) == 1:
        return str(found[0])
    raise HTTPException(
        status_code=422,
        detail={
            "message": "This workspace has costs in several currencies ("
            + ", ".join(found)
            + "). Choose one: CloudCost never converts or combines currencies.",
            "currencies": found,
        },
    )


# --------------------------------------------------------------------------- totals and breakdowns


def data_range(db: Session, f: Filters) -> tuple[date | None, date | None]:
    first, last = db.execute(
        select(func.min(CostRecord.usage_date), func.max(CostRecord.usage_date)).where(
            *f.conditions(with_dates=False)
        )
    ).one()
    return first, last


def totals(db: Session, f: Filters) -> dict[str, Any]:
    row = db.execute(
        select(
            func.count(),
            func.sum(CostRecord.cost),
            func.sum(CostRecord.discount),
            func.sum(CostRecord.tax),
            func.sum(case((CostRecord.charge_type == "refund", CostRecord.cost), else_=literal(0))),
            func.min(CostRecord.usage_date),
            func.max(CostRecord.usage_date),
        ).where(*f.conditions())
    ).one()
    n, cost, discount, tax, refunds, first, last = row
    net = dec(cost) + dec(discount) + dec(tax)
    return {
        "currency": f.currency,
        "records": n,
        "gross": s(cost),
        "discount": s(discount),
        "tax": s(tax),
        "refunds": s(refunds),
        "net": s(net),
        "first_date": first,
        "last_date": last,
    }


def breakdown(
    db: Session, f: Filters, dimension: str, *, metric: str = "net", limit: int = 20, compare: bool = True
) -> dict[str, Any]:
    dim = dimension_expr(dimension).label("key")
    value = func.sum(metric_expr(metric)).label("value")
    q: Select[Any] = select(dim, value, func.count().label("n")).where(*f.conditions()).group_by(dim)
    rows = db.execute(q.order_by(value.desc().nullslast()).limit(limit + 1)).all()
    total = dec(db.scalar(select(func.sum(metric_expr(metric))).where(*f.conditions())))
    previous: dict[str, Decimal] = {}
    prev_range = None
    if compare and f.start and f.end:
        length = (f.end - f.start).days + 1
        p_end = f.start - timedelta(days=1)
        p_start = p_end - timedelta(days=length - 1)
        prev_range = {"start": p_start, "end": p_end}
        pf = f.with_dates(p_start, p_end)
        keys = [r.key for r in rows[:limit]]
        if keys:
            for key, val in db.execute(
                select(dim, func.sum(metric_expr(metric)))
                .where(*pf.conditions(), dim.in_(keys))
                .group_by(dim)
            ).all():
                previous[key] = dec(val)
    items = []
    for r in rows[:limit]:
        v = dec(r.value)
        item: dict[str, Any] = {
            "key": r.key,
            "value": s(v),
            "records": r.n,
            "share_pct": float(round(v / total * 100, 2)) if total else None,
        }
        if prev_range is not None:
            p = previous.get(r.key, ZERO)
            item["previous"] = s(p)
            item["change"] = s(v - p)
            item["change_pct"] = float(round((v - p) / abs(p) * 100, 2)) if p else None
        items.append(item)
    shown = sum((dec(i["value"]) for i in items), ZERO)
    return {
        "dimension": dimension,
        "metric": metric,
        "currency": f.currency,
        "total": s(total),
        "items": items,
        "other": s(total - shown) if len(rows) > limit else "0",
        "truncated": len(rows) > limit,
        "previous_period": prev_range,
    }


def timeseries(
    db: Session,
    f: Filters,
    *,
    granularity: str = "day",
    group_by: str | None = None,
    metric: str = "net",
    top: int = 6,
) -> dict[str, Any]:
    if granularity not in ("day", "month"):
        raise HTTPException(status_code=422, detail="granularity must be day or month.")
    bucket = (
        func.to_char(CostRecord.usage_date, "YYYY-MM-DD")
        if granularity == "day"
        else func.to_char(CostRecord.usage_date, "YYYY-MM")
    ).label("bucket")
    value = func.sum(metric_expr(metric))
    series_keys: list[str] = []
    if group_by:
        dim = dimension_expr(group_by)
        series_keys = [
            k
            for (k,) in db.execute(
                select(dim).where(*f.conditions()).group_by(dim).order_by(value.desc().nullslast()).limit(top)
            ).all()
        ]
        label = case((dim.in_(series_keys), dim), else_=literal("Other")) if series_keys else literal("Other")
        rows: Any = db.execute(
            select(bucket, label.label("series"), value).where(*f.conditions()).group_by(bucket, "series")
        ).all()
    else:
        rows = [
            (b, "Total", v)
            for b, v in db.execute(select(bucket, value).where(*f.conditions()).group_by(bucket))
        ]
    points: dict[str, dict[str, Any]] = {}
    for b, series, v in rows:
        points.setdefault(b, {"period": b})[series] = s(v)
    names = [*series_keys] if group_by else ["Total"]
    if group_by and any("Other" in p for p in points.values()):
        names.append("Other")
    ordered = [points[k] for k in sorted(points)]
    return {
        "currency": f.currency,
        "granularity": granularity,
        "metric": metric,
        "series": names,
        "points": ordered,
    }


def largest_changes(
    db: Session, f: Filters, *, dimension: str = "service", days: int = 30, limit: int = 10
) -> dict[str, Any]:
    """Compare the last ``days`` days of data with the ``days`` days before (by usage date)."""
    _, last = data_range(db, f)
    if last is None:
        return {"currency": f.currency, "items": [], "current": None, "previous": None}
    end = f.end if f.end and f.end < last else last
    cur_start = end - timedelta(days=days - 1)
    prev_end = cur_start - timedelta(days=1)
    prev_start = prev_end - timedelta(days=days - 1)
    dim = dimension_expr(dimension).label("key")
    net = metric_expr("net")
    in_cur = and_(CostRecord.usage_date >= cur_start, CostRecord.usage_date <= end)
    in_prev = and_(CostRecord.usage_date >= prev_start, CostRecord.usage_date <= prev_end)
    cur_sum = func.sum(case((in_cur, net), else_=literal(0)))
    prev_sum = func.sum(case((in_prev, net), else_=literal(0)))
    base = f.with_dates(prev_start, end)
    rows = db.execute(
        select(dim, cur_sum.label("current"), prev_sum.label("previous"))
        .where(*base.conditions())
        .group_by(dim)
        .order_by(func.abs(cur_sum - prev_sum).desc())
        .limit(limit)
    ).all()
    items = []
    for key, cur, prev in rows:
        c, p = dec(cur), dec(prev)
        if c == p:
            continue
        items.append(
            {
                "key": key,
                "current": s(c),
                "previous": s(p),
                "change": s(c - p),
                "change_pct": float(round((c - p) / abs(p) * 100, 2)) if p else None,
                "new": p == 0 and c != 0,
            }
        )
    return {
        "currency": f.currency,
        "dimension": dimension,
        "current": {"start": cur_start, "end": end},
        "previous": {"start": prev_start, "end": prev_end},
        "items": items,
        "method": f"Sum of net cost per {dimension} for {cur_start} to {end} compared with {prev_start} to "
        f"{prev_end} ({days} days each, by usage date).",
    }


def daily_series(db: Session, f: Filters) -> list[tuple[date, Decimal]]:
    """Daily net cost for the filters, only for days that have records."""
    rows = db.execute(
        select(CostRecord.usage_date, func.sum(metric_expr("net")))
        .where(*f.conditions())
        .group_by(CostRecord.usage_date)
        .order_by(CostRecord.usage_date)
    ).all()
    return [(d, dec(v)) for d, v in rows]


def days_with_data(
    db: Session, workspace_id: uuid.UUID, currency: str, start: date | None, end: date | None
) -> set[date]:
    """Days on which the workspace has any record in ``currency``. Days outside this set are missing data,
    not zero spend."""
    c = [CostRecord.workspace_id == workspace_id, CostRecord.currency == currency]
    if start:
        c.append(CostRecord.usage_date >= start)
    if end:
        c.append(CostRecord.usage_date <= end)
    return set(db.scalars(select(CostRecord.usage_date).where(*c).distinct()).all())
