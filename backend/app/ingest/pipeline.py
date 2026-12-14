"""Billing import pipeline: decode an upload safely, map rows, de-duplicate and insert cost records.

Duplicates
    Each record gets ``dedupe_key = sha256(content_key, occurrence)`` where ``content_key`` hashes every billed
    field (plus the provider's line-item id when the format has one) and ``occurrence`` counts identical lines
    within the same file. Importing the same data again - the same file, or an overlapping file that contains the
    same lines - therefore skips exactly the lines already stored, while two genuinely identical lines in one
    file are both kept. Uploading a byte-identical file is refused up front.

Restated data
    Providers restate a billing period while it is open (AWS CUR versions, Azure and Google Cloud late charges).
    A restated file has *different* lines for the same period, so de-duplication alone would double count. With
    ``on_overlap="replace_period"`` the import first deletes the workspace's existing records for the same
    provider, the same accounts and the file's date range (from other imports), then inserts the new file. In the
    default mode an overlap is detected after the import and reported as a warning.

Everything happens in one database transaction: a failed import leaves no partial data behind.
"""

from __future__ import annotations

import codecs
import csv
import gzip
import hashlib
import io
import uuid
import zlib
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, delete, func, select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.ingest.formats import FORMAT_BY_NAME, FormatSpec, Row, RowContext, detect_format
from app.ingest.normalize import NormalizedRecord, RowError, get_zone
from app.models import BillingImport, CostRecord

MAX_COLUMNS = 1000
MAX_FIELD_BYTES = 1024 * 1024
csv.field_size_limit(MAX_FIELD_BYTES)


class ImportFailure(Exception):
    """The whole file cannot be imported. The message is shown to the user."""


@dataclass
class ImportOptions:
    format: str = "auto"
    provider: str | None = None
    default_currency: str | None = None
    timezone: str = "UTC"
    date_format: str = "auto"  # auto | MDY | DMY
    on_overlap: str = "skip_duplicates"  # skip_duplicates | replace_period
    cloud_account_provider: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ImportOptions:
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**known)


# --------------------------------------------------------------------------- decoding


def decompress_if_needed(data: bytes, max_bytes: int) -> bytes:
    """Gunzip ``data`` when it is gzip, refusing output larger than ``max_bytes`` (decompression bombs)."""
    if data[:2] != b"\x1f\x8b":
        return data
    decomp = zlib.decompressobj(16 + zlib.MAX_WBITS)
    out = bytearray()
    try:
        for start in range(0, len(data), 64 * 1024):
            out += decomp.decompress(data[start : start + 64 * 1024], max_bytes + 1 - len(out))
            if len(out) > max_bytes or decomp.unconsumed_tail:
                raise ImportFailure(
                    f"The decompressed file is larger than the {max_bytes // 1024**2} MB limit."
                )
        out += decomp.flush()
    except zlib.error as exc:
        raise ImportFailure("The file looks like gzip but could not be decompressed.") from exc
    if len(out) > max_bytes:
        raise ImportFailure(f"The decompressed file is larger than the {max_bytes // 1024**2} MB limit.")
    return bytes(out)


def decode_text(data: bytes) -> str:
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        try:
            text = data.decode("utf-16")
        except UnicodeDecodeError as exc:
            raise ImportFailure("The file is not valid UTF-16 text.") from exc
    else:
        if b"\x00" in data[:65536]:
            raise ImportFailure("This is not a text CSV file (it contains binary data).")
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ImportFailure(
                f"The file is not UTF-8 text (problem near byte {exc.start}). Save the CSV as UTF-8 and try again."
            ) from exc
    if "\x00" in text:
        raise ImportFailure("This is not a text CSV file (it contains NUL characters).")
    return text


def _delimiter(first_line: str) -> str:
    counts = {d: first_line.count(d) for d in (",", ";", "\t")}
    best = max(counts, key=lambda d: counts[d])
    return best if counts[best] > 0 else ","


@dataclass
class ParsedHeader:
    spec: FormatSpec
    headers: dict[str, str]  # lower -> original
    columns: list[str]  # lower-case, in file order


