"""Budgets and cost alerts."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.analytics import budgets as budget_mod
from app.config import get_settings
from app.db import get_db
from app.deps import WorkspaceContext, get_in_workspace, require_role, workspace_context
from app.ingest.normalize import ISO_4217
from app.models import Budget, CostAlert, Role
from app.schemas import alert_out, budget_out
from app.services import alerts as alert_service
from app.services import audit

router = APIRouter(prefix="/api/workspaces/{workspace_id}", tags=["budgets"])


class BudgetIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    scope_type: Literal["total", "provider", "service", "account"] = "total"
    scope_value: str = Field(default="", max_length=200)
    currency: str = Field(min_length=3, max_length=3)
    amount: Decimal = Field(gt=0, le=Decimal("1e12"), max_digits=22, decimal_places=4)
    thresholds: list[int] = Field(default_factory=lambda: [50, 80, 100], max_length=10)
    alert_on_forecast: bool = True

    @field_validator("currency")
    @classmethod
    def _currency(cls, v: str) -> str:
        code = v.strip().upper()
        if code not in ISO_4217:
            raise ValueError("must be an ISO 4217 currency code")
        return code

    @field_validator("thresholds")
    @classmethod
    def _thresholds(cls, v: list[int]) -> list[int]:
        if any(t < 1 or t > 500 for t in v):
            raise ValueError("thresholds must be between 1 and 500 (%)")
        return sorted(set(v))

    @model_validator(mode="after")
    def _scope(self) -> BudgetIn:
        self.scope_value = self.scope_value.strip()
        if self.scope_type == "total":
            self.scope_value = ""
        elif not self.scope_value:
            raise ValueError(f"scope_value is required for a {self.scope_type} budget")
        if self.scope_type == "provider" and self.scope_value not in ("aws", "azure", "gcp"):
            raise ValueError("a provider budget's scope_value must be aws, azure or gcp")
        return self


@router.get("/budgets")
def list_budgets(
    ctx: WorkspaceContext = Depends(workspace_context), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(Budget).where(Budget.workspace_id == ctx.workspace_id).order_by(Budget.created_at)
    ).all()
    return [{**budget_out(b), "status": budget_mod.status(db, b)} for b in rows]


@router.post("/budgets", status_code=status.HTTP_201_CREATED)
def create_budget(
    body: BudgetIn, ctx: WorkspaceContext = Depends(require_role(Role.MEMBER)), db: Session = Depends(get_db)
) -> dict[str, Any]:
    count = db.scalar(select(func.count()).where(Budget.workspace_id == ctx.workspace_id)) or 0
    if count >= get_settings().max_budgets_per_workspace:
        raise HTTPException(status_code=409, detail="This workspace reached its budget limit.")
    b = Budget(workspace_id=ctx.workspace_id, created_by=ctx.user.id, **body.model_dump())
    db.add(b)
    db.flush()
    alert_service.evaluate_budget(db, b)
    audit.record(db, "budget.created", workspace_id=ctx.workspace_id, user_id=ctx.user.id, target_type="budget",
                 target_id=b.id, details={"amount": str(b.amount), "currency": b.currency}, ip_address=ctx.ip)  # fmt: skip
    db.commit()
    return {**budget_out(b), "status": budget_mod.status(db, b)}


@router.get("/budgets/{budget_id}")
def get_budget(
    budget_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(workspace_context),
    db: Session = Depends(get_db),
    month: date | None = None,
) -> dict[str, Any]:
    b = get_in_workspace(db, Budget, budget_id, ctx, "Budget")
    return {**budget_out(b), "status": budget_mod.status(db, b, month)}


@router.put("/budgets/{budget_id}")
def update_budget(
    budget_id: uuid.UUID,
    body: BudgetIn,
    ctx: WorkspaceContext = Depends(require_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    b = get_in_workspace(db, Budget, budget_id, ctx, "Budget")
    for k, v in body.model_dump().items():
        setattr(b, k, v)
    db.flush()
    alert_service.evaluate_budget(db, b)
    audit.record(db, "budget.updated", workspace_id=ctx.workspace_id, user_id=ctx.user.id, target_type="budget",
                 target_id=b.id, ip_address=ctx.ip)  # fmt: skip
    db.commit()
    return {**budget_out(b), "status": budget_mod.status(db, b)}


@router.delete("/budgets/{budget_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_budget(
    budget_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> None:
    b = get_in_workspace(db, Budget, budget_id, ctx, "Budget")
    audit.record(db, "budget.deleted", workspace_id=ctx.workspace_id, user_id=ctx.user.id, target_type="budget",
                 target_id=b.id, details={"name": b.name}, ip_address=ctx.ip)  # fmt: skip
    db.delete(b)
    db.commit()


@router.get("/alerts")
def list_alerts(
    ctx: WorkspaceContext = Depends(workspace_context),
    db: Session = Depends(get_db),
    status_filter: str | None = Query(None, alias="status", pattern="^(open|acknowledged)$"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=100_000),
) -> dict[str, Any]:
    cond = [CostAlert.workspace_id == ctx.workspace_id]
    if status_filter:
        cond.append(CostAlert.status == status_filter)
    total = db.scalar(select(func.count()).where(*cond)) or 0
    open_count = (
        db.scalar(
            select(func.count()).where(CostAlert.workspace_id == ctx.workspace_id, CostAlert.status == "open")
        )
        or 0
    )
    rows = db.scalars(
        select(CostAlert).where(*cond).order_by(CostAlert.created_at.desc()).limit(limit).offset(offset)
    ).all()
    return {"total": total, "open": open_count, "items": [alert_out(a) for a in rows]}


@router.post("/alerts/evaluate")
def evaluate(
    ctx: WorkspaceContext = Depends(require_role(Role.MEMBER)), db: Session = Depends(get_db)
) -> dict[str, int]:
    created = alert_service.evaluate_workspace(db, ctx.workspace_id)
    db.commit()
    return {"created": created}


@router.post("/alerts/{alert_id}/acknowledge")
def acknowledge(
    alert_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    a = get_in_workspace(db, CostAlert, alert_id, ctx, "Alert")
    a.status = "acknowledged"
    a.acknowledged_by = ctx.user.id
    db.commit()
    return alert_out(a)
