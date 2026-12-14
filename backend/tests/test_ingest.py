"""Billing import: parsing, provider formats, currencies, decimals, dates, duplicates and file safety."""

from __future__ import annotations

import gzip
import json
from datetime import date
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from app.ingest import normalize as n
from tests.conftest import Account, generic_csv, row

UTC = ZoneInfo("UTC")


# --------------------------------------------------------------------------- unit: values


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("12.34", "12.34"),
        ("-0.0000001", "-1E-7"),
        ("1.2E-7", "1.2E-7"),
        (".5", "0.5"),
        ("+3", "3"),
        ("-0", "0"),
    ],
)
def test_decimal_parsing_is_exact(text: str, expected: str) -> None:
    assert n.parse_decimal(text, "cost") == Decimal(expected)


@pytest.mark.parametrize(
    "text", ["1,234.50", "£12", "12,5", "NaN", "inf", "1e999", "12.3.4", "0x10", "1 000"]
)
def test_decimal_parsing_rejects_ambiguous_values(text: str) -> None:
    with pytest.raises(n.RowError):
        n.parse_decimal(text, "cost")


def test_currency_is_never_assumed() -> None:
    with pytest.raises(n.RowError, match="never assumes"):
        n.parse_currency("", None)
    assert n.parse_currency("", "EUR") == "EUR"
    assert n.parse_currency(" usd ", None) == "USD"
    with pytest.raises(n.RowError, match="ISO 4217"):
        n.parse_currency("XYZ", None)
    with pytest.raises(n.RowError):
        n.parse_currency("£", None)


def test_timestamps_are_converted_to_utc_dates() -> None:
    assert n.parse_usage_date("2026-10-31T23:30:00-08:00", zone=UTC) == date(2026, 11, 1)
    assert n.parse_usage_date("2026-11-01T00:30:00+02:00", zone=UTC) == date(2026, 10, 31)
    assert n.parse_usage_date("2026-11-01T00:00:00Z", zone=UTC) == date(2026, 11, 1)
    assert n.parse_usage_date("2026-11-01 07:00:00 UTC", zone=UTC) == date(2026, 11, 1)
    # Naive timestamps are read in the import's time zone.
    assert n.parse_usage_date("2026-11-01 00:30:00", zone=ZoneInfo("Europe/Berlin")) == date(2026, 10, 31)
    assert n.parse_usage_date("2026-11-01", zone=ZoneInfo("Pacific/Auckland")) == date(2026, 11, 1)
    assert n.parse_usage_date("20261130", zone=UTC) == date(2026, 11, 30)


def test_slash_dates_require_an_explicit_order() -> None:
    with pytest.raises(n.RowError, match="ambiguous"):
        n.parse_usage_date("03/04/2026", zone=UTC)
    assert n.parse_usage_date("03/04/2026", zone=UTC, slash_order="MDY") == date(2026, 3, 4)
    assert n.parse_usage_date("03/04/2026", zone=UTC, slash_order="DMY") == date(2026, 4, 3)
    with pytest.raises(n.RowError, match="not a valid date"):
        n.parse_usage_date("02/30/2026", zone=UTC, slash_order="MDY")
    with pytest.raises(n.RowError, match="plausible"):
        n.parse_usage_date("1999-12-31", zone=UTC)


def test_tag_formats() -> None:
    assert n.parse_tags('{"team":"web","env":"prod"}') == {"team": "web", "env": "prod"}
    assert n.parse_tags('"team": "web","env": "prod"') == {"team": "web", "env": "prod"}  # Azure EA style
    assert n.parse_tags('[{"key":"team","value":"data"}]') == {"team": "data"}  # Google labels
    assert n.parse_tags("team=web;env=dev") == {"team": "web", "env": "dev"}
    assert n.parse_tags("") == {}
    assert len(n.parse_tags(json.dumps({f"k{i}": "v" for i in range(80)}))) == 50


# --------------------------------------------------------------------------- formats through the API


def _records(acc: Account, **params: str) -> list[dict]:
    r = acc.get("/costs/records", params={"limit": 500, **params})
    assert r.status_code == 200, r.text
    return list(r.json()["items"])