def read_rows(text: str) -> tuple[list[str], Iterator[list[str]]]:
    first_line = text.split("\n", 1)[0]
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=_delimiter(first_line), strict=False)
    try:
        header = next(reader)
    except StopIteration as exc:
        raise ImportFailure("The file is empty.") from exc
    except csv.Error as exc:
        raise ImportFailure(f"The CSV header could not be read: {exc}") from exc
    return header, reader


def parse_header(header: list[str], options: ImportOptions) -> ParsedHeader:
    if len(header) > MAX_COLUMNS:
        raise ImportFailure(f"The file has more than {MAX_COLUMNS} columns.")
    cleaned = [h.strip().lstrip("﻿") for h in header]
    lower = [h.lower() for h in cleaned]
    if not any(lower):
        raise ImportFailure("The first line must be a header row with column names.")
    dupes = {c for c in lower if c and lower.count(c) > 1}
    if dupes:
        raise ImportFailure(f"Duplicate column names: {', '.join(sorted(dupes))[:200]}.")
    columns = set(lower)
    if options.format and options.format != "auto":
        spec = FORMAT_BY_NAME.get(options.format)
        if spec is None:
            raise ImportFailure(f"Unknown format '{options.format}'.")
        if not spec.detect(columns):
            raise ImportFailure(
                f"The file does not have the columns a '{spec.label}' file needs. Choose 'Detect automatically' "
                "or check the export settings."
            )
    else:
        detected = detect_format(columns)
        if detected is None:
            raise ImportFailure(
                "The file format was not recognised. Supported: AWS CUR / CUR 2.0, Azure cost details, Google "
                "Cloud billing export, FOCUS, or the CloudCost generic template (columns provider, service, "
                "usage_date, currency, cost)."
            )
        spec = detected
    wanted = options.cloud_account_provider or options.provider
    if spec.provider and wanted and spec.provider != wanted:
        raise ImportFailure(
            f"This looks like a {spec.label} file ({spec.provider}), but the import is for {wanted}."
        )
    return ParsedHeader(spec=spec, headers=dict(zip(lower, cleaned, strict=True)), columns=lower)


# --------------------------------------------------------------------------- writing


@dataclass
class Totals:
    cost: Decimal = Decimal(0)
    discount: Decimal = Decimal(0)
    tax: Decimal = Decimal(0)
    records: int = 0

    def add(self, r: NormalizedRecord) -> None:
        self.cost += r.cost
        self.discount += r.discount
        self.tax += r.tax
        self.records += 1

    def as_dict(self) -> dict[str, Any]:
        net = self.cost + self.discount + self.tax
        return {
            "cost": _plain(self.cost),
            "discount": _plain(self.discount),
            "tax": _plain(self.tax),
            "net": _plain(net),
            "records": self.records,
        }


def _plain(value: Decimal) -> str:
    text = format(value.normalize(), "f") if value != 0 else "0"
    return text


