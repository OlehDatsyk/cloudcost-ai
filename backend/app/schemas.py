"""Response shapes shared by several routers. Money is serialised as strings to keep exact decimals."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.models import AIAnalysis, BillingImport, Budget, CloudAccount, CostAlert, User, Workspace


def money(value: Decimal | int | float | None, places: int = 2) -> str | None:
    """Exact decimal as a string, rounded half-even to ``places`` for display (stored values keep 10 places)."""
    if value is None:
        return None
    d = value if isinstance(value, Decimal) else Decimal(str(value))
    q = Decimal(1).scaleb(-places)
    return str(d.quantize(q))


def exact(value: Decimal | None) -> str | None:
    """Exact decimal without trailing zeros (for exports and calculations shown in explanations)."""
    if value is None:
        return None
    text = format(value.normalize(), "f")
    return text if text not in ("-0",) else "0"


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    email: str
    full_name: str
    last_workspace_id: uuid.UUID | None = None
    created_at: datetime


def user_out(user: User) -> UserOut:
    return UserOut.model_validate(user)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 - OAuth token type, not a secret
    expires_in: int
    user: UserOut


def workspace_out(w: Workspace, role: str) -> dict[str, Any]:
    return {
        "id": w.id,
        "name": w.name,
        "ai_enabled": w.ai_enabled,
        "anomaly_min_amount": exact(w.anomaly_min_amount),
        "role": role,
        "created_at": w.created_at,
    }


def cloud_account_out(a: CloudAccount) -> dict[str, Any]:
    return {
        "id": a.id,
        "provider": a.provider,
        "name": a.name,
        "external_id": a.external_id,
        "connection_type": a.connection_type,
        "status": a.status,
        "settings": a.settings,
        # Never the credentials themselves: only whether they exist and a non-secret hint.
        "credentials_configured": bool(a.credentials_encrypted),
        "credentials_hint": a.credentials_hint,
        "credentials_updated_at": a.credentials_updated_at,
        "last_verified_at": a.last_verified_at,
        "last_sync_at": a.last_sync_at,
        "last_error": a.last_error,
        "created_at": a.created_at,
    }


def import_out(i: BillingImport, *, full: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": i.id,
        "cloud_account_id": i.cloud_account_id,
        "source": i.source,
        "provider": i.provider,
        "detected_format": i.detected_format,
        "filename": i.filename,
        "sha256": i.sha256,
        "size_bytes": i.size_bytes,
        "status": i.status,
        "rows_total": i.rows_total,
        "rows_imported": i.rows_imported,
        "rows_duplicate": i.rows_duplicate,
        "rows_rejected": i.rows_rejected,
        "rows_skipped": i.rows_skipped,
        "totals": i.totals,
        "period_start": i.period_start,
        "period_end": i.period_end,
        "error_message": i.error_message,
        "warnings": i.warnings,
        "created_by": i.created_by,
        "created_at": i.created_at,
        "completed_at": i.completed_at,
    }
    if full:
        out["errors"] = i.errors
        out["options"] = i.options
    return out


def budget_out(b: Budget) -> dict[str, Any]:
    return {
        "id": b.id,
        "name": b.name,
        "scope_type": b.scope_type,
        "scope_value": b.scope_value,
        "currency": b.currency,
        "amount": exact(b.amount),
        "thresholds": b.thresholds,
        "alert_on_forecast": b.alert_on_forecast,
        "created_at": b.created_at,
        "updated_at": b.updated_at,
    }


def alert_out(a: CostAlert) -> dict[str, Any]:
    return {
        "id": a.id,
        "budget_id": a.budget_id,
        "kind": a.kind,
        "period": a.period,
        "severity": a.severity,
        "title": a.title,
        "explanation": a.explanation,
        "data": a.data,
        "status": a.status,
        "created_at": a.created_at,
    }


def analysis_out(a: AIAnalysis, *, full: bool = True) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": a.id,
        "task": a.task,
        "title": a.title,
        "params": a.params,
        "source": a.source,
        "provider": a.provider,
        "model": a.model,
        "created_by": a.created_by,
        "created_at": a.created_at,
    }
    if full:
        out.update(output=a.output, evidence=a.evidence, validation=a.validation, input_chars=a.input_chars)
    return out