AWS_CUR = (
    "identity/LineItemId,identity/TimeInterval,lineItem/UsageAccountId,lineItem/LineItemType,lineItem/UsageStartDate,"
    "lineItem/ProductCode,lineItem/UsageAmount,lineItem/CurrencyCode,lineItem/UnblendedCost,lineItem/ResourceId,"
    "product/ProductName,product/regionCode,pricing/unit,resourceTags/user:Team\n"
    "a1,2026-11-01T00:00:00Z/2026-11-02T00:00:00Z,123456789012,Usage,2026-11-01T00:00:00Z,AmazonEC2,24,USD,10.0000000001,i-1,Amazon Elastic Compute Cloud,eu-west-2,Hrs,web\n"
    "a2,2026-11-01T00:00:00Z/2026-11-02T00:00:00Z,123456789012,Credit,2026-11-01T00:00:00Z,AmazonEC2,0,USD,-2.5,,Amazon Elastic Compute Cloud,,,\n"
    "a3,2026-11-01T00:00:00Z/2026-11-02T00:00:00Z,123456789012,Tax,2026-11-01T00:00:00Z,AmazonEC2,0,USD,1.2,,Amazon Elastic Compute Cloud,,,\n"
    "a4,2026-11-01T00:00:00Z/2026-11-02T00:00:00Z,123456789012,Refund,2026-11-01T00:00:00Z,AmazonS3,0,USD,-0.75,,Amazon Simple Storage Service,,,\n"
    "a5,2026-11-01T00:00:00Z/2026-11-02T00:00:00Z,123456789012,SavingsPlanNegation,2026-11-01T00:00:00Z,AmazonEC2,0,USD,-1,,Amazon Elastic Compute Cloud,,,\n"
)


def test_aws_cur_import_splits_credits_tax_and_refunds(account: Account) -> None:
    imp = account.upload(AWS_CUR.encode(), filename="cur.csv")
    assert imp["status"] == "completed" and imp["detected_format"] == "aws_cur" and imp["provider"] == "aws"
    assert imp["rows_imported"] == 5
    t = imp["totals"]["USD"]
    assert (t["cost"], t["discount"], t["tax"], t["net"]) == ("9.2500000001", "-3.5", "1.2", "6.9500000001")
    recs = {r["charge_type"]: r for r in _records(account)}
    assert recs["usage"]["tags"] == {"user:Team": "web"} and recs["usage"]["region"] == "eu-west-2"
    assert recs["usage"]["resource_id"] == "i-1" and recs["usage"]["usage_quantity"] == "24"
    assert (
        recs["refund"]["cost"] == "-0.75"
        and recs["credit"]["discount"] == "-2.5"
        and recs["tax"]["tax"] == "1.2"
    )
    assert recs["discount"]["discount"] == "-1"
    summary = account.get("/costs/summary").json()
    assert summary["net"] == "6.9500000001" and summary["refunds"] == "-0.75"


AWS_CUR2 = (
    "identity_line_item_id,identity_time_interval,line_item_usage_account_id,line_item_line_item_type,"
    "line_item_usage_start_date,line_item_product_code,line_item_usage_amount,line_item_currency_code,"
    "line_item_unblended_cost,line_item_resource_id,product_region_code,pricing_unit,resource_tags\n"
    'x1,i,123456789012,Usage,2026-11-02T00:00:00Z,AmazonRDS,1,EUR,3.30,db-1,eu-central-1,Hrs,"{""user:env"":""prod""}"\n'
)


def test_aws_cur2_import(account: Account) -> None:
    imp = account.upload(AWS_CUR2.encode())
    assert imp["detected_format"] == "aws_cur2" and imp["totals"]["EUR"]["net"] == "3.3"
    rec = _records(account)[0]
    assert (
        rec["service"] == "AmazonRDS"
        and rec["tags"] == {"user:env": "prod"}
        and rec["region"] == "eu-central-1"
    )


