"""Microsoft Azure: Cost Management Query API (read-only) with a service principal (OAuth 2.0 client credentials).

* Token: Microsoft identity platform, scope ``https://management.azure.com/.default``.
* Identity check: ``GET /subscriptions/{id}`` (read-only).
* Costs: ``POST .../providers/Microsoft.CostManagement/query`` (a read operation despite the POST verb), type
  ``ActualCost``, daily, grouped by ServiceName and ResourceLocation, following ``nextLink`` (only to
  management.azure.com). Azure throttles this API; 429 responses are retried after the advertised delay.
* Role: **Cost Management Reader** on the subscription.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit

from app.cloud import http
from app.cloud.base import Adapter, CredentialField, SettingField
from app.cloud.http import ProviderError
from app.config import get_settings
from app.ingest.normalize import NormalizedRecord, RowError, parse_currency, parse_decimal

ZERO = Decimal(0)

GUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
TENANT = re.compile(r"^(?:[0-9a-fA-F-]{36}|[A-Za-z0-9][A-Za-z0-9.-]{1,250}\.[A-Za-z]{2,})$")
MANAGEMENT = "https://management.azure.com"
API_VERSION = "2023-11-01"


class AzureAdapter(Adapter):
    provider = "azure"
    label = "Microsoft Azure"
    api_name = "Cost Management Query API"
    credential_fields = (
        CredentialField("tenant_id", "Directory (tenant) ID", secret=False),
        CredentialField("client_id", "Application (client) ID", secret=False),
        CredentialField("client_secret", "Client secret"),
    )
    setting_fields = (SettingField("subscription_id", "Subscription ID"),)
    permissions = {
        "summary": "A Microsoft Entra app registration (service principal) with the built-in role "
        "'Cost Management Reader' assigned on the subscription. It can read costs and nothing else.",
        "role": "Cost Management Reader",
        "scope": "/subscriptions/<subscription-id>",
    }
    cost_note = "The Cost Management API has no per-request charge, but Azure throttles it (HTTP 429)."
    detail_note = (
        "Daily cost per service and region. For resources and tags, import a cost details export (CSV)."
    )

    def check_inputs(self, creds: dict[str, str], settings: dict[str, Any]) -> None:
        super().check_inputs(creds, settings)
        if not TENANT.match(creds.get("tenant_id", "").strip()):
            raise ProviderError("The tenant ID must be a GUID or a verified domain name.")
        if not GUID.match(creds.get("client_id", "").strip()):
            raise ProviderError("The client ID must be a GUID.")
        if not GUID.match(str(settings.get("subscription_id", "")).strip()):
            raise ProviderError("The subscription ID must be a GUID.")

    def hint(self, creds: dict[str, str]) -> str:
        cid = creds.get("client_id", "")
        return f"client {cid[:8]}…" if cid else "configured"

    def _token(self, creds: dict[str, str]) -> str:
        tenant = creds["tenant_id"].strip()
        response = http.request(
            "Microsoft identity platform",
            "POST",
            f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token",
            data={
                "grant_type": "client_credentials",
                "client_id": creds["client_id"].strip(),
                "client_secret": creds["client_secret"].strip(),
                "scope": f"{MANAGEMENT}/.default",
            },
        )
        token = (response.json() or {}).get("access_token")
        if not isinstance(token, str) or not token:
            raise ProviderError("Microsoft identity platform did not return an access token.")
        return token

    def validate(self, creds: dict[str, str], settings: dict[str, Any]) -> str:
        self.check_inputs(creds, settings)
        token = self._token(creds)
        sub = str(settings["subscription_id"]).strip()
        response = http.request(
            "Azure Resource Manager",
            "GET",
            f"{MANAGEMENT}/subscriptions/{sub}?api-version=2022-12-01",
            headers={"Authorization": f"Bearer {token}"},
        )
        name = str((response.json() or {}).get("displayName") or "")[:200]
        return f"Azure subscription {sub}" + (f" ({name})" if name else "")

    def fetch(
        self, creds: dict[str, str], settings: dict[str, Any], start: date, end: date, warnings: list[str]
    ) -> Iterator[NormalizedRecord]:
        self.check_inputs(creds, settings)
        token = self._token(creds)
        sub = str(settings["subscription_id"]).strip()
        url = f"{MANAGEMENT}/subscriptions/{sub}/providers/Microsoft.CostManagement/query?api-version={API_VERSION}"
        body = {
            "type": "ActualCost",
            "timeframe": "Custom",
            "timePeriod": {"from": f"{start.isoformat()}T00:00:00Z", "to": f"{end.isoformat()}T23:59:59Z"},
            "dataset": {
                "granularity": "Daily",
                "aggregation": {"totalCost": {"name": "Cost", "function": "Sum"}},
                "grouping": [
                    {"type": "Dimension", "name": "ServiceName"},
                    {"type": "Dimension", "name": "ResourceLocation"},
                    {"type": "Dimension", "name": "ChargeType"},
                ],
            },
        }
        for _page in range(get_settings().provider_max_pages):
            response = http.request(
                "Azure Cost Management",
                "POST",
                url,
                headers={"Authorization": f"Bearer {token}"},
                json_body=body,
            )
            props = (response.json() or {}).get("properties") or {}
            columns = [str(c.get("name", "")).lower() for c in props.get("columns") or []]
            idx = {name: i for i, name in enumerate(columns)}
            cost_col = idx.get("cost", idx.get("pretaxcost", idx.get("costusd")))
            if cost_col is None or "usagedate" not in idx:
                raise ProviderError("Azure Cost Management returned an unexpected column layout.")
            for row in props.get("rows") or []:
                yield self._record(row, idx, cost_col, sub)
            next_link = props.get("nextLink")
            if not next_link:
                return
            parts = urlsplit(str(next_link))
            if parts.scheme != "https" or parts.netloc.lower() != "management.azure.com":
                raise ProviderError("Azure returned a nextLink to an unexpected host; stopping the sync.")
            url = str(next_link)
        raise ProviderError("Azure Cost Management returned too many pages; sync a shorter period.")

    @staticmethod
    def _record(row: list[Any], idx: dict[str, int], cost_col: int, sub: str) -> NormalizedRecord:
        def col(name: str) -> str:
            i = idx.get(name)
            return "" if i is None or i >= len(row) or row[i] is None else str(row[i])

        raw_date = col("usagedate")
        try:
            day = date(int(raw_date[:4]), int(raw_date[4:6]), int(raw_date[6:8]))
            amount = parse_decimal(str(row[cost_col]), "Cost")
            currency = parse_currency(col("currency"), None)
        except (ValueError, RowError) as exc:
            raise ProviderError(f"Azure Cost Management returned an unusable row: {exc}") from exc
        assert amount is not None
        charge = col("chargetype").lower()
        charge_type = {"purchase": "purchase", "refund": "refund", "usage": "usage"}.get(
            charge, "usage" if not charge else "other"
        )
        return NormalizedRecord(
            provider="azure",
            account_id=sub,
            account_name="",
            service=(col("servicename") or "Unassigned")[:200],
            resource_id="",
            region=col("resourcelocation")[:80],
            usage_date=day,
            usage_quantity=None,
            unit="",
            currency=currency,
            cost=amount,
            discount=ZERO,
            tax=ZERO,
            charge_type=charge_type,
            line_item_id="azure-query",
        )
