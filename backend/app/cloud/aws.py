"""Amazon Web Services: Cost Explorer ``GetCostAndUsage`` (read-only), signed with Signature Version 4.

* Identity check: STS ``GetCallerIdentity`` (needs no permission and is free).
* Costs: Cost Explorer, daily ``UnblendedCost`` grouped by SERVICE and LINKED_ACCOUNT, following
  ``NextPageToken``. AWS charges USD 0.01 per Cost Explorer API request.
* Detail: the API gives service x account x day totals only (no region, resource or tags); credits are already
  netted into the services as Cost Explorer reports them. Import the Cost and Usage Report CSV for line-level detail.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import quote

import httpx

from app.cloud import http
from app.cloud.base import Adapter, CredentialField
from app.cloud.http import ProviderError
from app.config import get_settings
from app.ingest.normalize import NormalizedRecord, RowError, parse_currency, parse_decimal

ZERO = Decimal(0)

ACCESS_KEY = re.compile(r"^(AKIA|ASIA)[A-Z0-9]{16}$")
CE_ENDPOINT = "https://ce.us-east-1.amazonaws.com/"
STS_ENDPOINT = "https://sts.amazonaws.com/"

POLICY = {
    "Version": "2012-10-17",
    "Statement": [
        {
            "Sid": "CloudCostReadOnly",
            "Effect": "Allow",
            "Action": ["ce:GetCostAndUsage"],
            "Resource": "*",
        }
    ],
}


def _hmac(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def signing_key(secret: str, day: str, region: str, service: str) -> bytes:
    k = _hmac(("AWS4" + secret).encode("utf-8"), day)
    k = _hmac(k, region)
    k = _hmac(k, service)
    return _hmac(k, "aws4_request")


def sign_v4(
    request: httpx.Request,
    *,
    access_key: str,
    secret_key: str,
    region: str,
    service: str,
    session_token: str | None = None,
    now: datetime | None = None,
) -> None:
    """Add AWS Signature Version 4 headers to ``request`` (in place)."""
    moment = (now or datetime.now(UTC)).astimezone(UTC)
    amz_date = moment.strftime("%Y%m%dT%H%M%SZ")
    day = moment.strftime("%Y%m%d")
    request.headers["x-amz-date"] = amz_date
    if session_token:
        request.headers["x-amz-security-token"] = session_token
    body = request.content or b""
    payload_hash = hashlib.sha256(body).hexdigest()
    canonical_uri = quote(request.url.path or "/", safe="/-_.~")
    pairs = sorted(
        (quote(k, safe="-_.~"), quote(v, safe="-_.~")) for k, v in request.url.params.multi_items()
    )
    canonical_query = "&".join(f"{k}={v}" for k, v in pairs)
    headers = {k.lower(): " ".join(v.strip().split()) for k, v in request.headers.items()}
    headers["host"] = request.url.netloc.decode("ascii")
    signed = sorted(
        h for h in headers if h in ("host", "content-type", "x-amz-target") or h.startswith("x-amz-")
    )
    canonical_headers = "".join(f"{h}:{headers[h]}\n" for h in signed)
    signed_headers = ";".join(signed)
    canonical_request = "\n".join(
        [request.method, canonical_uri, canonical_query, canonical_headers, signed_headers, payload_hash]
    )
    scope = f"{day}/{region}/{service}/aws4_request"
    string_to_sign = "\n".join(
        ["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical_request.encode("utf-8")).hexdigest()]
    )
    signature = hmac.new(
        signing_key(secret_key, day, region, service), string_to_sign.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    request.headers["Authorization"] = (
        f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, SignedHeaders={signed_headers}, Signature={signature}"
    )


class AwsAdapter(Adapter):
    provider = "aws"
    label = "Amazon Web Services"
    api_name = "Cost Explorer GetCostAndUsage"
    credential_fields = (
        CredentialField(
            "access_key_id", "Access key ID", secret=False, help="Of an IAM user with only the policy below."
        ),
        CredentialField("secret_access_key", "Secret access key"),
        CredentialField(
            "session_token", "Session token", required=False, help="Only for temporary credentials."
        ),
    )
    permissions = {
        "summary": "An IAM user or role allowed only ce:GetCostAndUsage (read-only). For an AWS Organization, "
        "use the management (payer) account to see all linked accounts.",
        "policy": POLICY,
    }
    cost_note = (
        "AWS charges USD 0.01 per Cost Explorer API request; a 90-day sync usually needs 1-5 requests."
    )
    detail_note = "Daily cost per service and linked account. No regions, resources or tags: import the Cost and Usage Report (CSV) for those."

    def check_inputs(self, creds: dict[str, str], settings: dict[str, Any]) -> None:
        super().check_inputs(creds, settings)
        if not ACCESS_KEY.match(creds.get("access_key_id", "").strip()):
            raise ProviderError("The access key ID must look like AKIA... or ASIA... (20 characters).")

    def hint(self, creds: dict[str, str]) -> str:
        key = creds.get("access_key_id", "")
        return f"{key[:4]}…{key[-4:]}" if len(key) >= 8 else "configured"

    def _sign(self, creds: dict[str, str], service: str) -> Any:
        def sign(req: httpx.Request) -> None:
            sign_v4(
                req,
                access_key=creds["access_key_id"].strip(),
                secret_key=creds["secret_access_key"].strip(),
                region="us-east-1",
                service=service,
                session_token=(creds.get("session_token") or "").strip() or None,
            )

        return sign

    def validate(self, creds: dict[str, str], settings: dict[str, Any]) -> str:
        self.check_inputs(creds, settings)
        response = http.request(
            "AWS",
            "POST",
            STS_ENDPOINT,
            headers={"Content-Type": "application/x-www-form-urlencoded; charset=utf-8"},
            content=b"Action=GetCallerIdentity&Version=2011-06-15",
            sign=self._sign(creds, "sts"),
        )
        account = re.search(r"<Account>(\d{12})</Account>", response.text)
        arn = re.search(r"<Arn>([^<]{1,300})</Arn>", response.text)
        if not account:
            raise ProviderError("AWS STS returned an unexpected response.")
        return f"AWS account {account.group(1)}" + (f" as {arn.group(1)}" if arn else "")

    def fetch(
        self, creds: dict[str, str], settings: dict[str, Any], start: date, end: date, warnings: list[str]
    ) -> Iterator[NormalizedRecord]:
        self.check_inputs(creds, settings)
        body: dict[str, Any] = {
            # Cost Explorer's End date is exclusive.
            "TimePeriod": {"Start": start.isoformat(), "End": (end + timedelta(days=1)).isoformat()},
            "Granularity": "DAILY",
            "Metrics": ["UnblendedCost"],
            "GroupBy": [
                {"Type": "DIMENSION", "Key": "SERVICE"},
                {"Type": "DIMENSION", "Key": "LINKED_ACCOUNT"},
            ],
        }
        estimated_days: set[str] = set()
        names: dict[str, str] = {}
        max_pages = get_settings().provider_max_pages
        for _page in range(max_pages):
            response = http.request(
                "AWS Cost Explorer",
                "POST",
                CE_ENDPOINT,
                headers={
                    "Content-Type": "application/x-amz-json-1.1",
                    "X-Amz-Target": "AWSInsightsIndexService.GetCostAndUsage",
                },
                content=json.dumps(body).encode("utf-8"),
                sign=self._sign(creds, "ce"),
            )
            try:
                payload = response.json()
            except ValueError as exc:
                raise ProviderError("AWS Cost Explorer returned a non-JSON response.") from exc
            for attr in payload.get("DimensionValueAttributes") or []:
                desc = (attr.get("Attributes") or {}).get("description")
                if attr.get("Value") and desc:
                    names[str(attr["Value"])] = str(desc)[:200]
            for period in payload.get("ResultsByTime") or []:
                day_text = (period.get("TimePeriod") or {}).get("Start", "")
                if period.get("Estimated"):
                    estimated_days.add(day_text)
                try:
                    day = date.fromisoformat(day_text)
                except ValueError as exc:
                    raise ProviderError(
                        f"AWS Cost Explorer returned an invalid date '{day_text[:20]}'."
                    ) from exc
                for group in period.get("Groups") or []:
                    keys = group.get("Keys") or []
                    metric = (group.get("Metrics") or {}).get("UnblendedCost") or {}
                    service = str(keys[0] if keys else "Unknown")[:200]
                    account = str(keys[1] if len(keys) > 1 else "")[:200]
                    try:
                        amount = parse_decimal(str(metric.get("Amount", "")), "UnblendedCost")
                        currency = parse_currency(str(metric.get("Unit", "")), None)
                    except RowError as exc:
                        raise ProviderError(f"AWS Cost Explorer returned an unusable amount: {exc}") from exc
                    assert amount is not None
                    is_tax = service == "Tax"
                    yield NormalizedRecord(
                        provider="aws",
                        account_id=account,
                        account_name=names.get(account, ""),
                        service=service,
                        resource_id="",
                        region="",
                        usage_date=day,
                        usage_quantity=None,
                        unit="",
                        currency=currency,
                        cost=ZERO if is_tax else amount,
                        discount=ZERO,
                        tax=amount if is_tax else ZERO,
                        charge_type="tax" if is_tax else "usage",
                        line_item_id="aws-ce",
                    )
            token = payload.get("NextPageToken")
            if not token:
                break
            body["NextPageToken"] = token
        else:
            raise ProviderError(
                f"AWS Cost Explorer returned more than {max_pages} pages; sync a shorter period."
            )
        if estimated_days:
            warnings.append(
                f"AWS marks {len(estimated_days)} day(s) as estimated; amounts can still change. Sync again later."
            )