AZURE = (
    "Date,SubscriptionId,SubscriptionName,MeterCategory,ResourceId,ResourceLocation,Quantity,UnitOfMeasure,"
    "CostInBillingCurrency,BillingCurrencyCode,ChargeType,Tags\n"
    '11/03/2026,0b1f6471-1bf0-4dda-aec3-111111111111,Prod,Virtual Machines,/subscriptions/x/vm1,uksouth,24,1 Hour,4.80,GBP,Usage,"""team"": ""web"""\n'
    "11/03/2026,0b1f6471-1bf0-4dda-aec3-111111111111,Prod,Storage,/subscriptions/x/st1,uksouth,10,1 GB/Month,0.20,GBP,Usage,\n"
)


def test_azure_cost_details_import_reads_us_dates(account: Account) -> None:
    imp = account.upload(AZURE.encode())
    assert imp["detected_format"] == "azure_cost" and imp["provider"] == "azure"
    recs = _records(account, sort="service")
    assert {r["usage_date"] for r in recs} == {"2026-11-03"}
    assert recs[1]["tags"] == {"team": "web"} and recs[1]["service"] == "Virtual Machines"
    assert imp["totals"]["GBP"]["net"] == "5"


GCP = (
    "billing_account_id,service.description,sku.id,usage_start_time,project.id,project.name,location.region,cost,currency,"
    "usage.amount,usage.unit,credits,cost_type,labels\n"
    '01ABCD,Compute Engine,sku1,2026-11-04 03:00:00 UTC,proj-a,Project A,europe-west2,7.25,GBP,3600,seconds,"[{""name"":""SUD"",""amount"":-1.25}]",regular,"[{""key"":""team"",""value"":""data""}]"\n'
    "01ABCD,Compute Engine,tax,2026-11-04 03:00:00 UTC,proj-a,Project A,,0.5,GBP,,,[],tax,[]\n"
)


def test_gcp_export_import_sums_credits(account: Account) -> None:
    imp = account.upload(GCP.encode())
    assert imp["detected_format"] == "gcp_export"
    t = imp["totals"]["GBP"]
    assert (t["cost"], t["discount"], t["tax"], t["net"]) == ("7.25", "-1.25", "0.5", "6.5")
    usage = next(r for r in _records(account) if r["charge_type"] == "usage")
    assert usage["tags"] == {"team": "data"} and usage["account_id"] == "proj-a"


FOCUS = (
    "BilledCost,BillingCurrency,ChargePeriodStart,ServiceName,ProviderName,SubAccountId,RegionId,ChargeCategory,ResourceId,ConsumedQuantity,ConsumedUnit,Tags\n"
    '5.00,USD,2026-11-05T00:00:00Z,Amazon EC2,AWS,1111,us-east-1,Usage,i-9,10,Hours,"{""app"":""api""}"\n'
    "-1.00,USD,2026-11-05T00:00:00Z,Amazon EC2,AWS,1111,,Credit,,,,\n"
    "2.00,USD,2026-11-05T00:00:00Z,Virtual Machines,Microsoft,sub-1,eastus,Usage,vm-2,1,Hours,\n"
    "1.00,USD,2026-11-05T00:00:00Z,Cloud Storage,Google Cloud,proj-x,,Usage,,,,\n"
)


def test_focus_import_reads_provider_per_row(account: Account) -> None:
    imp = account.upload(FOCUS.encode())
    assert imp["detected_format"] == "focus" and imp["provider"] == "mixed"
    assert imp["totals"]["USD"]["net"] == "7"
    providers = account.get("/costs/breakdown", params={"dimension": "provider"}).json()
    assert {i["key"]: i["value"] for i in providers["items"]} == {"aws": "4", "azure": "2", "gcp": "1"}


def test_generic_template_download_and_import(account: Account) -> None:
    template = account.get("/imports/template.csv")
    assert template.status_code == 200 and template.text.startswith("provider,account_id")
    imp = account.upload(template.content, filename="template.csv")
    assert imp["status"] == "completed" and imp["totals"]["GBP"]["net"] == "11.23"


