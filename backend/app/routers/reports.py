"""Reports and exports (CSV and Markdown).

CSV cells that a spreadsheet would treat as a formula (starting with = + - @ tab or carriage return) are prefixed
with an apostrophe, except plain numbers such as -12.50 (CSV/formula injection protection). Amounts are written as
exact decimals with their currency; nothing is converted.
"""

from __future__ import annotations

import csv
import io
import re
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response, StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.analytics import queries as q
from app.db import get_db, get_sessionmaker
from app.deps import WorkspaceContext, get_in_workspace, require_role
from app.models import AIAnalysis, CostRecord, Role
from app.routers.costs import filters
from app.routers.imports import content_disposition
from app.services import audit

router = APIRouter(prefix="/api/workspaces/{workspace_id}/reports", tags=["reports"])

NUMBER = re.compile(r"^-?\d+(\.\d+)?$")
MAX_EXPORT_ROWS = 500_000


def csv_safe(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, str) and value and value[0] in "=+-@\t\r" and not NUMBER.match(value):
        return "'" + value
    return value


def _csv(rows: list[list[Any]]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    for row in rows:
        w.writerow([csv_safe(v) for v in row])
    return buf.getvalue()


def _stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%d")


@router.get("/records.csv")
def export_records(
    f: q.Filters | None = Depends(filters),
    ctx: WorkspaceContext = Depends(require_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    header = ["usage_date", "provider", "account_id", "account_name", "service", "resource_id", "region", "charge_type",
              "usage_quantity", "unit", "currency", "cost", "discount", "tax", "net", "tags", "import_id", "source_row"]  # fmt: skip

    def generate() -> Iterator[str]:
        yield _csv([header])
        if f is None:
            return
        stmt = (
            select(CostRecord)
            .where(*f.conditions())
            .order_by(CostRecord.usage_date, CostRecord.id)
            .limit(MAX_EXPORT_ROWS)
        )
        batch: list[list[Any]] = []
        # Own session: the request's session may already be closed while the response streams.
        with get_sessionmaker()() as stream_db:
            for r in stream_db.scalars(stmt.execution_options(yield_per=2000)):
                batch.append([
                    r.usage_date.isoformat(), r.provider, r.account_id, r.account_name, r.service, r.resource_id, r.region,
                    r.charge_type, q.s(r.usage_quantity) if r.usage_quantity is not None else "", r.unit, r.currency,
                    q.s(r.cost), q.s(r.discount), q.s(r.tax), q.s(r.cost + r.discount + r.tax),
                    ";".join(f"{k}={v}" for k, v in sorted(r.tags.items())), str(r.import_id), r.source_line,
                ])  # fmt: skip
                if len(batch) >= 2000:
                    yield _csv(batch)
                    batch = []
        if batch:
            yield _csv(batch)

    audit.record(
        db,
        "report.exported",
        workspace_id=ctx.workspace_id,
        user_id=ctx.user.id,
        details={"report": "records"},
        ip_address=ctx.ip,
    )
    db.commit()
    cur = f.currency if f else "none"
    return StreamingResponse(
        generate(), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": content_disposition(f"cloudcost_records_{cur}_{_stamp()}.csv")},
    )  # fmt: skip


@router.get("/breakdown.csv")
def export_breakdown(
    f: q.Filters | None = Depends(filters),
    ctx: WorkspaceContext = Depends(require_role(Role.MEMBER)),
    db: Session = Depends(get_db),
    dimension: str = Query("service", max_length=140),
) -> Response:
    rows: list[list[Any]] = [
        [dimension, "currency", "net", "share_pct", "previous_period_net", "change", "change_pct", "records"]
    ]
    if f is not None:
        b = q.breakdown(db, f, dimension, limit=500)
        for i in b["items"]:
            rows.append(
                [
                    i["key"],
                    f.currency,
                    i["value"],
                    i["share_pct"],
                    i.get("previous", ""),
                    i.get("change", ""),
                    i.get("change_pct", ""),
                    i["records"],
                ]
            )
        rows.append(["TOTAL", f.currency, b["total"], 100 if b["total"] != "0" else "", "", "", "", ""])
    return Response(_csv(rows), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": content_disposition(f"cloudcost_{dimension.replace(':', '_')}_{_stamp()}.csv")})  # fmt: skip


@router.get("/monthly.csv")
def export_monthly(
    f: q.Filters | None = Depends(filters),
    ctx: WorkspaceContext = Depends(require_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> Response:
    rows: list[list[Any]] = [["month", "service", "currency", "cost", "discount", "tax", "net", "records"]]
    if f is not None:
        month = func.to_char(CostRecord.usage_date, "YYYY-MM")
        for m, service, cost, disc, tax, n in db.execute(
            select(month, CostRecord.service, func.sum(CostRecord.cost), func.sum(CostRecord.discount), func.sum(CostRecord.tax), func.count())
            .where(*f.conditions()).group_by(month, CostRecord.service).order_by(month, CostRecord.service)
        ).all():  # fmt: skip
            rows.append(
                [
                    m,
                    service,
                    f.currency,
                    q.s(cost),
                    q.s(disc),
                    q.s(tax),
                    q.s(q.dec(cost) + q.dec(disc) + q.dec(tax)),
                    n,
                ]
            )
    return Response(_csv(rows), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": content_disposition(f"cloudcost_monthly_{_stamp()}.csv")})  # fmt: skip


def _md_escape(text: Any) -> str:
    return re.sub(r"([\\`*_{}\[\]<>()#+!|])", r"\\\1", str(text))


@router.get("/summary.md")
def summary_markdown(
    f: q.Filters | None = Depends(filters),
    ctx: WorkspaceContext = Depends(require_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> Response:
    lines = [
        f"# Cloud cost summary - {_md_escape(ctx.workspace.name)}",
        "",
        f"Generated {datetime.now(UTC):%Y-%m-%d %H:%M} UTC by CloudCost AI.",
        "",
    ]
    if f is None:
        lines.append("No billing data has been imported yet.")
    else:
        first, last = q.data_range(db, f)
        start = f.start or (last.replace(day=1) if last else date.today())
        end = f.end or last or date.today()
        period = f.with_dates(start, end)
        t = q.totals(db, period)
        lines += [
            f"**Period:** {start} to {end} (usage dates, UTC) - **Currency:** {f.currency} (other currencies are reported separately, never converted)",
            "",
            "| Measure | Amount |", "|---|---:|",
            f"| Cost before credits | {t['gross']} |", f"| Credits and discounts | {t['discount']} |", f"| Tax | {t['tax']} |",
            f"| **Net cost** | **{t['net']}** |", f"| Billing records | {t['records']} |", "",
            "## By service", "", "| Service | Net | Share | Previous period | Change |", "|---|---:|---:|---:|---:|",
        ]  # fmt: skip
        b = q.breakdown(db, period, "service", limit=25)
        for i in b["items"]:
            lines.append(
                f"| {_md_escape(i['key'])} | {i['value']} | {i['share_pct']} % | {i.get('previous', '')} | {i.get('change', '')} |"
            )
        ch = q.largest_changes(db, f, days=30, limit=10)
        if ch["items"]:
            lines += [
                "",
                "## Largest changes",
                "",
                ch["method"],
                "",
                "| Service | Current | Previous | Change |",
                "|---|---:|---:|---:|",
            ]
            for i in ch["items"]:
                lines.append(f"| {_md_escape(i['key'])} | {i['current']} | {i['previous']} | {i['change']} |")
        lines += [
            "",
            f"Data available from {first} to {last}. Figures are exact sums of imported billing records.",
        ]
    return Response("\n".join(lines) + "\n", media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": content_disposition(f"cloudcost_summary_{_stamp()}.md")})  # fmt: skip


@router.get("/analyses/{analysis_id}.md")
def analysis_markdown(
    analysis_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> Response:
    a = get_in_workspace(db, AIAnalysis, analysis_id, ctx, "Analysis")
    o = a.output
    source = (
        f"AI-generated by {a.provider} ({a.model}); verify before acting."
        if a.source == "ai"
        else "Rule-based, computed from the billing data."
    )
    lines = [f"# {_md_escape(a.title)}", "", f"_{source} Created {a.created_at:%Y-%m-%d %H:%M} UTC._", ""]
    if a.params.get("currency"):
        lines += [f"Currency: {a.params['currency']} - period: last {a.params.get('days')} days of data.", ""]
    for key in ("headline", "title", "term"):
        if o.get(key):
            lines += [f"## {_md_escape(o[key])}", ""]
    for key in ("summary", "executive_summary", "explanation"):
        if o.get(key):
            lines += [_md_escape(o[key]), ""]
    for key in ("key_points", "drivers"):
        for p in o.get(key, []):
            lines.append(f"- {_md_escape(p['text'])} ({', '.join(p['evidence'])})")
    for sec in o.get("sections", []):
        lines += [
            "",
            f"### {_md_escape(sec['heading'])}",
            "",
            _md_escape(sec["body"]),
            f"Evidence: {', '.join(sec['evidence'])}",
        ]
    for item in o.get("items", []):
        savings = (
            f" Estimated savings: {item['estimated_monthly_savings']} {item['savings_currency']}/month."
            if item.get("estimated_monthly_savings")
            else ""
        )
        lines += [
            "",
            f"### {_md_escape(item['title'])}",
            "",
            f"{_md_escape(item['finding'])}",
            "",
            f"Suggestion (requires human review): {_md_escape(item['suggestion'])}{savings}",
            f"Evidence: {', '.join(item['evidence'])}",
        ]
    for key, label in (("risks", "Risks"), ("next_steps", "Next steps"), ("caveats", "Caveats")):
        if o.get(key):
            lines += ["", f"## {label}", ""] + [f"- {_md_escape(x)}" for x in o[key]]
    ev = a.evidence.get("items", [])
    if ev:
        lines += ["", "## Evidence", ""] + [
            f"- **{e['id']}** {_md_escape(e['type'])}: "
            + _md_escape(", ".join(f"{k}={v}" for k, v in e.items() if k not in ("id", "type")))
            for e in ev
        ]
    lines += ["", "CloudCost AI never changes cloud resources. Recommendations are for human review."]
    return Response("\n".join(lines) + "\n", media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": content_disposition(f"cloudcost_{a.task}_{a.created_at:%Y%m%d}.md")})  # fmt: skip
