"""Billing imports: CSV uploads (and the history of provider syncs, which are imports too)."""

from __future__ import annotations

import csv
import hashlib
import io
import re
import uuid
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.deps import WorkspaceContext, get_in_workspace, require_role, workspace_context
from app.ingest.formats import FORMAT_BY_NAME, GENERIC_COLUMNS
from app.ingest.normalize import ISO_4217, get_zone
from app.ingest.pipeline import gzip_bytes
from app.models import BillingImport, CloudAccount, CostRecord, ImportFile, Role
from app.ratelimit import enforce
from app.schemas import import_out
from app.services import audit, imports

router = APIRouter(prefix="/api/workspaces/{workspace_id}/imports", tags=["imports"])

SAFE_NAME = re.compile(r"[^A-Za-z0-9._ -]")


def content_disposition(filename: str) -> str:
    safe = SAFE_NAME.sub("_", filename)[:150] or "download"
    return f'attachment; filename="{safe}"'


@router.get("")
def list_imports(
    ctx: WorkspaceContext = Depends(workspace_context),
    db: Session = Depends(get_db),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=100_000),
) -> dict[str, Any]:
    total = db.scalar(select(func.count()).where(BillingImport.workspace_id == ctx.workspace_id)) or 0
    rows = db.scalars(
        select(BillingImport)
        .where(BillingImport.workspace_id == ctx.workspace_id)
        .order_by(BillingImport.created_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return {"total": total, "items": [import_out(i) for i in rows]}


@router.get("/template.csv")
def template(ctx: WorkspaceContext = Depends(workspace_context)) -> Response:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(GENERIC_COLUMNS)
    w.writerow(["aws", "111111111111", "Example production", "Amazon EC2", "i-0abc123", "eu-west-2", "2026-11-01",
                "24", "Hrs", "GBP", "12.4800", "-1.2500", "0", "usage", '{"team":"web"}'])  # fmt: skip
    return Response(
        buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": content_disposition("cloudcost_template.csv")},
    )


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def upload(
    request: Request,
    file: UploadFile = File(...),
    format: str = Form("auto"),
    provider: str = Form(""),
    default_currency: str = Form(""),
    timezone: str = Form("UTC"),
    date_format: str = Form("auto"),
    on_overlap: str = Form("skip_duplicates"),
    cloud_account_id: str = Form(""),
    ctx: WorkspaceContext = Depends(require_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    s = get_settings()
    enforce(
        request,
        "import",
        limit=s.imports_per_hour_per_workspace,
        window_seconds=3600,
        subject=str(ctx.workspace_id),
    )
    filename = (file.filename or "upload.csv").replace("\\", "/").rsplit("/", 1)[-1][:255]
    if not filename.lower().endswith((".csv", ".csv.gz", ".gz", ".txt")):
        raise HTTPException(status_code=422, detail="Upload a .csv file (or a gzip-compressed .csv.gz).")
    if format != "auto" and format not in FORMAT_BY_NAME:
        raise HTTPException(status_code=422, detail="Unknown format.")
    if provider and provider not in ("aws", "azure", "gcp"):
        raise HTTPException(status_code=422, detail="provider must be aws, azure or gcp.")
    currency = default_currency.strip().upper()
    if currency and currency not in ISO_4217:
        raise HTTPException(
            status_code=422, detail="default_currency must be an ISO 4217 code such as GBP or USD."
        )
    try:
        get_zone(timezone or "UTC")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if date_format not in ("auto", "MDY", "DMY"):
        raise HTTPException(status_code=422, detail="date_format must be auto, MDY or DMY.")
    if on_overlap not in ("skip_duplicates", "replace_period"):
        raise HTTPException(status_code=422, detail="on_overlap must be skip_duplicates or replace_period.")
    account: CloudAccount | None = None
    if cloud_account_id:
        try:
            account = get_in_workspace(db, CloudAccount, uuid.UUID(cloud_account_id), ctx, "Cloud account")
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Invalid cloud_account_id.") from exc

    chunks: list[bytes] = []
    size = 0
    while chunk := await file.read(1024 * 1024):
        size += len(chunk)
        if size > s.max_import_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"The file is larger than the {s.max_import_bytes // 1024**2} MB limit.",
            )
        chunks.append(chunk)
    raw = b"".join(chunks)
    if not raw.strip():
        raise HTTPException(status_code=422, detail="The file is empty.")
    digest = hashlib.sha256(raw).hexdigest()
    earlier = db.scalar(
        select(BillingImport).where(
            BillingImport.workspace_id == ctx.workspace_id,
            BillingImport.sha256 == digest,
            BillingImport.status.in_(("pending", "processing", "completed", "completed_with_errors")),
        )
    )
    if earlier is not None:
        raise HTTPException(
            status_code=409,
            detail={
                "message": f"This exact file was already imported on {earlier.created_at:%Y-%m-%d %H:%M} UTC "
                f"('{earlier.filename}'). Nothing was imported again.",
                "import_id": str(earlier.id),
            },
        )
    is_gzip = raw[:2] == b"\x1f\x8b"
    imp = BillingImport(
        workspace_id=ctx.workspace_id,
        cloud_account_id=account.id if account else None,
        source="csv",
        provider=account.provider if account else provider,
        filename=filename,
        sha256=digest,
        size_bytes=size,
        options={
            "format": format,
            "provider": provider or None,
            "default_currency": currency or None,
            "timezone": timezone or "UTC",
            "date_format": date_format,
            "on_overlap": on_overlap,
            "cloud_account_provider": account.provider if account else None,
            "original_gzip": is_gzip,
        },
        status="pending",
        created_by=ctx.user.id,
    )
    db.add(imp)
    db.flush()
    db.add(
        ImportFile(
            workspace_id=ctx.workspace_id, import_id=imp.id, content_gzip=raw if is_gzip else gzip_bytes(raw)
        )
    )
    audit.record(db, "import.uploaded", workspace_id=ctx.workspace_id, user_id=ctx.user.id, target_type="billing_import",
                 target_id=imp.id, details={"filename": filename, "size_bytes": size, "sha256": digest}, ip_address=ctx.ip)  # fmt: skip
    db.commit()
    imports.schedule(imp.id)
    db.refresh(imp)
    return import_out(imp, full=True)


@router.get("/{import_id}")
def get_import(
    import_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context), db: Session = Depends(get_db)
) -> dict[str, Any]:
    imp = get_in_workspace(db, BillingImport, import_id, ctx, "Import")
    return import_out(imp, full=True)


@router.get("/{import_id}/original")
def download_original(
    import_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> Response:
    imp = get_in_workspace(db, BillingImport, import_id, ctx, "Import")
    file = db.scalar(
        select(ImportFile).where(ImportFile.import_id == imp.id, ImportFile.workspace_id == ctx.workspace_id)
    )
    if file is None:
        raise HTTPException(
            status_code=404, detail="This import has no stored file (provider syncs have none)."
        )
    return Response(
        imports.original_bytes(file, imp),
        media_type="application/octet-stream",
        headers={"Content-Disposition": content_disposition(imp.filename)},
    )


@router.delete("/{import_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_import(
    import_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_role(Role.ADMIN)),
    db: Session = Depends(get_db),
) -> None:
    """Delete an import, its stored file and every cost record it created."""
    imp = get_in_workspace(db, BillingImport, import_id, ctx, "Import")
    if imp.status in ("pending", "processing"):
        raise HTTPException(status_code=409, detail="Wait until the import has finished.")
    records = db.scalar(select(func.count()).where(CostRecord.import_id == imp.id)) or 0
    audit.record(db, "import.deleted", workspace_id=ctx.workspace_id, user_id=ctx.user.id, target_type="billing_import",
                 target_id=imp.id, details={"filename": imp.filename, "records": records}, ip_address=ctx.ip)  # fmt: skip
    db.delete(imp)
    db.commit()
