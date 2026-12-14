"""Cloud accounts: manual (CSV-only) or connected through a provider's read-only billing API.

Credentials are write-only: they can be set, replaced or removed, never read back. Only admins and owners can
manage them. An account is only reported as "connected" after a successful read-only verification call.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.cloud import ADAPTERS, get_adapter
from app.cloud.http import ProviderError
from app.config import get_settings
from app.db import get_db
from app.deps import WorkspaceContext, get_in_workspace, require_role, workspace_context
from app.models import BillingImport, CloudAccount, Role
from app.ratelimit import enforce
from app.schemas import cloud_account_out, import_out
from app.services import audit, imports, sync

router = APIRouter(prefix="/api/workspaces/{workspace_id}/cloud-accounts", tags=["cloud accounts"])

Provider = Literal["aws", "azure", "gcp"]


class AccountIn(BaseModel):
    provider: Provider
    name: str = Field(min_length=1, max_length=120)
    external_id: str = Field(default="", max_length=200)
    connection_type: Literal["manual", "api"] = "manual"
    settings: dict[str, str] = Field(default_factory=dict)
    credentials: dict[str, str] | None = None

    @model_validator(mode="after")
    def _limits(self) -> AccountIn:
        for d in (self.settings, self.credentials or {}):
            if len(d) > 10 or any(len(k) > 60 or len(v) > 20_000 for k, v in d.items()):
                raise ValueError("settings and credentials are limited to 10 short fields")
        return self


class AccountPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    external_id: str | None = Field(default=None, max_length=200)
    settings: dict[str, str] | None = None


class CredentialsIn(BaseModel):
    credentials: dict[str, str]

    @model_validator(mode="after")
    def _limits(self) -> CredentialsIn:
        if len(self.credentials) > 10 or any(
            len(k) > 60 or len(v) > 20_000 for k, v in self.credentials.items()
        ):
            raise ValueError("credentials are limited to 10 short fields")
        return self


class SyncIn(BaseModel):
    start: date
    end: date


def _clean_settings(provider: str, settings: dict[str, str]) -> dict[str, str]:
    allowed = {f.name for f in get_adapter(provider).setting_fields}
    return {k: v.strip()[:500] for k, v in settings.items() if k in allowed}


@router.get("")
def list_accounts(
    ctx: WorkspaceContext = Depends(workspace_context), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(CloudAccount)
        .where(CloudAccount.workspace_id == ctx.workspace_id)
        .order_by(CloudAccount.created_at)
    ).all()
    return [cloud_account_out(a) for a in rows]


@router.get("/providers")
def providers(ctx: WorkspaceContext = Depends(workspace_context)) -> list[dict[str, Any]]:
    return [a.describe() for a in ADAPTERS.values()]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_account(
    body: AccountIn,
    ctx: WorkspaceContext = Depends(require_role(Role.ADMIN)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    count = db.scalar(select(func.count()).where(CloudAccount.workspace_id == ctx.workspace_id)) or 0
    if count >= get_settings().max_cloud_accounts_per_workspace:
        raise HTTPException(status_code=409, detail="This workspace reached its cloud account limit.")
    account = CloudAccount(
        workspace_id=ctx.workspace_id,
        provider=body.provider,
        name=" ".join(body.name.split()),
        external_id=body.external_id.strip(),
        connection_type=body.connection_type,
        status="manual" if body.connection_type == "manual" else "not_connected",
        settings=_clean_settings(body.provider, body.settings),
        created_by=ctx.user.id,
    )
    if body.connection_type == "api" and body.credentials:
        try:
            get_adapter(body.provider).check_inputs(body.credentials, account.settings)
        except ProviderError as exc:
            raise HTTPException(status_code=422, detail=exc.message) from exc
        sync.store_credentials(account, body.credentials)
    db.add(account)
    db.flush()
    audit.record(
        db, "cloud_account.created", workspace_id=ctx.workspace_id, user_id=ctx.user.id, target_type="cloud_account",
        target_id=account.id, details={"provider": account.provider, "connection_type": account.connection_type,
        "credentials_set": bool(account.credentials_encrypted)}, ip_address=ctx.ip,
    )  # fmt: skip
    db.commit()
    return cloud_account_out(account)


@router.get("/{account_id}")
def get_account(
    account_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context), db: Session = Depends(get_db)
) -> dict[str, Any]:
    account = get_in_workspace(db, CloudAccount, account_id, ctx, "Cloud account")
    syncs = db.scalars(
        select(BillingImport)
        .where(BillingImport.workspace_id == ctx.workspace_id, BillingImport.cloud_account_id == account.id)
        .order_by(BillingImport.created_at.desc())
        .limit(20)
    ).all()
    return {**cloud_account_out(account), "imports": [import_out(i) for i in syncs]}


@router.patch("/{account_id}")
def update_account(
    account_id: uuid.UUID,
    body: AccountPatch,
    ctx: WorkspaceContext = Depends(require_role(Role.ADMIN)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    account = get_in_workspace(db, CloudAccount, account_id, ctx, "Cloud account")
    if body.name is not None:
        account.name = " ".join(body.name.split())
    if body.external_id is not None:
        account.external_id = body.external_id.strip()
    if body.settings is not None:
        account.settings = _clean_settings(account.provider, body.settings)
        if account.connection_type == "api" and account.status == "connected":
            account.status = "not_connected"  # settings changed: verify again
    audit.record(db, "cloud_account.updated", workspace_id=ctx.workspace_id, user_id=ctx.user.id,
                 target_type="cloud_account", target_id=account.id, ip_address=ctx.ip)  # fmt: skip
    db.commit()
    return cloud_account_out(account)


@router.put("/{account_id}/credentials")
def set_credentials(
    account_id: uuid.UUID,
    body: CredentialsIn,
    ctx: WorkspaceContext = Depends(require_role(Role.ADMIN)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    account = get_in_workspace(db, CloudAccount, account_id, ctx, "Cloud account")
    try:
        get_adapter(account.provider).check_inputs(body.credentials, account.settings)
    except ProviderError as exc:
        raise HTTPException(status_code=422, detail=exc.message) from exc
    sync.store_credentials(account, body.credentials)
    account.connection_type = "api"
    account.status = "not_connected"
    account.last_error = ""
    audit.record(db, "cloud_account.credentials_set", workspace_id=ctx.workspace_id, user_id=ctx.user.id,
                 target_type="cloud_account", target_id=account.id, ip_address=ctx.ip)  # fmt: skip
    db.commit()
    return cloud_account_out(account)


@router.delete("/{account_id}/credentials")
def remove_credentials(
    account_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_role(Role.ADMIN)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    account = get_in_workspace(db, CloudAccount, account_id, ctx, "Cloud account")
    account.credentials_encrypted = None
    account.credentials_hint = ""
    account.connection_type = "manual"
    account.status = "manual"
    audit.record(db, "cloud_account.credentials_removed", workspace_id=ctx.workspace_id, user_id=ctx.user.id,
                 target_type="cloud_account", target_id=account.id, ip_address=ctx.ip)  # fmt: skip
    db.commit()
    return cloud_account_out(account)


@router.post("/{account_id}/verify")
def verify_account(
    account_id: uuid.UUID,
    request: Request,
    ctx: WorkspaceContext = Depends(require_role(Role.ADMIN)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    enforce(request, "verify", limit=20, window_seconds=3600, subject=str(ctx.workspace_id))
    account = get_in_workspace(db, CloudAccount, account_id, ctx, "Cloud account")
    try:
        message = sync.verify(db, account)
        ok = True
    except ProviderError as exc:
        message, ok = exc.message, False
    audit.record(db, "cloud_account.verified" if ok else "cloud_account.verify_failed", workspace_id=ctx.workspace_id,
                 user_id=ctx.user.id, target_type="cloud_account", target_id=account.id, ip_address=ctx.ip)  # fmt: skip
    db.commit()
    return {"ok": ok, "message": message, "account": cloud_account_out(account)}


@router.post("/{account_id}/sync", status_code=status.HTTP_202_ACCEPTED)
def sync_account(
    account_id: uuid.UUID,
    body: SyncIn,
    request: Request,
    ctx: WorkspaceContext = Depends(require_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    s = get_settings()
    enforce(
        request,
        "sync",
        limit=s.syncs_per_hour_per_workspace,
        window_seconds=3600,
        subject=str(ctx.workspace_id),
    )
    account = get_in_workspace(db, CloudAccount, account_id, ctx, "Cloud account")
    if account.connection_type != "api" or not account.credentials_encrypted:
        raise HTTPException(
            status_code=409,
            detail="This account is not connected to the provider API. Add credentials, or import billing CSV files.",
        )
    today = datetime.now(UTC).date()
    if body.start > body.end:
        raise HTTPException(status_code=422, detail="start must be on or before end.")
    if body.end > today:
        raise HTTPException(status_code=422, detail="end cannot be in the future.")
    if (body.end - body.start).days + 1 > s.provider_max_sync_days:
        raise HTTPException(
            status_code=422, detail=f"Sync at most {s.provider_max_sync_days} days at a time."
        )
    if body.start < today - timedelta(days=365 * 3):
        raise HTTPException(
            status_code=422, detail="Providers keep at most about 13 months to 3 years of data."
        )
    running = db.scalar(
        select(BillingImport.id).where(
            BillingImport.cloud_account_id == account.id, BillingImport.status.in_(("pending", "processing"))
        )
    )
    if running:
        raise HTTPException(status_code=409, detail="A sync of this account is already running.")
    imp = BillingImport(
        workspace_id=ctx.workspace_id,
        cloud_account_id=account.id,
        source="api",
        provider=account.provider,
        detected_format=f"{account.provider}_api",
        filename=f"{get_adapter(account.provider).api_name} {body.start} to {body.end}",
        options=sync.sync_options(body.start, body.end),
        status="pending",
        created_by=ctx.user.id,
    )
    db.add(imp)
    db.flush()
    audit.record(db, "cloud_account.sync_started", workspace_id=ctx.workspace_id, user_id=ctx.user.id,
                 target_type="billing_import", target_id=imp.id, details=imp.options, ip_address=ctx.ip)  # fmt: skip
    db.commit()
    imports.schedule(imp.id)
    db.refresh(imp)
    return import_out(imp, full=True)


@router.delete("/{account_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_account(
    account_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_role(Role.ADMIN)),
    db: Session = Depends(get_db),
) -> None:
    """Deletes the account and its credentials. Imported cost records are kept (their imports stay listed)."""
    account = get_in_workspace(db, CloudAccount, account_id, ctx, "Cloud account")
    audit.record(db, "cloud_account.deleted", workspace_id=ctx.workspace_id, user_id=ctx.user.id,
                 target_type="cloud_account", target_id=account.id, details={"name": account.name}, ip_address=ctx.ip)  # fmt: skip
    db.delete(account)
    db.commit()
