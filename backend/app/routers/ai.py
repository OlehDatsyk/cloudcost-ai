"""AI analyses (or their rule-based equivalents) grounded in the workspace's billing evidence."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai import evidence as evidence_mod
from app.ai import tasks
from app.ai.providers import AIError, AINotConfigured, get_provider, provider_status
from app.analytics.queries import resolve_currency
from app.config import get_settings
from app.db import get_db
from app.deps import WorkspaceContext, get_in_workspace, require_role, workspace_context
from app.models import AIAnalysis, Role
from app.ratelimit import enforce
from app.schemas import analysis_out
from app.services import audit, usage

router = APIRouter(prefix="/api/workspaces/{workspace_id}/ai", tags=["ai"])


class AnalysisIn(BaseModel):
    task: Literal["summary", "explain_change", "recommendations", "management_report", "glossary"]
    currency: str | None = Field(default=None, max_length=3)
    days: int = Field(default=30, ge=7, le=180)
    focus: str | None = Field(default=None, max_length=200)
    use_ai: bool = True


@router.get("/status")
def ai_status(
    ctx: WorkspaceContext = Depends(workspace_context), db: Session = Depends(get_db)
) -> dict[str, Any]:
    s = get_settings()
    return {
        **provider_status(),
        "workspace_enabled": ctx.workspace.ai_enabled,
        "requests_today": usage.used(db, ctx.workspace_id, "ai"),
        "requests_per_day": s.ai_requests_per_day_per_workspace,
        "max_input_chars": s.ai_max_input_chars,
        "max_output_tokens": s.ai_max_output_tokens,
    }


@router.post("/analyses", status_code=status.HTTP_201_CREATED)
def run_analysis(
    body: AnalysisIn,
    request: Request,
    ctx: WorkspaceContext = Depends(require_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    s = get_settings()
    enforce(request, "ai", limit=20, window_seconds=300, subject=str(ctx.user.id))
    if body.task == "glossary" and not (body.focus or "").strip():
        raise HTTPException(status_code=422, detail="Enter the billing term to explain.")
    currency = None
    pack: evidence_mod.EvidencePack | None = None
    if body.task != "glossary":
        currency = resolve_currency(db, ctx.workspace_id, body.currency)
        if currency is None:
            raise HTTPException(
                status_code=409, detail="Import billing data first: analyses are based only on your data."
            )
        pack = evidence_mod.build(db, ctx.workspace, currency, days=body.days, focus=body.focus)
    else:
        pack = evidence_mod.EvidencePack(currency="", period={})

    use_ai = body.use_ai and ctx.workspace.ai_enabled and provider_status()["configured"]
    record = AIAnalysis(
        workspace_id=ctx.workspace_id,
        task=body.task,
        title=tasks.TASK_TITLES[body.task]
        + (f": {evidence_mod.clean(body.focus)[0]}" if body.task == "glossary" and body.focus else ""),
        params={"currency": currency, "days": body.days, "focus": body.focus, "use_ai": body.use_ai},
        evidence=pack.as_dict(),
        created_by=ctx.user.id,
    )
    ai_failure: str | None = None
    if use_ai:
        usage.consume(db, ctx.workspace_id, "ai", s.ai_requests_per_day_per_workspace, "AI analyses")
        db.commit()  # count the request even if the provider then fails
        prompt, dropped_items = tasks.user_prompt(body.task, pack, s.ai_max_input_chars, body.focus)
        try:
            provider = get_provider()
            raw = provider.complete(tasks.SYSTEM, prompt, tasks.SCHEMAS[body.task], f"cloudcost_{body.task}")
            output, report = tasks.validate_output(body.task, raw, pack)
        except AINotConfigured as exc:
            ai_failure = exc.message
        except AIError as exc:
            ai_failure = f"The AI provider failed: {exc.message}"
        except tasks.InvalidOutput as exc:
            ai_failure = f"The AI output failed validation ({exc}) and was discarded."
        else:
            report["evidence_items_omitted_for_length"] = dropped_items
            record.source, record.provider, record.model = "ai", provider.name, provider.model
            record.input_chars = len(prompt) + len(tasks.SYSTEM)
            record.output, record.validation = output, report
    if record.source != "ai":
        record.source = "rules"
        record.output = tasks.rules_output(body.task, pack, ctx.workspace.anomaly_min_amount, body.focus)
        note = "Rule-based output computed directly from the billing data."
        if ai_failure:
            note += f" {ai_failure} Showing the rule-based analysis instead."
        elif body.use_ai and not ctx.workspace.ai_enabled:
            note += " AI is switched off for this workspace."
        elif body.use_ai:
            note += " No AI provider is configured on this server."
        record.validation = {
            "dropped": [],
            "savings_removed": [],
            "note": note,
            "ai_failed": bool(ai_failure),
        }
    if pack.flagged_texts:
        record.validation["flagged_texts"] = pack.flagged_texts
    db.add(record)
    db.flush()
    audit.record(db, "ai.analysis", workspace_id=ctx.workspace_id, user_id=ctx.user.id, target_type="ai_analysis",
                 target_id=record.id, details={"task": body.task, "source": record.source}, ip_address=ctx.ip)  # fmt: skip
    db.commit()
    return analysis_out(record)


@router.get("/analyses")
def list_analyses(
    ctx: WorkspaceContext = Depends(workspace_context),
    db: Session = Depends(get_db),
    limit: int = Query(30, ge=1, le=100),
    offset: int = Query(0, ge=0, le=100_000),
) -> dict[str, Any]:
    total = db.scalar(select(func.count()).where(AIAnalysis.workspace_id == ctx.workspace_id)) or 0
    rows = db.scalars(
        select(AIAnalysis)
        .where(AIAnalysis.workspace_id == ctx.workspace_id)
        .order_by(AIAnalysis.created_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return {"total": total, "items": [analysis_out(a, full=False) for a in rows]}


@router.get("/analyses/{analysis_id}")
def get_analysis(
    analysis_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context), db: Session = Depends(get_db)
) -> dict[str, Any]:
    return analysis_out(get_in_workspace(db, AIAnalysis, analysis_id, ctx, "Analysis"))


@router.delete("/analyses/{analysis_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_analysis(
    analysis_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> None:
    db.delete(get_in_workspace(db, AIAnalysis, analysis_id, ctx, "Analysis"))
    db.commit()
