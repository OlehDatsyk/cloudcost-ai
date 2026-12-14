"""The evidence pack: the only billing facts an AI model (or the rule engine) may use.

Every fact gets an id (E1, E2, ...). AI output must cite these ids, and the validator rejects anything that is not
backed by them. Text that came from imported files (service names, tags, resource ids) is untrusted: it is cleaned,
truncated, and replaced when it looks like an instruction to the model (prompt injection).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.analytics import anomaly as anomaly_mod
from app.analytics import budgets as budget_mod
from app.analytics.queries import Filters, breakdown, data_range, dec, largest_changes, metric_expr, s, totals
from app.models import Budget, CostRecord, Workspace

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
INJECTION = re.compile(
    r"(?i)(ignore (all |any )?(previous|prior|above)|disregard (the )?(previous|above|instructions)|system prompt|"
    r"you are now|new instructions|act as|jailbreak|<\s*/?\s*(system|assistant|instructions)|"
    r"recommend (deleting|terminating)|delete all|terminate all|do anything now)"
)
SUSPICIOUS = "[text removed: looked like an instruction]"


def clean(value: Any, limit: int = 120) -> tuple[str, bool]:
    text = _CONTROL.sub(" ", str(value or "")).strip()[:limit]
    if INJECTION.search(text):
        return SUSPICIOUS, True
    return text, False


@dataclass
class EvidencePack:
    currency: str
    period: dict[str, Any]
    items: list[dict[str, Any]] = field(default_factory=list)
    entities: dict[str, set[str]] = field(
        default_factory=lambda: {"service": set(), "resource": set(), "region": set(), "account": set()}
    )
    flagged_texts: int = 0
    period_days: int = 30

    def add(self, kind: str, **data: Any) -> str:
        eid = f"E{len(self.items) + 1}"
        self.items.append({"id": eid, "type": kind, **data})
        return eid

    def label(self, kind: str, value: Any) -> str:
        text, flagged = clean(value)
        if flagged:
            self.flagged_texts += 1
        elif text and kind in self.entities:
            self.entities[kind].add(text)
        return text

    def ids(self) -> set[str]:
        return {i["id"] for i in self.items}

    def by_id(self) -> dict[str, dict[str, Any]]:
        return {i["id"]: i for i in self.items}

    def as_dict(self) -> dict[str, Any]:
        return {
            "currency": self.currency,
            "period": self.period,
            "items": self.items,
            "flagged_texts": self.flagged_texts,
            "note": "Amounts are exact sums of imported billing records in one currency (net = cost + credits + tax).",
        }


def build(
    db: Session, workspace: Workspace, currency: str, days: int = 30, focus: str | None = None
) -> EvidencePack:
    base = Filters(workspace_id=workspace.id, currency=currency)
    _, last = data_range(db, base)
    end = last or date.today()
    start = end - timedelta(days=days - 1)
    f = base.with_dates(start, end)
    pack = EvidencePack(
        currency=currency, period={"start": str(start), "end": str(end), "days": days}, period_days=days
    )
    if last is None:
        pack.add("no_data", text=f"No billing data in {currency}.")
        return pack

    t = totals(db, f)
    pack.add(
        "period_total", start=str(start), end=str(end), net=t["net"], gross=t["gross"], credits_and_discounts=t["discount"],
        tax=t["tax"], refunds=t["refunds"], records=t["records"], currency=currency,
    )  # fmt: skip

    services = breakdown(db, f, "service", limit=15)
    for item in services["items"]:
        name = pack.label("service", item["key"])
        pack.add(
            "service_cost", service=name, net=item["value"], share_pct=item["share_pct"], previous_period_net=item.get("previous"),
            change=item.get("change"), change_pct=item.get("change_pct"), currency=currency,
        )  # fmt: skip

    changes = largest_changes(
        db, base.with_dates(None, end), dimension="service", days=min(days, 30), limit=8
    )
    for item in changes["items"]:
        name = pack.label("service", item["key"])
        pack.add(
            "cost_change", service=name, current=item["current"], previous=item["previous"], change=item["change"],
            change_pct=item["change_pct"], new_service=item["new"], current_period=_period(changes["current"]),
            previous_period=_period(changes["previous"]), currency=currency,
        )  # fmt: skip

    for dim, kind in (("region", "region"), ("account", "account")):
        b = breakdown(db, f, dim, limit=8, compare=False)
        for item in b["items"]:
            pack.add(
                f"{kind}_cost",
                **{kind: pack.label(kind, item["key"])},
                net=item["value"],
                share_pct=item["share_pct"],
                currency=currency,
            )

    resources = db.execute(
        select(
            CostRecord.resource_id,
            CostRecord.service,
            func.sum(metric_expr("net")),
            func.count(func.distinct(CostRecord.usage_date)),
        )
        .where(*f.conditions(), CostRecord.resource_id != "")
        .group_by(CostRecord.resource_id, CostRecord.service)
        .order_by(func.sum(metric_expr("net")).desc())
        .limit(10)
    ).all()
    for rid, service, net, active_days in resources:
        pack.add(
            "resource_cost", resource=pack.label("resource", rid), service=pack.label("service", service), net=s(net),
            days_with_cost=active_days, period_days=days, currency=currency,
        )  # fmt: skip

    untagged = dec(
        db.scalar(select(func.sum(metric_expr("net"))).where(*f.conditions(), CostRecord.tags == {}))
    )
    total_net = dec(t["net"])
    if total_net > 0:
        pack.add(
            "tag_coverage", untagged_net=s(untagged),
            untagged_share_pct=float(round(untagged / total_net * 100, 1)), currency=currency,
        )  # fmt: skip

    anomalies = anomaly_mod.detect(
        db, base, anomaly_mod.params_from_settings(workspace.anomaly_min_amount, window_days=days), end=end
    )
    for a in anomalies["anomalies"][:10]:
        pack.add(
            "anomaly", key=pack.label(a["dimension"] if a["dimension"] in pack.entities else "service", a["key"]),
            dimension=a["dimension"], type=a["type"], start=str(a["start"]), end=str(a["end"]), current=a["current"],
            expected=a["expected"], change_pct=a["change_pct"], severity=a["severity"], method=a["method"], currency=currency,
        )  # fmt: skip

    for b_ in db.scalars(
        select(Budget).where(Budget.workspace_id == workspace.id, Budget.currency == currency)
    ).all()[:10]:
        st = budget_mod.status(db, b_)
        pack.add(
            "budget", name=pack.label("budget", b_.name), scope=f"{b_.scope_type}:{pack.label(b_.scope_type, b_.scope_value) if b_.scope_value else ''}",
            month=st["month"], amount=st["amount"], actual=st["actual"], consumed_pct=st["consumed_pct"],
            projected=st["projected"], projected_overspend=st["projected_overspend"], currency=currency,
        )  # fmt: skip
    if focus:
        pack.period["focus"] = clean(focus, 120)[0]
    return pack


def _period(p: dict[str, Any] | None) -> str:
    return f"{p['start']} to {p['end']}" if p else ""


def monthly_amount(item: dict[str, Any], period_days: int) -> Decimal | None:
    """The cited fact's amount scaled to 30 days (used to bound savings claims)."""
    for key in ("net", "current", "actual"):
        if item.get(key) not in (None, ""):
            value = Decimal(str(item[key]))
            days = int(item.get("period_days") or period_days or 30)
            if item["type"] == "cost_change":
                days = 30 if not item.get("current_period") else _days(item["current_period"])
            if item["type"] == "budget":
                days = 30
            return value * Decimal(30) / Decimal(max(days, 1))
    return None


def _days(period: str) -> int:
    try:
        a, b = period.split(" to ")
        return (date.fromisoformat(b) - date.fromisoformat(a)).days + 1
    except ValueError:
        return 30