# --------------------------------------------------------------------------- import behaviour


def test_missing_currency_rejects_rows_unless_chosen_explicitly(account: Account) -> None:
    content = generic_csv([row("2026-11-01", "5", currency="")])
    failed = account.upload(content, filename="a.csv")
    assert failed["status"] == "failed" and "never assumes" in failed["error_message"]
    ok = account.upload(content + b"\n", filename="b.csv", default_currency="CHF")
    assert ok["status"] == "completed" and list(ok["totals"]) == ["CHF"]


def test_row_errors_are_reported_and_valid_rows_imported(account: Account) -> None:
    rows = [
        row("2026-11-01", "5"),
        row("2026-11-02", "abc"),
        row("not-a-date", "1"),
        row("2026-11-03", "2", currency="ZZZ"),
    ]
    imp = account.upload(generic_csv(rows))
    assert imp["status"] == "completed_with_errors"
    assert (imp["rows_total"], imp["rows_imported"], imp["rows_rejected"]) == (4, 1, 3)
    detail = account.get(f"/imports/{imp['id']}").json()
    assert [e["row"] for e in detail["errors"]] == [2, 3, 4]
    assert "plain number" in detail["errors"][0]["message"]


def test_same_file_twice_is_refused(account: Account) -> None:
    content = generic_csv([row("2026-11-01", "5")])
    first = account.upload(content)
    second = account.post("/imports", files={"file": ("again.csv", content, "text/csv")})
    assert second.status_code == 409 and second.json()["detail"]["import_id"] == first["id"]
    assert account.get("/costs/summary").json()["net"] == "5"


def test_overlapping_files_skip_duplicate_lines_but_keep_identical_lines_within_a_file(
    account: Account,
) -> None:
    # Two genuinely identical lines in one file are both real charges.
    first = account.import_rows([row("2026-11-01", "5"), row("2026-11-01", "5"), row("2026-11-02", "7")])
    assert first["rows_imported"] == 3
    # The next export overlaps: the same three lines plus a new day.
    second = account.import_rows(
        [row("2026-11-01", "5"), row("2026-11-01", "5"), row("2026-11-02", "7"), row("2026-11-03", "1")]
    )
    assert (second["rows_imported"], second["rows_duplicate"]) == (1, 3)
    assert account.get("/costs/summary").json()["net"] == "18"
    assert any("cover the same accounts and dates" in w for w in second["warnings"])


def test_restated_period_can_replace_earlier_records(account: Account) -> None:
    account.import_rows([row("2026-11-01", "5"), row("2026-11-02", "7")])
    restated = account.import_rows(
        [row("2026-11-01", "5.10"), row("2026-11-02", "7")], on_overlap="replace_period"
    )
    assert restated["rows_imported"] == 2
    assert any("Replaced 2" in w for w in restated["warnings"])
    assert account.get("/costs/summary").json()["net"] == "12.1"


def test_different_currencies_in_one_file_are_kept_apart(account: Account) -> None:
    imp = account.import_rows(
        [row("2026-11-01", "5", currency="GBP"), row("2026-11-01", "6", currency="USD")]
    )
    assert set(imp["totals"]) == {"GBP", "USD"} and any("never added together" in w for w in imp["warnings"])
    r = account.get("/costs/summary")
    assert r.status_code == 422 and set(r.json()["detail"]["currencies"]) == {"GBP", "USD"}
    assert account.get("/costs/summary", params={"currency": "USD"}).json()["net"] == "6"


def test_gzip_upload_and_original_file_preserved(account: Account) -> None:
    content = generic_csv([row("2026-11-01", "5")])
    imp = account.upload(gzip.compress(content), filename="billing.csv.gz")
    assert imp["status"] == "completed"
    original = account.get(f"/imports/{imp['id']}/original")
    assert original.status_code == 200 and gzip.decompress(original.content) == content
    plain = account.upload(generic_csv([row("2026-11-02", "1")]), filename="plain.csv")
    assert account.get(f"/imports/{plain['id']}/original").content == generic_csv([row("2026-11-02", "1")])


