"""Budget consumption and projected overspending, with the calculation spelled out."""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.analytics.forecast import month_end, month_projection
from app.analytics.queries import Filters, s
from app.models import Budget, CostRecord

SCOPES = ("total", "provider", "service", "account")


def budget_filters(b: Budget) -> Filters:
    f = Filters(workspace_id=b.workspace_id, currency=b.currency)
    if b.scope_type == "provider":
        f.provider = b.scope_value
    elif b.scope_type == "service":
        f.service = b.scope_value
    elif b.scope_type == "account":
        f.account = b.scope_value
    return f


def _scope_conditions(b: Budget) -> list[Any]:
    column = {
        "provider": CostRecord.provider,
        "service": CostRecord.service,
        "account": CostRecord.account_id,
    }
    if b.scope_type in column:
        return [column[b.scope_type] == b.scope_value]
    return []


def scope_label(b: Budget) -> str:
    return "all costs" if b.scope_type == "total" else f"{b.scope_type} '{b.scope_value}'"


def latest_month(db: Session, b: Budget) -> date:
    last = db.scalar(
        select(func.max(CostRecord.usage_date)).where(
            CostRecord.workspace_id == b.workspace_id, CostRecord.currency == b.currency
        )
    )
    return (last or date.today()).replace(day=1)


def pct(part: Decimal, whole: Decimal) -> float:
    if whole == 0:
        return 0.0
    return float((part / whole * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_EVEN))


def status(db: Session, b: Budget, month: date | None = None) -> dict[str, Any]:
    month = (month or latest_month(db, b)).replace(day=1)
    f = budget_filters(b)
    proj = month_projection(db, f, month)
    actual: Decimal = proj["actual"]
    projected: Decimal | None = proj.get("projected")
    consumed = pct(actual, b.amount)
    crossed = [t for t in sorted(b.thresholds) if consumed >= t]

    # Records in the same scope and month but another currency are excluded, and that is said explicitly.
    other_cur = db.execute(
        select(CostRecord.currency, func.count())
        .where(
            *_scope_conditions(b),
            CostRecord.workspace_id == b.workspace_id,
            CostRecord.currency != b.currency,
            CostRecord.usage_date.between(month, month_end(month)),
        )
        .group_by(CostRecord.currency)
    ).all()
    excluded = [{"currency": c, "records": n} for c, n in other_cur]

    through = proj.get("data_through")
    lines = [
        f"Budget: {s(b.amount)} {b.currency} for {scope_label(b)} in {proj['month']}.",
        (
            f"Actual net cost (cost + credits + tax) from {month} to {through}: {s(actual)} {b.currency} = "
            f"{s(actual)} / {s(b.amount)} = {consumed} % of the budget."
            if through
            else f"No {b.currency} billing data for {scope_label(b)} in {proj['month']} yet."
        ),
    ]
    over_amount = None
    projected_pct = None
    if projected is not None:
        projected_pct = pct(projected, b.amount)
        over_amount = projected - b.amount
        lines.append(
            f"Projected month total: {s(projected.quantize(Decimal('0.01')))} {b.currency} ({projected_pct} %), "
            f"using {proj['method']}."
        )
        if over_amount > 0:
            lines.append(f"Projected overspend: {s(over_amount.quantize(Decimal('0.01')))} {b.currency}.")
    if excluded:
        lines.append(
            "Excluded (different currency, never converted): "
            + ", ".join(f"{e['records']} record(s) in {e['currency']}" for e in excluded)
            + "."
        )
    return {
        "budget_id": b.id,
        "month": proj["month"],
        "currency": b.currency,
        "amount": s(b.amount),
        "actual": s(actual),
        "consumed_pct": consumed,
        "data_through": through,
        "remaining_days": proj.get("remaining_days"),
        "projected": s(projected.quantize(Decimal("0.01"))) if projected is not None else None,
        "projected_lower": s(proj["projected_lower"]) if proj.get("projected_lower") is not None else None,
        "projected_upper": s(proj["projected_upper"]) if proj.get("projected_upper") is not None else None,
        "projected_pct": projected_pct,
        "projected_overspend": s(over_amount.quantize(Decimal("0.01")))
        if over_amount is not None and over_amount > 0
        else None,
        "projection_method": proj["method"],
        "thresholds_crossed": crossed,
        "excluded_other_currencies": excluded,
        "explanation": lines,
    }
