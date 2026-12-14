"""Billing export formats: detection from the CSV header and mapping of each row to a ``NormalizedRecord``.

Supported (column names are matched case-insensitively):

* ``aws_cur``    - AWS Cost and Usage Report (legacy CUR, ``lineItem/UnblendedCost`` style columns)
* ``aws_cur2``   - AWS Data Exports CUR 2.0 (``line_item_unblended_cost`` style columns)
* ``azure_cost`` - Azure Cost Management cost details / usage details export (EA and MCA column names)
* ``gcp_export`` - Google Cloud Billing export to BigQuery, saved as CSV (flattened column names)
* ``focus``      - FinOps FOCUS 1.x exports (AWS, Azure and Google Cloud all offer them)
* ``generic``    - CloudCost's own template (see samples/generic_template.csv)

The amount used for ``cost`` is the provider's billed (unblended / billing-currency) cost of each line. Credits,
discounts and taxes are kept apart (see ``normalize.split_amount``).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from app.ingest.normalize import (
    CHARGE_TYPES,
    NormalizedRecord,
    RowError,
    clean_text,
    normalise_provider,
    parse_currency,
    parse_decimal,
    parse_tags,
    parse_usage_date,
    split_amount,
)


@dataclass
class RowContext:
    zone: ZoneInfo
    default_currency: str | None
    slash_order: str | None
    provider_override: str | None
    # lower-case header -> original header
    headers: dict[str, str]


class Row:
    """Case-insensitive access to one CSV row."""

    def __init__(self, values: dict[str, str]) -> None:
        self.values = values  # keys already lower-cased

    def get(self, *names: str) -> str:
        for name in names:
            value = self.values.get(name)
            if value is not None and value.strip() != "":
                return value
        return ""

    def has(self, *names: str) -> bool:
        return any(n in self.values for n in names)


Mapper = Callable[[Row, RowContext], NormalizedRecord | None]


@dataclass(frozen=True)
class FormatSpec:
    name: str
    label: str
    provider: str | None  # None: provider comes from each row (FOCUS, generic)
    detect: Callable[[set[str]], bool]
    mapper: Mapper


def _qty(row: Row, *names: str) -> Decimal | None:
    return parse_decimal(row.get(*names), "Usage quantity", required=False)


def _service(value: str) -> str:
    service = clean_text(value, 200)
    if not service:
        raise RowError("The service name is empty.")
    return service


# --------------------------------------------------------------------------- AWS

AWS_LINE_TYPES = {
    "usage": "usage",
    "discountedusage": "usage",
    "savingsplancoveredusage": "usage",
    "tax": "tax",
    "credit": "credit",
    "refund": "refund",
    "fee": "fee",
    "rifee": "fee",
    "savingsplanrecurringfee": "fee",
    "savingsplanupfrontfee": "purchase",
    "bundleddiscount": "discount",
    "edpdiscount": "discount",
    "privateratediscount": "discount",
    "sppdiscount": "discount",
    "distributordiscount": "discount",
    "savingsplannegation": "discount",
}


def _aws_record(
    row: Row, ctx: RowContext, cols: dict[str, tuple[str, ...]], tags: dict[str, str]
) -> NormalizedRecord:
    line_type_raw = row.get(*cols["type"]).strip()
    charge_type = AWS_LINE_TYPES.get(line_type_raw.lower(), "other" if line_type_raw else "usage")
    amount = parse_decimal(row.get(*cols["cost"]), "Unblended cost")
    assert amount is not None
    cost, discount, tax = split_amount(charge_type, amount)
    service = row.get(*cols["service"]) or ("Tax" if charge_type == "tax" else "")
    line_id = clean_text(row.get(*cols["id"]), 200)
    interval = clean_text(row.get(*cols["interval"]), 100)
    return NormalizedRecord(
        provider="aws",
        account_id=clean_text(row.get(*cols["account"]), 200),
        account_name=clean_text(row.get(*cols["account_name"]), 200),
        service=_service(service),
        resource_id=clean_text(row.get(*cols["resource"]), 500),
        region=clean_text(row.get(*cols["region"]), 80),
        usage_date=parse_usage_date(row.get(*cols["date"]), zone=ctx.zone),
        usage_quantity=_qty(row, *cols["qty"]),
        unit=clean_text(row.get(*cols["unit"]), 80),
        currency=parse_currency(row.get(*cols["currency"]), ctx.default_currency),
        cost=cost,
        discount=discount,
        tax=tax,
        charge_type=charge_type,
        tags=tags,
        line_item_id=f"{line_id}|{interval}" if line_id else "",
    )


AWS_CUR_COLS = {
    "date": ("lineitem/usagestartdate",),
    "account": ("lineitem/usageaccountid", "bill/payeraccountid"),
    "account_name": ("lineitem/usageaccountname", "bill/payeraccountname"),
    "service": ("product/productname", "lineitem/productcode"),
    "resource": ("lineitem/resourceid",),
    "region": ("product/regioncode", "product/region"),
    "qty": ("lineitem/usageamount",),
    "unit": ("pricing/unit",),
    "currency": ("lineitem/currencycode",),
    "cost": ("lineitem/unblendedcost",),
    "type": ("lineitem/lineitemtype",),
    "id": ("identity/lineitemid",),
    "interval": ("identity/timeinterval",),
}

AWS_CUR2_COLS = {
    "date": ("line_item_usage_start_date",),
    "account": ("line_item_usage_account_id", "bill_payer_account_id"),
    "account_name": ("line_item_usage_account_name", "bill_payer_account_name"),
    "service": ("product_product_name", "product_servicecode", "line_item_product_code"),
    "resource": ("line_item_resource_id",),
    "region": ("product_region_code", "product_region"),
    "qty": ("line_item_usage_amount",),
    "unit": ("pricing_unit",),
    "currency": ("line_item_currency_code",),
    "cost": ("line_item_unblended_cost",),
    "type": ("line_item_line_item_type",),
    "id": ("identity_line_item_id",),
    "interval": ("identity_time_interval",),
}


def map_aws_cur(row: Row, ctx: RowContext) -> NormalizedRecord:
    tags = {}
    for lower, original in ctx.headers.items():
        if lower.startswith("resourcetags/"):
            value = row.values.get(lower, "")
            if value:
                tags[clean_text(original.split("/", 1)[1], 128)] = clean_text(value, 256)
    return _aws_record(row, ctx, AWS_CUR_COLS, tags)


def map_aws_cur2(row: Row, ctx: RowContext) -> NormalizedRecord:
    return _aws_record(row, ctx, AWS_CUR2_COLS, parse_tags(row.get("resource_tags")))


# --------------------------------------------------------------------------- Azure

AZURE_CHARGE_TYPES = {
    "usage": "usage",
    "unusedreservation": "usage",
    "unusedsavingsplan": "usage",
    "purchase": "purchase",
    "refund": "refund",
    "tax": "tax",
    "credit": "credit",
    "roundingadjustment": "adjustment",
    "adjustment": "adjustment",
}


def map_azure(row: Row, ctx: RowContext) -> NormalizedRecord:
    charge_raw = row.get("chargetype").strip().lower().replace(" ", "")
    charge_type = AZURE_CHARGE_TYPES.get(charge_raw, "other" if charge_raw else "usage")
    amount = parse_decimal(row.get("costinbillingcurrency", "pretaxcost", "cost"), "Cost in billing currency")
    assert amount is not None
    cost, discount, tax = split_amount(charge_type, amount)
    service = row.get("servicename", "metercategory", "consumedservice", "servicefamily")
    return NormalizedRecord(
        provider="azure",
        account_id=clean_text(row.get("subscriptionid", "subscriptionguid"), 200),
        account_name=clean_text(row.get("subscriptionname"), 200),
        service=_service(service),
        resource_id=clean_text(row.get("resourceid", "instanceid", "instancename"), 500),
        region=clean_text(row.get("resourcelocation", "location", "resourcelocationnormalized"), 80),
        # Azure portal exports write dates as MM/DD/YYYY.
        usage_date=parse_usage_date(
            row.get("date", "usagedate", "usagedatetime"), zone=ctx.zone, slash_order=ctx.slash_order or "MDY"
        ),
        usage_quantity=_qty(row, "quantity", "usagequantity", "consumedquantity"),
        unit=clean_text(row.get("unitofmeasure", "unit"), 80),
        currency=parse_currency(
            row.get("billingcurrencycode", "billingcurrency", "currency"), ctx.default_currency
        ),
        cost=cost,
        discount=discount,
        tax=tax,
        charge_type=charge_type,
        tags=parse_tags(row.get("tags")),
        # Cost details exports have no stable per-line id; identical lines are told apart by occurrence.
        line_item_id="",
    )


# --------------------------------------------------------------------------- Google Cloud

GCP_COST_TYPES = {
    "regular": "usage",
    "tax": "tax",
    "adjustment": "adjustment",
    "rounding_error": "adjustment",
}


def _gcp_credits(row: Row) -> Decimal:
    numeric = row.get("credits_amount", "total_credits", "credits.amount", "credits_total")
    if numeric:
        value = parse_decimal(numeric, "Credits")
        return value or Decimal(0)
    raw = row.get("credits").strip()
    if not raw or raw in ("[]", "null"):
        return Decimal(0)
    try:
        items = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RowError("The credits column is not valid JSON.") from exc
    if isinstance(items, dict):
        items = [items]
    if not isinstance(items, list):
        raise RowError("The credits column must be a JSON list.")
    total = Decimal(0)
    for item in items:
        if isinstance(item, dict) and "amount" in item:
            value = parse_decimal(str(item["amount"]), "Credit amount")
            total += value or Decimal(0)
    return total


def map_gcp(row: Row, ctx: RowContext) -> NormalizedRecord:
    cost_type_raw = row.get("cost_type").strip().lower()
    charge_type = GCP_COST_TYPES.get(cost_type_raw, "other" if cost_type_raw else "usage")
    amount = parse_decimal(row.get("cost"), "Cost")
    assert amount is not None
    cost, discount, tax = split_amount(charge_type, amount)
    discount += _gcp_credits(row)
    service = row.get("service.description", "service_description", "service")
    return NormalizedRecord(
        provider="gcp",
        account_id=clean_text(row.get("project.id", "project_id", "billing_account_id"), 200),
        account_name=clean_text(row.get("project.name", "project_name"), 200),
        service=_service(service),
        resource_id=clean_text(row.get("resource.global_name", "resource_global_name", "resource.name"), 500),
        region=clean_text(row.get("location.region", "location_region", "region", "location.location"), 80),
        usage_date=parse_usage_date(row.get("usage_start_time", "usage_date"), zone=ctx.zone),
        usage_quantity=_qty(row, "usage.amount", "usage_amount"),
        unit=clean_text(row.get("usage.unit", "usage_unit"), 80),
        currency=parse_currency(row.get("currency"), ctx.default_currency),
        cost=cost,
        discount=discount,
        tax=tax,
        charge_type=charge_type,
        tags=parse_tags(row.get("labels", "project.labels")),
        line_item_id=clean_text(row.get("sku.id", "sku_id"), 100),
    )


# --------------------------------------------------------------------------- FOCUS

FOCUS_CATEGORIES = {
    "usage": "usage",
    "purchase": "purchase",
    "tax": "tax",
    "credit": "credit",
    "adjustment": "adjustment",
}


def map_focus(row: Row, ctx: RowContext) -> NormalizedRecord:
    category = row.get("chargecategory").strip().lower()
    charge_type = FOCUS_CATEGORIES.get(category, "other" if category else "usage")
    amount = parse_decimal(row.get("billedcost"), "BilledCost")
    assert amount is not None
    if charge_type == "usage" and amount < 0 and row.get("chargeclass").strip().lower() == "correction":
        charge_type = "refund"
    cost, discount, tax = split_amount(charge_type, amount)
    provider = ctx.provider_override or normalise_provider(
        row.get("providername", "invoiceissuername", "publishername")
    )
    return NormalizedRecord(
        provider=provider,
        account_id=clean_text(row.get("subaccountid", "billingaccountid"), 200),
        account_name=clean_text(row.get("subaccountname", "billingaccountname"), 200),
        service=_service(row.get("servicename", "servicecategory")),
        resource_id=clean_text(row.get("resourceid"), 500),
        region=clean_text(row.get("regionid", "regionname"), 80),
        usage_date=parse_usage_date(row.get("chargeperiodstart"), zone=ctx.zone),
        usage_quantity=_qty(row, "consumedquantity", "pricingquantity"),
        unit=clean_text(row.get("consumedunit", "pricingunit"), 80),
        currency=parse_currency(row.get("billingcurrency"), ctx.default_currency),
        cost=cost,
        discount=discount,
        tax=tax,
        charge_type=charge_type,
        tags=parse_tags(row.get("tags")),
        line_item_id="",
    )


# --------------------------------------------------------------------------- generic template

GENERIC_COLUMNS = [
    "provider",
    "account_id",
    "account_name",
    "service",
    "resource_id",
    "region",
    "usage_date",
    "usage_quantity",
    "unit",
    "currency",
    "cost",
    "discount",
    "tax",
    "charge_type",
    "tags",
]


def map_generic(row: Row, ctx: RowContext) -> NormalizedRecord:
    charge_type = (row.get("charge_type") or "usage").strip().lower()
    if charge_type not in CHARGE_TYPES:
        raise RowError(f"charge_type '{charge_type[:20]}' is not one of: {', '.join(CHARGE_TYPES)}.")
    cost = parse_decimal(row.get("cost"), "cost")
    assert cost is not None
    discount = parse_decimal(row.get("discount"), "discount", required=False) or Decimal(0)
    tax = parse_decimal(row.get("tax"), "tax", required=False) or Decimal(0)
    provider = ctx.provider_override or normalise_provider(row.get("provider"))
    return NormalizedRecord(
        provider=provider,
        account_id=clean_text(row.get("account_id", "account"), 200),
        account_name=clean_text(row.get("account_name"), 200),
        service=_service(row.get("service")),
        resource_id=clean_text(row.get("resource_id"), 500),
        region=clean_text(row.get("region"), 80),
        usage_date=parse_usage_date(
            row.get("usage_date", "date"), zone=ctx.zone, slash_order=ctx.slash_order
        ),
        usage_quantity=_qty(row, "usage_quantity", "quantity"),
        unit=clean_text(row.get("unit"), 80),
        currency=parse_currency(row.get("currency"), ctx.default_currency),
        cost=cost,
        discount=discount,
        tax=tax,
        charge_type=charge_type,
        tags=parse_tags(row.get("tags")),
        line_item_id=clean_text(row.get("line_item_id"), 200),
    )


# --------------------------------------------------------------------------- registry


def _has_all(*names: str) -> Callable[[set[str]], bool]:
    return lambda cols: all(n in cols for n in names)


def _azure_detect(cols: set[str]) -> bool:
    has_cost = bool(cols & {"costinbillingcurrency", "pretaxcost"})
    has_date = bool(cols & {"date", "usagedate", "usagedatetime"})
    has_sub = bool(cols & {"subscriptionid", "subscriptionguid", "subscriptionname"})
    return has_cost and has_date and has_sub


def _gcp_detect(cols: set[str]) -> bool:
    return (
        "cost" in cols
        and "currency" in cols
        and bool(cols & {"usage_start_time"})
        and bool(cols & {"service.description", "service_description"})
    )


FORMATS: list[FormatSpec] = [
    FormatSpec(
        "aws_cur",
        "AWS Cost and Usage Report (legacy CUR)",
        "aws",
        _has_all("lineitem/usagestartdate", "lineitem/unblendedcost"),
        map_aws_cur,
    ),
    FormatSpec(
        "aws_cur2",
        "AWS Data Exports - CUR 2.0",
        "aws",
        _has_all("line_item_usage_start_date", "line_item_unblended_cost"),
        map_aws_cur2,
    ),
    FormatSpec(
        "focus",
        "FinOps FOCUS export",
        None,
        _has_all("billedcost", "chargeperiodstart", "servicename"),
        map_focus,
    ),
    FormatSpec("azure_cost", "Azure cost details export", "azure", _azure_detect, map_azure),
    FormatSpec("gcp_export", "Google Cloud billing export (BigQuery, as CSV)", "gcp", _gcp_detect, map_gcp),
    FormatSpec(
        "generic", "CloudCost generic template", None, _has_all("service", "usage_date", "cost"), map_generic
    ),
]

FORMAT_BY_NAME = {f.name: f for f in FORMATS}


def detect_format(columns: set[str]) -> FormatSpec | None:
    for spec in FORMATS:
        if spec.detect(columns):
            return spec
    return None


def describe_formats() -> list[dict[str, Any]]:
    return [{"name": f.name, "label": f.label, "provider": f.provider} for f in FORMATS]
