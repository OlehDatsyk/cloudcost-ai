"""Running billing imports: inline, or in a small worker pool inside the web process.

The original upload is stored (gzip) before processing starts, so an import interrupted by a restart is simply
queued again at start-up; its transaction was rolled back, so no partial data exists.
"""

from __future__ import annotations

import logging
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.cloud.http import ProviderError
from app.config import get_settings
from app.db import get_sessionmaker
from app.ingest.pipeline import ImportFailure, ImportOptions, decompress_if_needed, import_csv
from app.models import BillingImport, CloudAccount, ImportFile
from app.services import alerts as alert_service
from app.services.sync import perform_sync

log = logging.getLogger("cloudcost.imports")

_executor: ThreadPoolExecutor | None = None
_lock = threading.Lock()


def _pool() -> ThreadPoolExecutor:
    global _executor
    with _lock:
        if _executor is None:
            _executor = ThreadPoolExecutor(
                max_workers=get_settings().max_concurrent_imports, thread_name_prefix="import"
            )
        return _executor


def shutdown_pool() -> None:
    global _executor
    with _lock:
        if _executor is not None:
            _executor.shutdown(wait=True, cancel_futures=False)
            _executor = None


def original_bytes(file: ImportFile, imp: BillingImport) -> bytes:
    """The bytes exactly as uploaded."""
    if imp.options.get("original_gzip"):
        return file.content_gzip
    return decompress_if_needed(file.content_gzip, 2**40)


def run_import(import_id: uuid.UUID) -> None:
    """Process one stored upload or provider sync in its own session and transaction."""
    s = get_settings()
    maker = get_sessionmaker()
    with maker() as db:
        claimed = db.execute(
            update(BillingImport)
            .where(BillingImport.id == import_id, BillingImport.status.in_(("pending", "processing")))
            .values(status="processing", started_at=datetime.now(UTC))
            .returning(BillingImport.id)
        ).first()
        db.commit()
        if claimed is None:
            return
    with maker() as db:
        imp = db.get(BillingImport, import_id)
        if imp is None:
            return
        try:
            if imp.source == "api":
                perform_sync(db, imp)
            else:
                file = db.scalar(select(ImportFile).where(ImportFile.import_id == import_id))
                if file is None:
                    raise ImportFailure("The uploaded file is missing.")
                import_csv(
                    db,
                    imp,
                    original_bytes(file, imp),
                    ImportOptions.from_dict(imp.options),
                    max_rows=s.max_import_rows,
                    max_uncompressed=s.max_import_uncompressed_bytes,
                    max_errors=s.max_import_errors_kept,
                    chunk_rows=s.import_chunk_rows,
                )
            imp.status = "completed_with_errors" if imp.rows_rejected else "completed"
            imp.completed_at = datetime.now(UTC)
            db.flush()
            alert_service.evaluate_workspace(db, imp.workspace_id)
            db.commit()
        except ImportFailure as exc:
            db.rollback()
            _fail(db, import_id, str(exc))
        except ProviderError as exc:
            db.rollback()
            _fail(db, import_id, exc.message)
            _account_error(db, import_id, exc.message)
        except Exception:
            db.rollback()
            log.exception("import %s failed unexpectedly", import_id)
            _fail(db, import_id, "The import failed because of an internal error. Nothing was imported.")


def _fail(db: Session, import_id: uuid.UUID, message: str) -> None:
    imp = db.get(BillingImport, import_id)
    if imp is None:
        return
    imp.status = "failed"
    imp.error_message = message[:2000]
    imp.rows_imported = 0
    imp.completed_at = datetime.now(UTC)
    db.commit()


def _account_error(db: Session, import_id: uuid.UUID, message: str) -> None:
    imp = db.get(BillingImport, import_id)
    if imp is None or imp.cloud_account_id is None:
        return
    account = db.get(CloudAccount, imp.cloud_account_id)
    if account is not None:
        account.status = "error"
        account.last_error = message[:2000]
        db.commit()


def schedule(import_id: uuid.UUID) -> None:
    if get_settings().import_processing == "inline":
        run_import(import_id)
    else:
        _pool().submit(run_import, import_id)


def resume_interrupted() -> int:
    """Queue imports left pending or processing by a previous process (their transactions were rolled back)."""
    with get_sessionmaker()() as db:
        ids = list(
            db.scalars(select(BillingImport.id).where(BillingImport.status.in_(("pending", "processing"))))
        )
    for import_id in ids:
        schedule(import_id)
    return len(ids)
