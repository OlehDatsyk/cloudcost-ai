"""Cloud provider adapters, with every provider API mocked (httpx.MockTransport).

These tests check request construction, pagination, retries, error handling and read-only behaviour against
responses shaped like the providers' documented APIs. They do not prove the adapters work against the real
providers: that has not been tested (see PROJECT_REVIEW.md).
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import select

from app.cloud import http as cloud_http
from app.cloud.aws import sign_v4
from app.cloud.gcp import build_query
from app.db import get_sessionmaker
from app.models import CloudAccount
from app.services.crypto import decrypt
from tests.conftest import Account, ProviderApi, row

AWS_CREDS = {
    "access_key_id": "AKIAIOSFODNN7EXAMPLE",
    "secret_access_key": "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
}
SUB = "0b1f6471-1bf0-4dda-aec3-111111111111"
AZURE_CREDS = {"tenant_id": "72f988bf-86f1-41af-91ab-2d7cd011db47", "client_id": "11111111-2222-3333-4444-555555555555",
               "client_secret": "azure-client-secret-value-123"}  # fmt: skip

TODAY = datetime.now(UTC).date()
D1 = TODAY - timedelta(days=10)
D2 = TODAY - timedelta(days=9)


def test_sigv4_matches_the_aws_documentation_example() -> None:
    """Example from the AWS General Reference ("Signature Version 4 signing process", IAM ListUsers)."""
    req = httpx.Request(
        "GET",
        "https://iam.amazonaws.com/?Action=ListUsers&Version=2010-05-08",
        headers={"Content-Type": "application/x-www-form-urlencoded; charset=utf-8"},
    )
    sign_v4(req, access_key="AKIDEXAMPLE", secret_key="wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY", region="us-east-1",
            service="iam", now=datetime(2015, 8, 30, 12, 36, tzinfo=UTC))  # fmt: skip
    assert req.headers["Authorization"] == (
        "AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20150830/us-east-1/iam/aws4_request, "
        "SignedHeaders=content-type;host;x-amz-date, "
        "Signature=5d672d79c15b13162d9279b0855cfba6789a8edb4c82c400e06b5924a6f2b5d7"
    )


def _create(
    acc: Account, provider: str, creds: dict[str, str] | None, settings: dict[str, str] | None = None
) -> dict:
    r = acc.post("/cloud-accounts", json={"provider": provider, "name": f"{provider} test", "connection_type": "api",
                                          "settings": settings or {}, "credentials": creds})  # fmt: skip
    assert r.status_code == 201, r.text
    return dict(r.json())


def test_credentials_are_encrypted_and_never_returned(account: Account) -> None:
    created = _create(account, "aws", AWS_CREDS)
    text = (
        json.dumps(created)
        + account.get("/cloud-accounts").text
        + account.get(f"/cloud-accounts/{created['id']}").text
    )
    assert AWS_CREDS["secret_access_key"] not in text and "credentials_encrypted" not in text
    assert created["credentials_configured"] is True and created["credentials_hint"] == "AKIA…MPLE"
    with get_sessionmaker()() as db:
        stored = db.scalar(select(CloudAccount.credentials_encrypted))
    assert stored and stored.startswith("enc:v1:") and "wJalr" not in stored
    assert json.loads(decrypt(stored) or "{}")["secret_access_key"] == AWS_CREDS["secret_access_key"]


def test_account_without_credentials_is_not_connected(account: Account) -> None:
    created = _create(account, "aws", None)
    assert created["status"] == "not_connected" and created["credentials_configured"] is False
    r = account.post(f"/cloud-accounts/{created['id']}/sync", json={"start": str(D1), "end": str(D2)})
    assert r.status_code == 409 and "not connected" in r.json()["detail"]
    v = account.post(f"/cloud-accounts/{created['id']}/verify").json()
    assert v["ok"] is False and v["account"]["status"] != "connected"
    manual = account.post("/cloud-accounts", json={"provider": "azure", "name": "CSV only"}).json()
    assert manual["status"] == "manual"


def test_invalid_credential_shapes_are_refused(account: Account) -> None:
    r = account.post("/cloud-accounts", json={"provider": "aws", "name": "x", "connection_type": "api",
                                              "credentials": {"access_key_id": "nope", "secret_access_key": "x"}})  # fmt: skip
    assert r.status_code == 422
    r = account.post("/cloud-accounts", json={"provider": "azure", "name": "x", "connection_type": "api",
                                              "settings": {"subscription_id": "not-a-guid"}, "credentials": AZURE_CREDS})  # fmt: skip
    assert r.status_code == 422


# --------------------------------------------------------------------------- AWS


def _ce_page(
    day: date, groups: list[tuple[str, str, str]], token: str | None = None, estimated: bool = False
) -> dict:
    page: dict[str, Any] = {
        "ResultsByTime": [
            {
                "TimePeriod": {"Start": day.isoformat(), "End": (day + timedelta(days=1)).isoformat()},
                "Estimated": estimated,
                "Groups": [
                    {"Keys": [svc, acct], "Metrics": {"UnblendedCost": {"Amount": amt, "Unit": "USD"}}}
                    for svc, acct, amt in groups
                ],
            }
        ],
        "DimensionValueAttributes": [{"Value": "111111111111", "Attributes": {"description": "Prod"}}],
    }
    if token:
        page["NextPageToken"] = token
    return page


def test_aws_verify_and_sync_with_pagination(account: Account, provider_api: ProviderApi) -> None:
    acc = _create(account, "aws", AWS_CREDS)
    provider_api.add("POST", "https://sts.amazonaws.com/", (200, "<GetCallerIdentityResponse><GetCallerIdentityResult>"
                     "<Arn>arn:aws:iam::111111111111:user/cloudcost</Arn><Account>111111111111</Account>"
                     "</GetCallerIdentityResult></GetCallerIdentityResponse>"))  # fmt: skip
    v = account.post(f"/cloud-accounts/{acc['id']}/verify").json()
    assert v["ok"] is True and "111111111111" in v["message"] and v["account"]["status"] == "connected"
    sts = provider_api.requests[-1]
    assert sts.headers["Authorization"].startswith("AWS4-HMAC-SHA256 Credential=AKIAIOSFODNN7EXAMPLE/")
    assert AWS_CREDS["secret_access_key"] not in str(sts.headers)

    provider_api.add(
        "POST", "https://ce.us-east-1.amazonaws.com/",
        (200, _ce_page(D1, [("Amazon EC2", "111111111111", "12.3456789"), ("Tax", "111111111111", "2.00")], token="p2")),
        (200, _ce_page(D2, [("Amazon S3", "111111111111", "0.50")], estimated=True)),
    )  # fmt: skip
    imp = account.post(f"/cloud-accounts/{acc['id']}/sync", json={"start": str(D1), "end": str(D2)}).json()
    assert imp["status"] == "completed", imp
    assert (
        imp["rows_imported"] == 3
        and imp["totals"]["USD"]["net"] == "14.8456789"
        and imp["totals"]["USD"]["tax"] == "2"
    )
    assert any("estimated" in w.lower() for w in imp["warnings"])
    ce_calls = [r for r in provider_api.requests if r.url.host.startswith("ce.")]
    assert len(ce_calls) == 2
    first, second = (json.loads(r.content) for r in ce_calls)
    assert first["TimePeriod"] == {"Start": str(D1), "End": str(D2 + timedelta(days=1))}  # End is exclusive
    assert "NextPageToken" not in first and second["NextPageToken"] == "p2"
    assert all(r.headers["X-Amz-Target"] == "AWSInsightsIndexService.GetCostAndUsage" for r in ce_calls)
    recs = account.get("/costs/records", params={"currency": "USD"}).json()["items"]
    assert {r["account_name"] for r in recs} == {"Prod"}


def test_sync_again_replaces_previous_api_records(account: Account, provider_api: ProviderApi) -> None:
    acc = _create(account, "aws", AWS_CREDS)
    provider_api.add(
        "POST",
        "https://ce.us-east-1.amazonaws.com/",
        (200, _ce_page(D1, [("Amazon EC2", "111111111111", "10")])),
    )
    account.post(f"/cloud-accounts/{acc['id']}/sync", json={"start": str(D1), "end": str(D1)})
    provider_api.add(
        "POST",
        "https://ce.us-east-1.amazonaws.com/",
        (200, _ce_page(D1, [("Amazon EC2", "111111111111", "11.5")])),
    )
    imp = account.post(f"/cloud-accounts/{acc['id']}/sync", json={"start": str(D1), "end": str(D1)}).json()
    assert imp["status"] == "completed"
    assert account.get("/costs/summary").json()["net"] == "11.5"


def test_provider_auth_failure_marks_the_account_and_is_redacted(
    account: Account, provider_api: ProviderApi
) -> None:
    acc = _create(account, "aws", AWS_CREDS)
    provider_api.add("POST", "https://ce.us-east-1.amazonaws.com/", (403, {"__type": "AccessDeniedException",
                     "Message": f"User is not authorized; key {AWS_CREDS['secret_access_key']}"}))  # fmt: skip
    imp = account.post(f"/cloud-accounts/{acc['id']}/sync", json={"start": str(D1), "end": str(D2)}).json()
    assert imp["status"] == "failed" and "HTTP 403" in imp["error_message"]
    assert AWS_CREDS["secret_access_key"] not in imp["error_message"]
    detail = account.get(f"/cloud-accounts/{acc['id']}").json()
    assert detail["status"] == "error" and AWS_CREDS["secret_access_key"] not in detail["last_error"]
    assert account.get("/costs/summary").json().get("empty") is True


def test_retries_on_throttling_then_succeeds(account: Account, provider_api: ProviderApi) -> None:
    acc = _create(account, "aws", AWS_CREDS)
    provider_api.add(
        "POST", "https://ce.us-east-1.amazonaws.com/",
        httpx.Response(429, json={"__type": "ThrottlingException"}, headers={"Retry-After": "1"}),
        (503, {"message": "busy"}),
        (200, _ce_page(D1, [("Amazon EC2", "111111111111", "1")])),
    )  # fmt: skip
    imp = account.post(f"/cloud-accounts/{acc['id']}/sync", json={"start": str(D1), "end": str(D1)}).json()
    assert imp["status"] == "completed" and len(provider_api.requests) == 3


def test_provider_outage_fails_after_bounded_retries(account: Account, provider_api: ProviderApi) -> None:
    acc = _create(account, "aws", AWS_CREDS)
    provider_api.add("POST", "https://ce.us-east-1.amazonaws.com/", httpx.ConnectError("down"))
    imp = account.post(f"/cloud-accounts/{acc['id']}/sync", json={"start": str(D1), "end": str(D1)}).json()
    assert imp["status"] == "failed" and "unavailable after 4 attempts" in imp["error_message"]
    assert len(provider_api.requests) == 4


def test_malformed_provider_data_is_rejected(account: Account, provider_api: ProviderApi) -> None:
    acc = _create(account, "aws", AWS_CREDS)
    provider_api.add(
        "POST", "https://ce.us-east-1.amazonaws.com/", (200, _ce_page(D1, [("Amazon EC2", "1", "1,000.00")]))
    )
    imp = account.post(f"/cloud-accounts/{acc['id']}/sync", json={"start": str(D1), "end": str(D1)}).json()
    assert imp["status"] == "failed" and "unusable amount" in imp["error_message"]


def test_sync_range_validation(account: Account) -> None:
    acc = _create(account, "aws", AWS_CREDS)
    url = f"/cloud-accounts/{acc['id']}/sync"
    assert (
        account.post(url, json={"start": str(TODAY), "end": str(TODAY + timedelta(days=1))}).status_code
        == 422
    )
    assert (
        account.post(url, json={"start": str(TODAY - timedelta(days=200)), "end": str(TODAY)}).status_code
        == 422
    )
    assert account.post(url, json={"start": str(D2), "end": str(D1)}).status_code == 422


# --------------------------------------------------------------------------- Azure


def _azure_page(rows: list[list[Any]], next_link: str | None = None) -> dict:
    return {"properties": {
        "columns": [{"name": "Cost"}, {"name": "UsageDate"}, {"name": "ServiceName"}, {"name": "ResourceLocation"},
                    {"name": "ChargeType"}, {"name": "Currency"}],
        "rows": rows, "nextLink": next_link,
    }}  # fmt: skip


def test_azure_sync_follows_next_link(account: Account, provider_api: ProviderApi) -> None:
    acc = _create(account, "azure", AZURE_CREDS, {"subscription_id": SUB})
    token_url = f"https://login.microsoftonline.com/{AZURE_CREDS['tenant_id']}/oauth2/v2.0/token"
    provider_api.add("POST", token_url, (200, {"access_token": "azure-token", "expires_in": 3600}))
    query_url = f"https://management.azure.com/subscriptions/{SUB}/providers/Microsoft.CostManagement/query"
    d1 = int(D1.strftime("%Y%m%d"))
    provider_api.add(
        "POST", query_url,
        (200, _azure_page([[4.5, d1, "Virtual Machines", "uksouth", "usage", "GBP"]],
                          next_link=f"{query_url}?api-version=2023-11-01&$skiptoken=abc")),
        (200, _azure_page([[-1.25, d1, "Virtual Machines", "uksouth", "Refund", "GBP"]])),
    )  # fmt: skip
    imp = account.post(f"/cloud-accounts/{acc['id']}/sync", json={"start": str(D1), "end": str(D1)}).json()
    assert imp["status"] == "completed", imp
    assert imp["totals"]["GBP"]["net"] == "3.25" and imp["rows_imported"] == 2
    token_req = provider_api.requests[0]
    assert b"grant_type=client_credentials" in token_req.content
    body = json.loads(provider_api.requests[1].content)
    assert body["type"] == "ActualCost" and body["timePeriod"]["from"].startswith(str(D1))
    assert provider_api.requests[1].headers["Authorization"] == "Bearer azure-token"
    assert "skiptoken=abc" in str(provider_api.requests[2].url)


def test_azure_next_link_to_another_host_is_refused(account: Account, provider_api: ProviderApi) -> None:
    acc = _create(account, "azure", AZURE_CREDS, {"subscription_id": SUB})
    provider_api.add(
        "POST",
        f"https://login.microsoftonline.com/{AZURE_CREDS['tenant_id']}/oauth2/v2.0/token",
        (200, {"access_token": "t"}),
    )
    provider_api.add("POST", f"https://management.azure.com/subscriptions/{SUB}/providers/Microsoft.CostManagement/query",
                     (200, _azure_page([], next_link="https://evil.example.com/steal")))  # fmt: skip
    imp = account.post(f"/cloud-accounts/{acc['id']}/sync", json={"start": str(D1), "end": str(D1)}).json()
    assert imp["status"] == "failed" and "unexpected host" in imp["error_message"]
    assert not any(r.url.host == "evil.example.com" for r in provider_api.requests)


# --------------------------------------------------------------------------- Google Cloud


@pytest.fixture(scope="module")
def gcp_key() -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()
    return json.dumps({"type": "service_account", "client_email": "cloudcost@proj.iam.gserviceaccount.com",
                       "private_key": pem, "token_uri": "https://attacker.example.com/token"})  # fmt: skip


def test_gcp_sync_with_job_polling_and_pages(
    account: Account, provider_api: ProviderApi, gcp_key: str
) -> None:
    table = "billing-proj.billing.gcp_billing_export_v1_0123AB_4567CD_89EF01"
    acc = _create(account, "gcp", {"service_account_json": gcp_key}, {"billing_table": table})
    assert acc["credentials_hint"] == "cloudcost@proj.iam.gserviceaccount.com"
    provider_api.add("POST", "https://oauth2.googleapis.com/token", (200, {"access_token": "gcp-token"}))
    fields = {
        "fields": [
            {"name": n}
            for n in (
                "usage_date",
                "project_id",
                "project_name",
                "service",
                "region",
                "currency",
                "cost_type",
                "cost",
                "credits",
            )
        ]
    }
    provider_api.add("POST", "https://bigquery.googleapis.com/bigquery/v2/projects/billing-proj/queries",
                     (200, {"jobReference": {"jobId": "job_1", "location": "EU"}, "jobComplete": False}))  # fmt: skip

    def row_(cost: str, credits: str) -> dict:
        return {"f": [{"v": str(D1)}, {"v": "p1"}, {"v": "Project 1"}, {"v": "Compute Engine"}, {"v": "europe-west2"},
                      {"v": "GBP"}, {"v": "regular"}, {"v": cost}, {"v": credits}]}  # fmt: skip

    provider_api.add(
        "GET", "https://bigquery.googleapis.com/bigquery/v2/projects/billing-proj/queries/job_1",
        (200, {"jobComplete": True, "schema": fields, "rows": [row_("10.5", "-2.5")], "pageToken": "t2"}),
        (200, {"jobComplete": True, "schema": fields, "rows": [row_("1", "0")]}),
    )  # fmt: skip
    imp = account.post(f"/cloud-accounts/{acc['id']}/sync", json={"start": str(D1), "end": str(D1)}).json()
    assert imp["status"] == "completed", imp
    assert imp["totals"]["GBP"] == {**imp["totals"]["GBP"], "cost": "11.5", "discount": "-2.5", "net": "9"}
    # The key's own token_uri is ignored: tokens are only ever requested from Google.
    assert not any(r.url.host == "attacker.example.com" for r in provider_api.requests)
    query = json.loads(provider_api.requests[1].content)
    assert query["dryRun"] is False and query["maximumBytesBilled"] and query["parameterMode"] == "NAMED"
    assert str(D1) not in query["query"]  # dates are bound parameters, not SQL text
    assert "pageToken=t2" in str(provider_api.requests[3].url) and "location=EU" in str(
        provider_api.requests[3].url
    )


@pytest.mark.parametrize(
    "table", ["proj.ds.t; DROP TABLE x", "proj.ds", "`proj`.ds.t", "proj.ds.t--", "a.b.c OR 1=1"]
)
def test_gcp_table_name_cannot_inject_sql(table: str) -> None:
    from app.cloud.http import ProviderError

    with pytest.raises(ProviderError):
        build_query(table)


# --------------------------------------------------------------------------- read-only guarantee


def test_only_read_only_provider_operations_are_called(
    account: Account, provider_api: ProviderApi, gcp_key: str
) -> None:
    """Every outbound call goes through app.cloud.http and is one of the documented read-only operations."""
    test_aws_verify_and_sync_with_pagination(account, provider_api)
    allowed = {
        ("POST", "https://sts.amazonaws.com/"),  # GetCallerIdentity
        ("POST", "https://ce.us-east-1.amazonaws.com/"),  # GetCostAndUsage
    }
    assert set(cloud_http.CALL_LOG) <= allowed
    targets = {r.headers.get("X-Amz-Target") for r in provider_api.requests if r.url.host.startswith("ce.")}
    assert targets == {"AWSInsightsIndexService.GetCostAndUsage"}
    sts_bodies = {r.content for r in provider_api.requests if r.url.host == "sts.amazonaws.com"}
    assert sts_bodies == {b"Action=GetCallerIdentity&Version=2011-06-15"}


def test_codebase_has_no_infrastructure_changing_calls() -> None:
    """Static check: no provider SDKs and no mutating API names anywhere in the backend."""
    from pathlib import Path

    forbidden = ["boto3", "azure.mgmt", "googleapiclient", "TerminateInstances", "StopInstances", "DeleteBucket",
                 "ModifyInstance", "deallocate", "instances.delete", "instances.stop", "virtualMachines/", "/delete"]  # fmt: skip
    root = Path(__file__).resolve().parent.parent / "app"
    for path in root.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for word in forbidden:
            assert word not in text, f"{word} found in {path}"


def test_csv_and_api_overlap_warning(account: Account, provider_api: ProviderApi) -> None:
    account.import_rows([row(str(D1), "5", account_id="111111111111", currency="USD")])
    acc = _create(account, "aws", AWS_CREDS)
    provider_api.add(
        "POST",
        "https://ce.us-east-1.amazonaws.com/",
        (200, _ce_page(D1, [("Amazon EC2", "111111111111", "5")])),
    )
    imp = account.post(f"/cloud-accounts/{acc['id']}/sync", json={"start": str(D1), "end": str(D1)}).json()
    assert any("imported from files" in w and "counted twice" in w for w in imp["warnings"])