@dataclass
class RecordWriter:
    """Buffers normalised records, de-duplicates them and inserts them in chunks."""

    db: Session
    imp: BillingImport
    chunk_rows: int = 2000
    totals: dict[str, Totals] = field(default_factory=lambda: defaultdict(Totals))
    occurrences: dict[bytes, int] = field(default_factory=dict)
    buffer: list[tuple[str, NormalizedRecord]] = field(default_factory=list)
    inserted: int = 0
    duplicates: int = 0
    period_start: date | None = None
    period_end: date | None = None
    sign_warnings: int = 0
    scope: set[tuple[str, str]] = field(default_factory=set)

    def add(self, record: NormalizedRecord) -> None:
        content = record.content_key()
        digest = bytes.fromhex(content)[:20]
        n = self.occurrences.get(digest, 0) + 1
        self.occurrences[digest] = n
        key = hashlib.sha256(f"{content}:{n}".encode()).hexdigest()
        self.buffer.append((key, record))
        if record.charge_type in ("credit", "discount", "refund") and record.net > 0:
            self.sign_warnings += 1
        d = record.usage_date
        self.period_start = d if self.period_start is None or d < self.period_start else self.period_start
        self.period_end = d if self.period_end is None or d > self.period_end else self.period_end
        self.scope.add((record.provider, record.account_id))
        if len(self.buffer) >= self.chunk_rows:
            self.flush()

    def flush(self) -> None:
        if not self.buffer:
            return
        rows = [
            {
                "workspace_id": self.imp.workspace_id,
                "import_id": self.imp.id,
                "provider": r.provider,
                "account_id": r.account_id,
                "account_name": r.account_name,
                "service": r.service,
                "resource_id": r.resource_id,
                "region": r.region,
                "usage_date": r.usage_date,
                "usage_quantity": r.usage_quantity,
                "unit": r.unit,
                "currency": r.currency,
                "cost": r.cost,
                "discount": r.discount,
                "tax": r.tax,
                "charge_type": r.charge_type,
                "tags": r.tags,
                "source_line": r.source_line,
                "dedupe_key": key,
            }
            for key, r in self.buffer
        ]
        stmt = (
            insert(CostRecord)
            .on_conflict_do_nothing(constraint="uq_cost_record_dedupe")
            .returning(CostRecord.dedupe_key)
        )
        new_keys = set(self.db.scalars(stmt, rows).all())
        for key, r in self.buffer:
            if key in new_keys:
                self.inserted += 1
                self.totals[r.currency].add(r)
            else:
                self.duplicates += 1
        self.buffer.clear()

    def finish(self) -> None:
        self.flush()
        imp = self.imp
        imp.rows_imported = self.inserted
        imp.rows_duplicate = self.duplicates
        imp.totals = {cur: t.as_dict() for cur, t in sorted(self.totals.items())}
        imp.period_start = self.period_start
        imp.period_end = self.period_end
        if self.sign_warnings:
            imp.warnings = [
                *imp.warnings,
                f"{self.sign_warnings} credit, discount or refund line(s) have a positive amount. CloudCost keeps "
                "amounts exactly as billed; check the export if this is unexpected.",
            ]
        if len(self.totals) > 1:
            imp.warnings = [
                *imp.warnings,
                f"The data contains {len(self.totals)} currencies ({', '.join(sorted(self.totals))}). They are "
                "reported separately and never added together.",
            ]


def delete_overlap(
    db: Session,
    workspace_id: uuid.UUID,
    exclude_import: uuid.UUID,
    scope: set[tuple[str, str]],
    start: date,
    end: date,
) -> int:
    if not scope:
        return 0
    result = db.execute(
        delete(CostRecord).where(
            CostRecord.workspace_id == workspace_id,
            CostRecord.import_id != exclude_import,
            tuple_(CostRecord.provider, CostRecord.account_id).in_(sorted(scope)),
            CostRecord.usage_date.between(start, end),
        )
    )
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


def overlapping_records(
    db: Session,
    workspace_id: uuid.UUID,
    import_id: uuid.UUID,
    scope: set[tuple[str, str]],
    start: date,
    end: date,
) -> int:
    if not scope:
        return 0
    return int(
        db.scalar(
            select(func.count()).where(
                and_(
                    CostRecord.workspace_id == workspace_id,
                    CostRecord.import_id != import_id,
                    tuple_(CostRecord.provider, CostRecord.account_id).in_(sorted(scope)),
                    CostRecord.usage_date.between(start, end),
                )
            )
        )
        or 0
    )


# --------------------------------------------------------------------------- CSV import


def _map_rows(
    parsed: ParsedHeader,
    reader: Iterable[list[str]],
    ctx: RowContext,
    max_rows: int,
    expected_provider: str | None,
) -> Iterator[tuple[int, NormalizedRecord | None, str | None]]:
    """Yield (row_number, record, error). Fully blank rows yield (n, None, None)."""
    width = len(parsed.columns)
    for number, values in enumerate(reader, start=1):
        if number > max_rows:
            raise ImportFailure(
                f"The file has more than {max_rows:,} data rows. Split it and import the parts."
            )
        if not any(v.strip() for v in values):
            yield number, None, None
            continue
        if len(values) != width:
            yield number, None, f"Expected {width} columns but found {len(values)}."
            continue
        row = Row({c: v for c, v in zip(parsed.columns, values, strict=True) if c})
        try:
            record = parsed.spec.mapper(row, ctx)
        except RowError as exc:
            yield number, None, str(exc)
            continue
        if record is None:
            yield number, None, None
            continue
        if expected_provider and record.provider != expected_provider:
            yield number, None, f"Row is for {record.provider} but the import is for {expected_provider}."
            continue
        record.source_line = number
        yield number, record, None


