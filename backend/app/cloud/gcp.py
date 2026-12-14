"""Google Cloud: the Cloud Billing export to BigQuery, read with the BigQuery ``jobs.query`` API.

Google Cloud has no API that returns detailed costs directly; Google's documented way is to enable the Cloud
Billing export to BigQuery and query that table.

* Auth: a service account key (JSON). CloudCost signs a JWT (RS256) and exchanges it at Google's OAuth token
  endpoint for a token with the ``bigquery.readonly`` scope. Only ``https://oauth2.googleapis.com/token`` is used,
  whatever the key file says.
* Identity check: a *dry-run* of the cost query (validates access to the table and costs nothing).
* Costs: one aggregated ``SELECT`` per sync (day x project x service x region x currency x cost type, credits
  summed), paginated with ``pageToken``. The query has ``maximumBytesBilled`` set, so BigQuery refuses to run it
  if it would scan more than ``GCP_MAXIMUM_BYTES_BILLED``. Only SELECT statements are ever sent.
* Roles: ``BigQuery Data Viewer`` on the billing export dataset and ``BigQuery Job User`` on the project that runs
  the query.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from typing import Any
from urllib.parse import urlencode

import jwt

from app.cloud import http
from app.cloud.base import Adapter, CredentialField, SettingField
from app.cloud.http import ProviderError
from app.config import get_settings
from app.ingest.normalize import NormalizedRecord, RowError, parse_currency, parse_decimal

TOKEN_URI = "https://oauth2.googleapis.com/token"  # noqa: S105 - a URL, not a secret
SCOPE = "https://www.googleapis.com/auth/bigquery.readonly"
BQ = "https://bigquery.googleapis.com/bigquery/v2"
PROJECT = re.compile(r"^[a-z][a-z0-9-]{4,61}[a-z0-9]$")
TABLE = re.compile(r"^([a-z][a-z0-9-]{4,61}[a-z0-9])\.([A-Za-z0-9_]{1,1024})\.([A-Za-z0-9_]{1,1024})$")
COST_TYPES = {"regular": "usage", "tax": "tax", "adjustment": "adjustment", "rounding_error": "adjustment"}

QUERY = """
SELECT
  CAST(DATE(usage_start_time) AS STRING) AS usage_date,
  IFNULL(project.id, '') AS project_id,
  IFNULL(project.name, '') AS project_name,
  IFNULL(service.description, 'Unknown') AS service,
  IFNULL(location.region, '') AS region,
  currency,
  IFNULL(cost_type, 'regular') AS cost_type,
  CAST(SUM(CAST(cost AS NUMERIC)) AS STRING) AS cost,
  CAST(SUM(IFNULL((SELECT SUM(CAST(c.amount AS NUMERIC)) FROM UNNEST(credits) AS c), 0)) AS STRING) AS credits
FROM `{table}`
WHERE DATE(_PARTITIONTIME) >= DATE_SUB(@start_date, INTERVAL 1 DAY)
  AND DATE(usage_start_time) BETWEEN @start_date AND @end_date
