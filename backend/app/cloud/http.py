"""Shared HTTP helper for provider APIs: timeouts, bounded retries with back-off on 429/5xx/network errors
(honouring Retry-After), no redirects, and error messages that never contain credentials.

Tests replace ``transport_factory`` with an ``httpx.MockTransport`` and ``sleep`` with a no-op.
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable
from typing import Any

import httpx

from app.config import get_settings
from app.services.redaction import redact_text


class ProviderError(Exception):
    """A provider call failed. ``message`` is safe to show and store (credentials are redacted)."""

    def __init__(self, message: str, *, retryable: bool = False, status: int | None = None) -> None:
        super().__init__(message)
        self.message = redact_text(message)
        self.retryable = retryable
        self.status = status


def _default_transport() -> httpx.BaseTransport | None:
    return None


transport_factory: Callable[[], httpx.BaseTransport | None] = _default_transport
sleep: Callable[[float], None] = time.sleep

# Every outbound call is recorded here by method and URL (without query string) so tests can assert that the
# adapters only ever call read-only endpoints.
CALL_LOG: deque[tuple[str, str]] = deque(maxlen=500)


def _retry_after(response: httpx.Response, attempt: int) -> float:
    for header in (
        "retry-after",
        "x-ms-ratelimit-microsoft.costmanagement-qpu-retry-after",
        "x-ms-ratelimit-microsoft.costmanagement-entity-retry-after",
    ):
        value = response.headers.get(header)
        if value:
            try:
                return min(60.0, max(0.0, float(value)))
            except ValueError:
                pass
    return min(30.0, 1.0 * 2**attempt)


def request(
    provider: str,
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    json_body: Any = None,
    content: bytes | None = None,
    data: dict[str, str] | None = None,
    sign: Callable[[httpx.Request], None] | None = None,
) -> httpx.Response:
    s = get_settings()
    attempts = s.provider_max_retries + 1
    last = ""
    with httpx.Client(
        timeout=s.provider_timeout_seconds, transport=transport_factory(), follow_redirects=False
    ) as client:
        for attempt in range(attempts):
            req = client.build_request(
                method, url, headers=headers, json=json_body, content=content, data=data
            )
            if sign is not None:
                sign(req)
            CALL_LOG.append((method.upper(), str(req.url.copy_with(query=None))))
            try:
                response = client.send(req)
            except httpx.TimeoutException:
                last = "the request timed out"
            except httpx.HTTPError as exc:
                last = f"network error ({type(exc).__name__})"
            else:
                if response.status_code < 300:
                    return response
                if response.status_code in (401, 403):
                    raise ProviderError(
                        f"{provider} refused the credentials or permissions (HTTP {response.status_code}): "
                        + _error_text(response),
                        status=response.status_code,
                    )
                if response.status_code in (408, 429) or response.status_code >= 500:
                    last = f"HTTP {response.status_code}"
                    if attempt + 1 < attempts:
                        sleep(_retry_after(response, attempt))
                    continue
                raise ProviderError(
                    f"{provider} rejected the request (HTTP {response.status_code}): "
                    + _error_text(response),
                    status=response.status_code,
                )
            if attempt + 1 < attempts:
                sleep(min(30.0, 1.0 * 2**attempt))
    raise ProviderError(f"{provider} is unavailable after {attempts} attempts ({last}).", retryable=True)


def _error_text(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        return redact_text(response.text[:300])
    for path in (("error", "message"), ("error_description",), ("message",), ("Message",), ("__type",)):
        cur: Any = payload
        for key in path:
            cur = cur.get(key) if isinstance(cur, dict) else None
        if isinstance(cur, str) and cur:
            return redact_text(cur[:300])
    return redact_text(str(payload)[:300])
