"""Test fixtures.

Tests run against a real PostgreSQL database (TEST_DATABASE_URL) and never reach the internet:

* cloud provider APIs go through ``httpx.MockTransport`` (``provider_api`` fixture); any unexpected call fails;
* OpenAI and Gemini go through ``httpx.MockTransport`` fakes and the Anthropic client is a scripted fake;
* imports run inline (IMPORT_PROCESSING=inline) unless a test switches to background mode.
"""

from __future__ import annotations

import csv
import io
import json
import os
import uuid
from collections.abc import Callable, Iterator
from datetime import date, timedelta
from typing import Any

import pytest

TEST_DB = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+psycopg://cloudcost:cloudcost@127.0.0.1:5467/cloudcost_test"
)
os.environ.update(
    {
        "APP_ENV": "test",
        "DATABASE_URL": TEST_DB,
        "JWT_SECRET_KEY": "test-secret-key-that-is-long-enough-for-hs256-0123456789",
        "SECRETS_ENCRYPTION_KEY": "test-credentials-encryption-key",
        "OPENAI_API_KEY": "",
        "ANTHROPIC_API_KEY": "",
        "GEMINI_API_KEY": "",
        "AI_PROVIDER": "auto",
        "FRONTEND_DIST": "",
        "FRONTEND_URL": "http://localhost:5173",
        "BACKEND_URL": "http://localhost:8000",
        "RENDER_EXTERNAL_URL": "",
        "IMPORT_PROCESSING": "inline",
    }
)

import httpx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.ratelimit import limiter  # noqa: E402