def import_csv(
    db: Session,
    imp: BillingImport,
    raw: bytes,
    options: ImportOptions,
    *,
    max_rows: int,
    max_uncompressed: int,
    max_errors: int,
    chunk_rows: int,
) -> None:
    """Parse ``raw`` and fill ``imp`` and the cost records. Raises ImportFailure for whole-file problems."""
    text = decode_text(decompress_if_needed(raw, max_uncompressed))
    header, _ = read_rows(text)
    parsed = parse_header(header, options)
    try:
        zone = get_zone(options.timezone)
    except ValueError as exc:
        raise ImportFailure(str(exc)) from exc
    slash = options.date_format if options.date_format in ("MDY", "DMY") else None
    ctx = RowContext(
        zone=zone,
        default_currency=options.default_currency,
        slash_order=slash,
        provider_override=parsed.spec.provider or options.provider,
        headers=parsed.headers,
    )
    expected = options.cloud_account_provider
    imp.detected_format = parsed.spec.name
    imp.provider = parsed.spec.provider or options.provider or ""

    replace = options.on_overlap == "replace_period"
    replaced = 0
    if replace:
        # First pass: find the provider/accounts and date range the file covers.
        scope: set[tuple[str, str]] = set()
        start: date | None = None
        end: date | None = None
        _, reader = read_rows(text)
        for _n, record, _err in _map_rows(parsed, reader, ctx, max_rows, expected):
            if record is not None:
                scope.add((record.provider, record.account_id))
                start = record.usage_date if start is None or record.usage_date < start else start
                end = record.usage_date if end is None or record.usage_date > end else end
        if start is not None and end is not None:
            replaced = delete_overlap(db, imp.workspace_id, imp.id, scope, start, end)

    writer = RecordWriter(db=db, imp=imp, chunk_rows=chunk_rows)
    errors: list[dict[str, Any]] = []
    total = rejected = skipped = 0
    providers: set[str] = set()
    _, reader = read_rows(text)
    try:
        for number, record, error in _map_rows(parsed, reader, ctx, max_rows, expected):
            total += 1
            if error:
                rejected += 1
                if len(errors) < max_errors:
                    errors.append({"row": number, "message": error})
            elif record is None:
                skipped += 1
            else:
                providers.add(record.provider)
                writer.add(record)
    except csv.Error as exc:
        raise ImportFailure(f"The CSV could not be read after row {total}: {exc}") from exc
    if total == 0:
        raise ImportFailure("The file has a header but no data rows.")
    writer.finish()
    imp.rows_total, imp.rows_rejected, imp.rows_skipped, imp.errors = total, rejected, skipped, errors
    if not imp.provider and len(providers) == 1:
        imp.provider = providers.pop()
    elif not imp.provider and providers:
        imp.provider = "mixed"
    if replace and replaced:
        imp.warnings = [
            *imp.warnings,
            f"Replaced {replaced:,} existing record(s) from earlier imports for the same accounts and dates.",
        ]
    elif not replace and writer.period_start and writer.period_end and writer.inserted:
        overlap = overlapping_records(
            db, imp.workspace_id, imp.id, writer.scope, writer.period_start, writer.period_end
        )
        if overlap:
            imp.warnings = [
                *imp.warnings,
                f"{overlap:,} record(s) from earlier imports cover the same accounts and dates. Identical lines "
                "were skipped, but if this file is a restated version of an earlier export, re-import it with "
                "'Replace overlapping period' to avoid counting changed lines twice.",
            ]
    if rejected and writer.inserted == 0 and writer.duplicates == 0:
        raise ImportFailure(
            f"None of the {total:,} rows could be imported. First problem (row {errors[0]['row']}): "
            f"{errors[0]['message']}"
            if errors
            else "No rows could be imported."
        )


def gzip_bytes(data: bytes) -> bytes:
    return gzip.compress(data, compresslevel=6, mtime=0)
