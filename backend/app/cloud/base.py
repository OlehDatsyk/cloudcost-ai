"""Provider adapter interface.

Adapters only *read* billing data. None of them calls an API that creates, changes, stops or deletes anything,
and the permissions documented for each are read-only. ``validate`` makes one read-only identity call;
``fetch`` returns normalised daily cost records for an inclusive date range.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app.cloud.http import ProviderError
from app.ingest.normalize import NormalizedRecord


@dataclass(frozen=True)
class CredentialField:
    name: str
    label: str
    secret: bool = True
    required: bool = True
    multiline: bool = False
    help: str = ""


@dataclass(frozen=True)
class SettingField:
    name: str
    label: str
    required: bool = True
    help: str = ""


@dataclass
class FetchResult:
    records: Iterator[NormalizedRecord]
    warnings: list[str] = field(default_factory=list)


class Adapter:
    provider = ""
    label = ""
    api_name = ""
    credential_fields: tuple[CredentialField, ...] = ()
    setting_fields: tuple[SettingField, ...] = ()
    permissions: dict[str, Any] = {}
    cost_note = ""
    detail_note = ""

    def check_inputs(self, creds: dict[str, str], settings: dict[str, Any]) -> None:
        for f in self.credential_fields:
            if f.required and not (creds.get(f.name) or "").strip():
                raise ProviderError(f"{f.label} is required.")
        for sf in self.setting_fields:
            if sf.required and not str(settings.get(sf.name) or "").strip():
                raise ProviderError(f"{sf.label} is required.")

    def hint(self, creds: dict[str, str]) -> str:
        return "configured"

    def validate(self, creds: dict[str, str], settings: dict[str, Any]) -> str:
        """One read-only call proving the credentials work. Returns a short, non-secret identity description."""
        raise NotImplementedError

    def fetch(
        self, creds: dict[str, str], settings: dict[str, Any], start: date, end: date, warnings: list[str]
    ) -> Iterator[NormalizedRecord]:
        raise NotImplementedError

    def describe(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "label": self.label,
            "api": self.api_name,
            "credential_fields": [f.__dict__ for f in self.credential_fields],
            "setting_fields": [f.__dict__ for f in self.setting_fields],
            "permissions": self.permissions,
            "cost_note": self.cost_note,
            "detail_note": self.detail_note,
            "verification": "Implemented against the provider's documented API and tested only with mocked "
            "responses. It has not been verified against a real account.",
        }