def _ensure_database() -> None:
    url = make_url(TEST_DB)
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        if not conn.scalar(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": url.database}):
            conn.execute(text(f'CREATE DATABASE "{url.database}"'))
    admin.dispose()


@pytest.fixture(scope="session", autouse=True)
def database() -> Iterator[None]:
    get_settings.cache_clear()
    _ensure_database()
    from alembic import command
    from alembic.config import Config

    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cfg = Config(os.path.join(here, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(here, "alembic"))
    cfg.attributes["skip_logging"] = True
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    yield


def _no_network(request: httpx.Request) -> httpx.Response:
    raise AssertionError(f"Unexpected outbound request in a test: {request.method} {request.url}")


def _forbidden_anthropic_client(*_a: Any) -> Any:
    raise AssertionError("A test tried to create a real Anthropic client. Use the fake_anthropic fixture.")


@pytest.fixture(autouse=True)
def clean_db(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    from app import models
    from app.ai import providers
    from app.cloud import http as cloud_http
    from app.db import get_engine

    tables = ", ".join(t.name for t in models.Base.metadata.sorted_tables)
    with get_engine().begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} CASCADE"))
    limiter.reset()
    get_settings.cache_clear()
    providers.set_http_transport(httpx.MockTransport(_no_network))
    monkeypatch.setattr(providers, "_sleep", lambda _s: None)
    monkeypatch.setattr(providers, "anthropic_client_factory", _forbidden_anthropic_client)
    monkeypatch.setattr(cloud_http, "transport_factory", lambda: httpx.MockTransport(_no_network))
    monkeypatch.setattr(cloud_http, "sleep", lambda _s: None)
    cloud_http.CALL_LOG.clear()
    yield
    providers.set_http_transport(None)
    get_settings.cache_clear()


@pytest.fixture
def settings_env(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    def apply(**values: str) -> None:
        for k, v in values.items():
            monkeypatch.setenv(k, v)
        get_settings.cache_clear()

    return apply


@pytest.fixture
def client() -> Iterator[TestClient]:
    from app.main import create_app

    with TestClient(create_app()) as c:
        yield c


# --------------------------------------------------------------------------- provider API fake


class ProviderApi:
    """Routes provider HTTP calls by (method, host, path) to responses or callables. Unknown routes fail."""

    def __init__(self) -> None:
        self.routes: dict[tuple[str, str, str], list[Any]] = {}
        self.requests: list[httpx.Request] = []

    def add(self, method: str, url: str, *responses: Any) -> None:
        u = httpx.URL(url)
        self.routes[(method.upper(), u.host, u.path)] = list(responses)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        key = (request.method, request.url.host, request.url.path)
        queue = self.routes.get(key)
        if not queue:
            raise AssertionError(f"No fake provider route for {key}")
        item = queue[0] if len(queue) == 1 else queue.pop(0)
        if callable(item) and not isinstance(item, httpx.Response):
            item = item(request)
        if isinstance(item, BaseException):
            raise item
        if isinstance(item, httpx.Response):
            return item
        status, body = item
        return (
            httpx.Response(status, json=body)
            if not isinstance(body, str)
            else httpx.Response(status, text=body)
        )


@pytest.fixture
def provider_api(monkeypatch: pytest.MonkeyPatch) -> ProviderApi:
    from app.cloud import http as cloud_http

    api = ProviderApi()
    monkeypatch.setattr(cloud_http, "transport_factory", lambda: httpx.MockTransport(api))
    return api


# --------------------------------------------------------------------------- AI fakes


class _Block:
    def __init__(self, text_value: str) -> None:
        self.type = "text"
        self.text = text_value


class _Message:
    def __init__(self, text_value: str, stop_reason: str = "end_turn") -> None:
        self.content = [_Block(text_value)]
        self.stop_reason = stop_reason


class FakeAnthropic:
    """Scripted stand-in for ``anthropic.Anthropic``. Items: dicts (returned as JSON), (text, stop_reason) tuples,
    exceptions, or callables taking the request kwargs. The last item repeats."""

    def __init__(self) -> None:
        self.script: list[Any] = [{}]
        self.calls: list[dict[str, Any]] = []
        outer = self

        class _Messages:
            def create(self, **kwargs: Any) -> _Message:
                return outer._create(kwargs)

        class _Beta:
            messages = _Messages()

        self.messages = _Messages()
        self.beta = _Beta()

    def set(self, *items: Any) -> None:
        self.script = list(items)

    def factory(self, api_key: str, timeout: float, max_retries: int) -> FakeAnthropic:
        return self

    def _create(self, kwargs: dict[str, Any]) -> _Message:
        self.calls.append(kwargs)
        item = self.script[min(len(self.calls) - 1, len(self.script) - 1)]
        if callable(item) and not isinstance(item, type):
            item = item(kwargs)
        if isinstance(item, BaseException):
            raise item
        if isinstance(item, tuple):
            return _Message(item[0], item[1])
        if isinstance(item, dict):
            return _Message(json.dumps(item))
        return _Message(str(item))

    def user_prompt(self, i: int = -1) -> str:
        return str(self.calls[i]["messages"][0]["content"])


@pytest.fixture
def fake_anthropic(monkeypatch: pytest.MonkeyPatch, settings_env: Callable[..., None]) -> FakeAnthropic:
    from app.ai import providers

    fake = FakeAnthropic()
    monkeypatch.setattr(providers, "anthropic_client_factory", fake.factory)
    settings_env(ANTHROPIC_API_KEY="test-dummy-anthropic-key", AI_PROVIDER="anthropic")
    return fake


class HttpRecorder:
    def __init__(self) -> None:
        self.responses: list[Any] = []
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        item = self.responses[min(len(self.requests) - 1, len(self.responses) - 1)]
        if isinstance(item, BaseException):
            raise item
        status, body = item
        return (
            httpx.Response(status, text=body) if isinstance(body, str) else httpx.Response(status, json=body)
        )


@pytest.fixture
def http_ai() -> HttpRecorder:
    from app.ai import providers

    rec = HttpRecorder()
    providers.set_http_transport(httpx.MockTransport(rec))
    return rec


# --------------------------------------------------------------------------- accounts and data helpers

GENERIC_HEADER = ["provider", "account_id", "account_name", "service", "resource_id", "region", "usage_date",
                  "usage_quantity", "unit", "currency", "cost", "discount", "tax", "charge_type", "tags"]  # fmt: skip


def generic_csv(rows: list[dict[str, Any]]) -> bytes:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=GENERIC_HEADER, lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow({k: r.get(k, "") for k in GENERIC_HEADER})
    return buf.getvalue().encode("utf-8")


def row(
    day: date | str, cost: str, service: str = "Amazon EC2", currency: str = "GBP", **extra: Any
) -> dict[str, Any]:
    return {"provider": "aws", "account_id": "111111111111", "service": service, "usage_date": str(day),
            "currency": currency, "cost": cost, **extra}  # fmt: skip


def daily_rows(
    start: date, values: list[float | str], service: str = "Amazon EC2", currency: str = "GBP", **extra: Any
) -> list[dict[str, Any]]:
    return [row(start + timedelta(days=i), str(v), service, currency, **extra) for i, v in enumerate(values)]


class Account:
    def __init__(self, client: TestClient, email: str, token: str, workspace_id: str, user_id: str) -> None:
        self.client = client
        self.email = email
        self.token = token
        self.workspace_id = workspace_id
        self.user_id = user_id

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def url(self, path: str) -> str:
        return f"/api/workspaces/{self.workspace_id}{path}"

    def get(self, path: str, **kw: Any) -> Any:
        return self.client.get(self.url(path), headers=self.headers, **kw)

    def post(self, path: str, **kw: Any) -> Any:
        return self.client.post(self.url(path), headers=self.headers, **kw)

    def put(self, path: str, **kw: Any) -> Any:
        return self.client.put(self.url(path), headers=self.headers, **kw)

    def patch(self, path: str, **kw: Any) -> Any:
        return self.client.patch(self.url(path), headers=self.headers, **kw)

    def delete(self, path: str, **kw: Any) -> Any:
        return self.client.request("DELETE", self.url(path), headers=self.headers, **kw)

    def upload(
        self, content: bytes, filename: str = "billing.csv", expect: int = 202, **options: str
    ) -> dict[str, Any]:
        r = self.post("/imports", files={"file": (filename, content, "text/csv")}, data=options)
        assert r.status_code == expect, r.text
        return dict(r.json())

    def import_rows(self, rows: list[dict[str, Any]], **options: str) -> dict[str, Any]:
        data = self.upload(generic_csv(rows), filename=f"rows-{uuid.uuid4().hex[:6]}.csv", **options)
        assert data["status"] in ("completed", "completed_with_errors"), data
        return data


STRONG_PASSWORD = "Correct-Horse-42"


@pytest.fixture
def make_account(client: TestClient) -> Callable[..., Account]:
    def factory(email: str | None = None, password: str = STRONG_PASSWORD) -> Account:
        email = email or f"user-{uuid.uuid4().hex[:8]}@example.com"
        response = client.post(
            "/api/auth/register", json={"email": email, "password": password, "full_name": "Test User"}
        )
        assert response.status_code == 201, response.text
        token = response.json()["access_token"]
        me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).json()
        return Account(client, email, token, str(me["workspaces"][0]["id"]), str(me["user"]["id"]))

    return factory


@pytest.fixture
def account(make_account: Callable[..., Account]) -> Account:
    return make_account()


def add_member(owner: Account, member: Account, role: str) -> str:
    response = owner.post("/members", json={"email": member.email, "role": role})
    assert response.status_code == 201, response.text
    return str(next(m["id"] for m in response.json() if m["email"] == member.email))


def as_member(owner: Account, member: Account) -> Account:
    return Account(member.client, member.email, member.token, owner.workspace_id, member.user_id)