GROUP BY 1, 2, 3, 4, 5, 6, 7
""".strip()


def build_query(table: str) -> str:
    if not TABLE.match(table):
        raise ProviderError("The BigQuery table must be written as project-id.dataset.table.")
    sql = QUERY.format(table=table)
    assert sql.lstrip().upper().startswith("SELECT")
    return sql


class GcpAdapter(Adapter):
    provider = "gcp"
    label = "Google Cloud"
    api_name = "BigQuery jobs.query on the Cloud Billing export"
    credential_fields = (
        CredentialField(
            "service_account_json", "Service account key (JSON)", multiline=True,
            help="The JSON key of a service account with the roles below.",
        ),
    )  # fmt: skip
    setting_fields = (
        SettingField(
            "billing_table", "Billing export table",
            help="project-id.dataset.gcp_billing_export_v1_XXXXXX_XXXXXX_XXXXXX",
        ),
        SettingField("query_project", "Project that runs the query", required=False, help="Defaults to the table's project."),
    )  # fmt: skip
    permissions = {
        "summary": "A service account with 'BigQuery Data Viewer' (roles/bigquery.dataViewer) on the billing "
        "export dataset and 'BigQuery Job User' (roles/bigquery.jobUser) on the query project. Both are "
        "read-only for data; the job user role only allows running queries.",
        "roles": ["roles/bigquery.dataViewer (dataset)", "roles/bigquery.jobUser (project)"],
        "oauth_scope": SCOPE,
    }
    cost_note = "BigQuery bills by bytes scanned. CloudCost caps each query with maximumBytesBilled."
    detail_note = "Daily cost per project, service and region with credits. For resources and labels, import a CSV of the export."

    def _key(self, creds: dict[str, str]) -> dict[str, Any]:
        try:
            key = json.loads(creds.get("service_account_json") or "")
        except json.JSONDecodeError as exc:
            raise ProviderError("The service account key is not valid JSON.") from exc
        if not isinstance(key, dict) or key.get("type") != "service_account":
            raise ProviderError("This is not a service account key (type must be 'service_account').")
        for field in ("client_email", "private_key"):
            if not isinstance(key.get(field), str) or not key[field]:
                raise ProviderError(f"The service account key has no {field}.")
        return key

    def check_inputs(self, creds: dict[str, str], settings: dict[str, Any]) -> None:
        super().check_inputs(creds, settings)
        self._key(creds)
        build_query(str(settings.get("billing_table", "")).strip())
        qp = str(settings.get("query_project") or "").strip()
        if qp and not PROJECT.match(qp):
            raise ProviderError("The query project ID is not valid.")

    def hint(self, creds: dict[str, str]) -> str:
        try:
            return str(json.loads(creds.get("service_account_json") or "{}").get("client_email", ""))[:80]
        except (json.JSONDecodeError, AttributeError):
            return "configured"

    def _token(self, creds: dict[str, str]) -> str:
        key = self._key(creds)
        now = int(time.time())
        try:
            assertion = jwt.encode(
                {"iss": key["client_email"], "scope": SCOPE, "aud": TOKEN_URI, "iat": now, "exp": now + 3600},
                key["private_key"],
                algorithm="RS256",
            )
        except (ValueError, TypeError, jwt.PyJWTError) as exc:
            raise ProviderError("The service account private key could not be used for signing.") from exc
        response = http.request(
            "Google OAuth",
            "POST",
            TOKEN_URI,
            data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion},
        )
        token = (response.json() or {}).get("access_token")
        if not isinstance(token, str) or not token:
            raise ProviderError("Google OAuth did not return an access token.")
        return token

    @staticmethod
    def _query_project(settings: dict[str, Any]) -> str:
        qp = str(settings.get("query_project") or "").strip()
        if qp:
            return qp
        m = TABLE.match(str(settings["billing_table"]).strip())
        assert m is not None
        return m.group(1)

    def _body(self, settings: dict[str, Any], start: date, end: date, *, dry_run: bool) -> dict[str, Any]:
        return {
            "query": build_query(str(settings["billing_table"]).strip()),
            "useLegacySql": False,
            "parameterMode": "NAMED",
            "queryParameters": [
                {
                    "name": "start_date",
                    "parameterType": {"type": "DATE"},
                    "parameterValue": {"value": start.isoformat()},
                },
                {
                    "name": "end_date",
                    "parameterType": {"type": "DATE"},
                    "parameterValue": {"value": end.isoformat()},
                },
            ],
            "maximumBytesBilled": str(get_settings().gcp_maximum_bytes_billed),
            "dryRun": dry_run,
            "timeoutMs": 30000,
            "maxResults": 10000,
        }

    def validate(self, creds: dict[str, str], settings: dict[str, Any]) -> str:
        self.check_inputs(creds, settings)
        token = self._token(creds)
        today = date.today()
        response = http.request(
            "BigQuery",
            "POST",
            f"{BQ}/projects/{self._query_project(settings)}/queries",
            headers={"Authorization": f"Bearer {token}"},
            json_body=self._body(settings, today.replace(day=1), today, dry_run=True),
        )
        scanned = (response.json() or {}).get("totalBytesProcessed", "?")
        return (
            f"{self.hint(creds)} can query {settings['billing_table']} (dry run would scan {scanned} bytes)"
        )

    def fetch(
        self, creds: dict[str, str], settings: dict[str, Any], start: date, end: date, warnings: list[str]
    ) -> Iterator[NormalizedRecord]:
        self.check_inputs(creds, settings)
        token = self._token(creds)
        project = self._query_project(settings)
        auth = {"Authorization": f"Bearer {token}"}
        payload = http.request(
            "BigQuery", "POST", f"{BQ}/projects/{project}/queries", headers=auth,
            json_body=self._body(settings, start, end, dry_run=False),
        ).json()  # fmt: skip
        job = payload.get("jobReference") or {}
        job_id, location = str(job.get("jobId", "")), str(job.get("location", ""))
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,1024}", job_id):
            raise ProviderError("BigQuery did not return a job reference.")
        fields: list[str] = []
        for _page in range(get_settings().provider_max_pages):
            if payload.get("jobComplete") is False:
                payload = self._results(project, job_id, location, None, auth)
                continue
            if not fields:
                fields = [str(f.get("name", "")) for f in (payload.get("schema") or {}).get("fields") or []]
            for row in payload.get("rows") or []:
                values = [cell.get("v") for cell in row.get("f") or []]
                yield self._record(dict(zip(fields, values, strict=False)))
            token_next = payload.get("pageToken")
            if not token_next:
                return
            payload = self._results(project, job_id, location, str(token_next), auth)
        raise ProviderError("BigQuery returned too many pages; sync a shorter period.")

    @staticmethod
    def _results(
        project: str, job_id: str, location: str, page_token: str | None, auth: dict[str, str]
    ) -> dict[str, Any]:
        query: dict[str, str] = {"maxResults": "10000", "timeoutMs": "30000"}
        if location:
            query["location"] = location
        if page_token:
            query["pageToken"] = page_token
        params = "?" + urlencode(query)
        return dict(
            http.request(
                "BigQuery", "GET", f"{BQ}/projects/{project}/queries/{job_id}{params}", headers=auth
            ).json()
        )

    @staticmethod
    def _record(r: dict[str, Any]) -> NormalizedRecord:
        try:
            day = date.fromisoformat(str(r.get("usage_date")))
            amount = parse_decimal(str(r.get("cost") or "0"), "cost")
            credits = parse_decimal(str(r.get("credits") or "0"), "credits")
            currency = parse_currency(str(r.get("currency") or ""), None)
        except (ValueError, RowError) as exc:
            raise ProviderError(f"BigQuery returned an unusable row: {exc}") from exc
        assert amount is not None and credits is not None
        charge_type = COST_TYPES.get(str(r.get("cost_type") or "regular").lower(), "other")
        zero = Decimal(0)
        return NormalizedRecord(
            provider="gcp",
            account_id=str(r.get("project_id") or "")[:200],
            account_name=str(r.get("project_name") or "")[:200],
            service=str(r.get("service") or "Unknown")[:200],
            resource_id="",
            region=str(r.get("region") or "")[:80],
            usage_date=day,
            usage_quantity=None,
            unit="",
            currency=currency,
            cost=zero if charge_type == "tax" else amount,
            discount=credits,
            tax=amount if charge_type == "tax" else zero,
            charge_type=charge_type,
            line_item_id="gcp-bq",
        )
