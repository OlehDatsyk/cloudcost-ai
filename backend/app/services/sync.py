"""Provider API syncs and credential storage.

Credentials are stored encrypted (``services.crypto``) as one JSON document per cloud account, decrypted only
inside this module for the duration of a provider call, and never returned by the API or written to logs.

A sync of an account for [start, end] replaces the records of that account's *previous API syncs* for the same
dates (providers restate recent days), then inserts the new daily totals. Records imported from CSV files are
never touched by a sync; if both exist for the same dates a warning says they would be counted twice.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.cloud import get_adapter
from app.cloud.http import ProviderError
from app.config import get_settings
from app.ingest.pipeline import RecordWriter, overlapping_records
from app.models import BillingImport, CloudAccount, CostRecord
from app.services import crypto


def store_credentials(account: CloudAccount, creds: dict[str, str]) -> None:
    adapter = get_adapter(account.provider)
    cleaned = {f.name: (creds.get(f.name) or "").strip() for f in adapter.credential_fields}
    account.credentials_encrypted = crypto.encrypt(json.dumps(cleaned))
    account.credentials_hint = adapter.hint(cleaned)[:80]
    account.credentials_updated_at = datetime.now(UTC)


def load_credentials(account: CloudAccount) -> dict[str, str] | None:
    if not account.credentials_encrypted:
        return None
    text = crypto.decrypt(account.credentials_encrypted)
    if text is None:
        return None
    data = json.loads(text)
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else None


def require_credentials(account: CloudAccount) -> dict[str, str]:
    creds = load_credentials(account)
    if creds is None:
        if account.credentials_encrypted:
            raise ProviderError(
                "The stored credentials cannot be decrypted (the encryption key changed). Enter them again."
            )
        raise ProviderError(
            "This account has no API credentials. Add them, or import billing CSV files instead."
        )
    return creds


def scrub(exc: ProviderError, creds: dict[str, str] | None) -> ProviderError:
    """Remove the account's own credential values from a provider error (some APIs echo request data back)."""
    for value in (creds or {}).values():
        for part in {value, value.strip(), *value.split()}:
            if len(part) >= 8:
                exc.message = exc.message.replace(part, "[redacted]")
    return exc


def verify(db: Session, account: CloudAccount) -> str:
    """Run the adapter's read-only identity call and record the outcome on the account."""
    adapter = get_adapter(account.provider)
    creds: dict[str, str] | None = None
    try:
        creds = require_credentials(account)
        message = adapter.validate(creds, account.settings)
    except ProviderError as exc:
        scrub(exc, creds)
        account.status = "error"
        account.last_error = exc.message[:2000]
        raise
    account.status = "connected"
    account.last_error = ""
    account.last_verified_at = datetime.now(UTC)
    return message


def perform_sync(db: Session, imp: BillingImport) -> None:
    """Fetch the account's costs for the import's date range and write them. Raises ProviderError."""
    account = db.scalar(
        select(CloudAccount).where(
            CloudAccount.id == imp.cloud_account_id, CloudAccount.workspace_id == imp.workspace_id
        )
    )
    if account is None:
        raise ProviderError("The cloud account was deleted.")
    start = date.fromisoformat(str(imp.options["start"]))
    end = date.fromisoformat(str(imp.options["end"]))
    adapter = get_adapter(account.provider)
    creds = require_credentials(account)
    warnings: list[str] = []

    previous_api_imports = select(BillingImport.id).where(
        BillingImport.workspace_id == imp.workspace_id,
        BillingImport.cloud_account_id == account.id,
        BillingImport.source == "api",
        BillingImport.id != imp.id,
    )
    replaced = db.execute(
        delete(CostRecord).where(
            CostRecord.workspace_id == imp.workspace_id,
            CostRecord.import_id.in_(previous_api_imports),
            CostRecord.usage_date.between(start, end),
        )
    ).rowcount  # type: ignore[attr-defined]

    writer = RecordWriter(db=db, imp=imp, chunk_rows=get_settings().import_chunk_rows)
    total = 0
    try:
        for record in adapter.fetch(creds, account.settings, start, end, warnings):
            total += 1
            record.source_line = total
            writer.add(record)
        writer.finish()
    except ProviderError as exc:
        raise scrub(exc, creds) from None
    imp.rows_total = total
    if replaced:
        warnings.append(
            f"Replaced {replaced:,} record(s) from earlier syncs of this account for the same dates."
        )
    if writer.period_start and writer.period_end:
        overlap = overlapping_records(
            db, imp.workspace_id, imp.id, writer.scope, writer.period_start, writer.period_end
        )
        if overlap:
            warnings.append(
                f"{overlap:,} record(s) imported from files cover the same accounts and dates. API totals and "
                "file lines for the same costs would be counted twice: delete one of the sources for this period."
            )
    if total == 0:
        warnings.append("The provider returned no cost data for this period.")
    imp.warnings = [*imp.warnings, *warnings]
    account.last_sync_at = datetime.now(UTC)
    account.status = "connected"
    account.last_error = ""


def sync_options(start: date, end: date) -> dict[str, Any]:
    return {"start": start.isoformat(), "end": end.isoformat()}
