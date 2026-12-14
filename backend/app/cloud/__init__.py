"""Cloud provider adapters (read-only billing APIs)."""

from __future__ import annotations

from app.cloud.aws import AwsAdapter
from app.cloud.azure import AzureAdapter
from app.cloud.base import Adapter
from app.cloud.gcp import GcpAdapter

ADAPTERS: dict[str, Adapter] = {"aws": AwsAdapter(), "azure": AzureAdapter(), "gcp": GcpAdapter()}


def get_adapter(provider: str) -> Adapter:
    return ADAPTERS[provider]