def test_decompression_bomb_is_refused(account: Account, settings_env) -> None:
    settings_env(MAX_IMPORT_UNCOMPRESSED_BYTES="100000")
    bomb = gzip.compress(b"provider,service,usage_date,currency,cost\n" + b"a" * 5_000_000)
    imp = account.upload(bomb, filename="bomb.csv.gz")
    assert imp["status"] == "failed" and "limit" in imp["error_message"]


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"\x89PNG\r\n\x1a\n\x00\x00\x00binary", "binary"),
        ("provider,service\naws,EC2\n".encode("latin-1") + b"\xff\xfe\xfa", "not UTF-8"),
        (b"foo,bar\n1,2\n", "not recognised"),
        (b"provider,service,usage_date,currency,cost,cost\naws,x,2026-11-01,GBP,1,1\n", "Duplicate column"),
        (b"provider,service,usage_date,currency,cost\n", "no data rows"),
    ],
)
def test_bad_files_fail_cleanly(account: Account, content: bytes, message: str) -> None:
    imp = account.upload(content)
    assert imp["status"] == "failed" and message in imp["error_message"]
    assert imp["rows_imported"] == 0


def test_file_type_and_size_limits(account: Account, settings_env) -> None:
    r = account.post("/imports", files={"file": ("costs.xlsx", b"x", "application/octet-stream")})
    assert r.status_code == 422
    settings_env(MAX_IMPORT_BYTES="2048")
    big = generic_csv([row("2026-11-01", "1", resource_id="r" * 400) for _ in range(10)])
    r = account.post("/imports", files={"file": ("big.csv", big, "text/csv")})
    assert r.status_code == 413


def test_wrong_format_or_provider_choice_is_refused(account: Account) -> None:
    imp = account.upload(AZURE.encode(), provider="aws")
    assert imp["status"] == "failed" and "looks like" in imp["error_message"]
    imp = account.upload(AWS_CUR.encode(), format="gcp_export")
    assert imp["status"] == "failed" and "does not have the columns" in imp["error_message"]


def test_semicolon_delimited_and_bom(account: Account) -> None:
    content = "﻿provider;service;usage_date;currency;cost\naws;EC2;2026-11-01;GBP;1.5\n".encode()
    imp = account.upload(content)
    assert imp["status"] == "completed" and imp["totals"]["GBP"]["net"] == "1.5"


def test_positive_credits_are_kept_as_billed_with_a_warning(account: Account) -> None:
    imp = account.import_rows([row("2026-11-01", "0", discount="2", charge_type="credit")])
    assert any("positive amount" in w for w in imp["warnings"])


def test_deleting_an_import_removes_its_records(account: Account) -> None:
    imp = account.import_rows([row("2026-11-01", "5")])
    keep = account.import_rows([row("2026-11-02", "3")])
    assert account.delete(f"/imports/{imp['id']}").status_code == 204
    assert account.get("/costs/summary").json()["net"] == "3"
    assert account.get(f"/imports/{keep['id']}").status_code == 200


def test_background_processing_completes(account: Account, settings_env) -> None:
    import time

    settings_env(IMPORT_PROCESSING="background")
    imp = account.upload(generic_csv([row("2026-11-01", "5")]))
    for _ in range(100):
        status = account.get(f"/imports/{imp['id']}").json()["status"]
        if status not in ("pending", "processing"):
            break
        time.sleep(0.05)
    assert status == "completed"


def test_large_import_is_chunked_and_counted(account: Account) -> None:
    rows = [row(date(2026, 1, 1).fromordinal(date(2026, 1, 1).toordinal() + i % 300), f"{i % 97}.01", service=f"svc-{i % 40}",
                resource_id=f"r-{i}") for i in range(12_000)]  # fmt: skip
    imp = account.import_rows(rows)
    assert imp["rows_imported"] == 12_000
    expected = sum(Decimal(f"{i % 97}.01") for i in range(12_000))
    assert Decimal(imp["totals"]["GBP"]["net"]) == expected
    assert Decimal(account.get("/costs/summary").json()["net"]) == expected
