"""Cost alerts: budget thresholds, projected overspending and recent spending anomalies.

Alerts are evaluated after every import or provider sync, when a budget changes, and on request. Each alert is
stored once (``dedupe_key``) with the explanation and numbers behind it. Alerts are shown in the application only;
no e-mail or chat notifications are sent.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi.encoders import jsonable_encoder
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.analytics import anomaly as anomaly_mod
from app.analytics import budgets as budget_mod
from app.analytics.queries import Filters, currencies
from app.models import Budget, CostAlert, Workspace


def _add(db: Session, workspace_id: uuid.UUID, dedupe: str, **fields: Any) -> bool:
    if "data" in fields:
        fields["data"] = jsonable_encoder(fields["data"])
    stmt = (
        insert(CostAlert)
        .values(id=uuid.uuid4(), workspace_id=workspace_id, dedupe_key=dedupe[:200], **fields)
        .on_conflict_do_nothing(constraint="uq_cost_alert_dedupe")
        .returning(CostAlert.id)
    )
    return db.execute(stmt).first() is not None


def evaluate_budget(db: Session, b: Budget) -> int:
    st = budget_mod.status(db, b)
    created = 0
    explanation = "\n".join(st["explanation"])
    for t in st["thresholds_crossed"]:
        created += _add(
            db,
            b.workspace_id,
            f"budget:{b.id}:{st['month']}:threshold:{t}",
            budget_id=b.id,
            kind="budget_threshold",
            period=st["month"],
            severity="high" if t >= 100 else "medium" if t >= 80 else "low",
            title=f"{b.name}: {st['consumed_pct']} % of the {st['month']} budget used (threshold {t} %)",
            explanation=explanation,
            data={
                **{k: v for k, v in st.items() if k != "explanation"},
                "threshold": t,
                "budget_id": str(b.id),
            },
        )
    if (
        b.alert_on_forecast
        and st["projected_overspend"]
        and not any(t >= 100 for t in st["thresholds_crossed"])
    ):
        created += _add(
            db,
            b.workspace_id,
            f"budget:{b.id}:{st['month']}:forecast",
            budget_id=b.id,
            kind="budget_forecast",
            period=st["month"],
            severity="medium",
            title=f"{b.name}: projected to exceed the {st['month']} budget by {st['projected_overspend']} {b.currency}",
            explanation=explanation,
            data={**{k: v for k, v in st.items() if k != "explanation"}, "budget_id": str(b.id)},
        )
    return created


def evaluate_anomalies(db: Session, workspace: Workspace) -> int:
    created = 0
    for cur in currencies(db, workspace.id):
        f = Filters(workspace_id=workspace.id, currency=cur["currency"])
        result = anomaly_mod.detect(
            db, f, anomaly_mod.params_from_settings(workspace.anomaly_min_amount, window_days=7)
        )
        for a in result["anomalies"]:
            if a["severity"] == "low":
                continue
            created += _add(
                db,
                workspace.id,
                f"anomaly:{cur['currency']}:{a['dimension']}:{a['key']}:{a['type']}:{a['start']}",
                kind="anomaly",
                period=str(a["start"]),
                severity=a["severity"],
                title=f"Unusual {a['type'].replace('_', ' ')}: {a['key']} ({a['start']}"
                + (f" to {a['end']})" if a["end"] != a["start"] else ")"),
                explanation=a["explanation"],
                data={k: (str(v) if k in ("start", "end") else v) for k, v in a.items()},
            )
    return created


def evaluate_workspace(db: Session, workspace_id: uuid.UUID) -> int:
    workspace = db.get(Workspace, workspace_id)
    if workspace is None:
        return 0
    created = 0
    for b in db.scalars(select(Budget).where(Budget.workspace_id == workspace_id)):
        created += evaluate_budget(db, b)
    created += evaluate_anomalies(db, workspace)
    return created
