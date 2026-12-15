"""Authentication, workspace isolation (IDOR), roles, encryption, redaction, headers, limits and exports."""

from __future__ import annotations

import csv
import io
import logging
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.db import get_engine
from app.routers.reports import csv_safe
from app.services import crypto
from app.services.redaction import redact_text
from tests.conftest import STRONG_PASSWORD, Account, add_member, as_member, generic_csv, row

AWS = {
    "access_key_id": "AKIAIOSFODNN7EXAMPLE",
    "secret_access_key": "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
}


def test_register_login_refresh_logout(client: TestClient) -> None:
    r = client.post(
        "/api/auth/register",
        json={"email": "ann@example.com", "password": STRONG_PASSWORD, "full_name": "Ann"},
    )
    assert r.status_code == 201
    assert (
        client.post(
            "/api/auth/register", json={"email": "ANN@example.com", "password": STRONG_PASSWORD}
        ).status_code
        == 409
    )
    assert (
        client.post("/api/auth/register", json={"email": "b@example.com", "password": "short"}).status_code
        == 422
    )
    assert (
        client.post(
            "/api/auth/login", json={"email": "ann@example.com", "password": "Wrong-Password-1"}
        ).status_code
        == 401
    )
    login = client.post("/api/auth/login", json={"email": "ann@example.com", "password": STRONG_PASSWORD})
    assert login.status_code == 200
    assert "cc_refresh" in login.cookies or "cc_refresh" in client.cookies
    assert client.post("/api/auth/refresh").status_code in (401, 403)  # CSRF header required
    refreshed = client.post("/api/auth/refresh", headers={"X-CC-Client": "web"})
    assert refreshed.status_code == 200
    token = refreshed.json()["access_token"]
    logout = client.post(
        "/api/auth/logout", headers={"X-CC-Client": "web", "Authorization": f"Bearer {token}"}
    )
    assert logout.status_code == 204
    assert client.post("/api/auth/refresh", headers={"X-CC-Client": "web"}).status_code == 401


def test_requests_without_token_are_rejected(client: TestClient) -> None:
    assert client.get("/api/workspaces").status_code == 401
    assert client.get("/api/workspaces", headers={"Authorization": "Bearer not-a-jwt"}).status_code == 401


def test_workspaces_are_isolated(make_account: Callable[..., Account]) -> None:
    alice, mallory = make_account(), make_account()
    imp = alice.import_rows([row("2026-11-01", "5")])
    acc = alice.post(
        "/cloud-accounts",
        json={"provider": "aws", "name": "Prod", "connection_type": "api", "credentials": AWS},
    ).json()
    budget = alice.post("/budgets", json={"name": "B", "currency": "GBP", "amount": "1"}).json()
    alert_id = alice.get("/alerts").json()["items"][0]["id"]
    analysis = alice.post("/ai/analyses", json={"task": "summary", "use_ai": False}).json()

    # Mallory uses Alice's workspace ID: not a member, so nothing is visible (404, never 403, so IDs do not leak).
    intruder = Account(mallory.client, mallory.email, mallory.token, alice.workspace_id, mallory.user_id)
    for path in (
        "/costs/summary",
        "/imports",
        "/cloud-accounts",
        "/budgets",
        "/alerts",
        "/ai/analyses",
        "/reports/records.csv",
        "/members",
    ):
        assert intruder.get(path).status_code == 404, path

    # Mallory uses her own workspace with Alice's object IDs.
    for path in (f"/imports/{imp['id']}", f"/imports/{imp['id']}/original", f"/cloud-accounts/{acc['id']}",
                 f"/budgets/{budget['id']}", f"/ai/analyses/{analysis['id']}", f"/reports/analyses/{analysis['id']}.md"):  # fmt: skip
        assert mallory.get(path).status_code == 404, path
    assert mallory.delete(f"/imports/{imp['id']}").status_code == 404
    assert mallory.delete(f"/budgets/{budget['id']}").status_code == 404
    assert mallory.post(f"/alerts/{alert_id}/acknowledge").status_code == 404
    assert mallory.post(f"/cloud-accounts/{acc['id']}/verify").status_code == 404
    assert (
        mallory.post(
            f"/cloud-accounts/{acc['id']}/sync", json={"start": "2026-11-01", "end": "2026-11-02"}
        ).status_code
        == 404
    )
    assert (
        mallory.put(f"/cloud-accounts/{acc['id']}/credentials", json={"credentials": AWS}).status_code == 404
    )
    # Mallory's own workspace sees none of Alice's data.
    assert mallory.get("/costs/summary").json().get("empty") is True
    assert (
        mallory.upload(generic_csv([row("2026-11-01", "5")]))["status"] == "completed"
    )  # same file bytes, other workspace
    assert alice.get("/costs/summary").json()["net"] == "5"


def test_roles(make_account: Callable[..., Account]) -> None:
    owner, viewer, member = make_account(), make_account(), make_account()
    add_member(owner, viewer, "viewer")
    add_member(owner, member, "member")
    v, m = as_member(owner, viewer), as_member(owner, member)
    imp = owner.import_rows([row("2026-11-01", "5")])

    # Viewers read dashboards but cannot import, export raw data, change budgets or run analyses.
    assert v.get("/costs/summary").status_code == 200 and v.get("/imports").status_code == 200
    assert (
        v.post(
            "/imports", files={"file": ("a.csv", generic_csv([row("2026-11-02", "1")]), "text/csv")}
        ).status_code
        == 403
    )
    assert v.post("/budgets", json={"name": "B", "currency": "GBP", "amount": "1"}).status_code == 403
    assert v.post("/ai/analyses", json={"task": "summary", "use_ai": False}).status_code == 403
    assert v.get("/reports/records.csv").status_code == 403
    assert v.get(f"/imports/{imp['id']}/original").status_code == 403
    # Members import and budget, but cannot manage accounts, credentials, people or delete imports.
    assert m.import_rows([row("2026-11-03", "1")])["status"] == "completed"
    assert m.post("/budgets", json={"name": "B", "currency": "GBP", "amount": "1"}).status_code == 201
    assert m.post("/cloud-accounts", json={"provider": "aws", "name": "x"}).status_code == 403
    assert m.delete(f"/imports/{imp['id']}").status_code == 403
    assert m.post("/members", json={"email": "x@example.com"}).status_code == 403
    assert m.get("/audit").status_code == 403
    assert m.patch("", json={"ai_enabled": False}).status_code == 403
    # The last owner cannot leave or be demoted.
    own = next(x for x in owner.get("/members").json() if x["role"] == "owner")
    assert owner.patch(f"/members/{own['id']}", json={"role": "member"}).status_code == 409
    assert owner.delete(f"/members/{own['id']}").status_code == 409


def test_crypto_round_trip_tamper_and_rotation(settings_env: Any) -> None:
    token = crypto.encrypt("hunter2-secret")
    assert token.startswith(crypto.PREFIX) and "hunter2" not in token
    assert crypto.decrypt(token) == "hunter2-secret"
    assert crypto.decrypt(token[:-4] + "AAAA") is None
    assert crypto.encrypt("same") != crypto.encrypt("same")
    settings_env(SECRETS_ENCRYPTION_KEY="first-key-0123456789abcdef0123456789")
    old = crypto.encrypt("value-1")
    settings_env(
        SECRETS_ENCRYPTION_KEY="second-key-0123456789abcdef012345678,first-key-0123456789abcdef0123456789"
    )
    assert crypto.decrypt(old) == "value-1"
    settings_env(SECRETS_ENCRYPTION_KEY="third-key-only-0123456789abcdef01234")
    assert crypto.decrypt(old) is None


def test_credentials_after_key_loss_must_be_re_entered(account: Account, settings_env: Any) -> None:
    acc = account.post(
        "/cloud-accounts", json={"provider": "aws", "name": "P", "connection_type": "api", "credentials": AWS}
    ).json()
    settings_env(SECRETS_ENCRYPTION_KEY="a-completely-different-key-0123456789")
    v = account.post(f"/cloud-accounts/{acc['id']}/verify").json()
    assert v["ok"] is False and "Enter them again" in v["message"]


def test_credentials_never_in_database_plaintext_audit_or_logs(account: Account, caplog: Any) -> None:
    caplog.set_level(logging.DEBUG)
    acc = account.post(
        "/cloud-accounts", json={"provider": "aws", "name": "P", "connection_type": "api", "credentials": AWS}
    ).json()
    account.put(f"/cloud-accounts/{acc['id']}/credentials", json={"credentials": AWS})
    with get_engine().connect() as conn:
        dump = str(conn.execute(text("SELECT * FROM cloud_accounts")).all()) + str(
            conn.execute(text("SELECT * FROM audit_events")).all()
        )
    assert AWS["secret_access_key"] not in dump
    assert AWS["secret_access_key"] not in caplog.text
    events = account.get("/audit").json()
    assert "cloud_account.created" in str(events) and AWS["secret_access_key"] not in str(events)
    assert account.delete(f"/cloud-accounts/{acc['id']}/credentials").status_code == 200
    detail = account.get(f"/cloud-accounts/{acc['id']}").json()
    assert detail["credentials_configured"] is False


def test_redaction_of_common_secret_formats() -> None:
    for secret in ("sk-ant-api03-abcdefghijklmnopqrstuvwxyz0123456789", "AKIAIOSFODNN7EXAMPLE",
                   "AIzaSyA1234567890abcdefghijklmnopqrstuv", "-----BEGIN PRIVATE KEY-----\nMIIabc\n-----END PRIVATE KEY-----"):  # fmt: skip
        assert secret not in redact_text(f"value {secret} end")
    assert "s3cr3t" not in redact_text("client_secret=s3cr3t-value")


def test_security_headers_and_health(client: TestClient) -> None:
    r = client.get("/api/health")
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY"
    assert (
        "default-src 'self'" in r.headers["content-security-policy"]
        and r.headers["cache-control"] == "no-store"
    )
    ready = client.get("/api/health/ready")
    assert ready.status_code == 200 and ready.json()["checks"]["database"] == "ok"
    assert ready.json()["checks"]["migration"] == "0001"


def test_oversized_json_bodies_are_refused_early(account: Account) -> None:
    r = account.client.post(
        account.url("/budgets"), headers={**account.headers, "Content-Type": "application/json"},
        content=b'{"name": "' + b"a" * 400_000 + b'"}',
    )  # fmt: skip
    assert r.status_code == 413


def test_import_rate_limit(account: Account, settings_env: Any) -> None:
    settings_env(IMPORTS_PER_HOUR_PER_WORKSPACE="2")
    account.import_rows([row("2026-11-01", "1")])
    account.import_rows([row("2026-11-02", "1")])
    r = account.post("/imports", files={"file": ("c.csv", generic_csv([row("2026-11-03", "1")]), "text/csv")})
    assert r.status_code == 429


def test_cloud_account_and_budget_limits(account: Account, settings_env: Any) -> None:
    settings_env(MAX_CLOUD_ACCOUNTS_PER_WORKSPACE="1", MAX_BUDGETS_PER_WORKSPACE="1")
    assert account.post("/cloud-accounts", json={"provider": "aws", "name": "1"}).status_code == 201
    assert account.post("/cloud-accounts", json={"provider": "aws", "name": "2"}).status_code == 409
    assert account.post("/budgets", json={"name": "1", "currency": "GBP", "amount": "1"}).status_code == 201
    assert account.post("/budgets", json={"name": "2", "currency": "GBP", "amount": "1"}).status_code == 409


# --------------------------------------------------------------------------- exports


def test_csv_injection_is_neutralised() -> None:
    assert csv_safe('=HYPERLINK("http://x")') == '\'=HYPERLINK("http://x")'
    assert csv_safe("+cmd") == "'+cmd" and csv_safe("@SUM(A1)") == "'@SUM(A1)" and csv_safe("\tx") == "'\tx"
    assert csv_safe("-12.50") == "-12.50" and csv_safe("-") == "'-" and csv_safe("Amazon EC2") == "Amazon EC2"


def test_record_export_escapes_imported_formulas(account: Account) -> None:
    account.import_rows(
        [row("2026-11-01", "-2.5", service="=cmd|' /C calc'!A0", resource_id="@evil", charge_type="refund")]
    )
    r = account.get("/reports/records.csv")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(r.text)))
    assert rows[0]["service"].startswith("'=") and rows[0]["resource_id"] == "'@evil"
    assert rows[0]["cost"] == "-2.5" and rows[0]["net"] == "-2.5"


def test_reports(account: Account) -> None:
    account.import_rows(
        [
            row("2026-11-01", "5", service="A"),
            row("2026-11-02", "3", service="B"),
            row("2026-10-02", "1", service="A"),
        ]
    )
    b = account.get("/reports/breakdown.csv", params={"dimension": "service"}).text.splitlines()
    assert b[0].startswith("service,currency,net") and b[-1].startswith("TOTAL,GBP,9")
    m = account.get("/reports/monthly.csv").text.splitlines()
    assert m[1:] == ["2026-10,A,GBP,1,0,0,1,1", "2026-11,A,GBP,5,0,0,5,1", "2026-11,B,GBP,3,0,0,3,1"]
    md = account.get("/reports/summary.md", params={"start": "2026-11-01", "end": "2026-11-30"}).text
    assert "**Net cost** | **8**" in md and "never converted" in md


def test_markdown_report_escapes_imported_text(account: Account) -> None:
    account.import_rows([row("2026-11-01", "5", service="<script>alert(1)</script>|x")])
    md = account.get("/reports/summary.md").text
    assert "<script>" not in md and "\\<script\\>" in md


def test_production_refuses_to_start_without_its_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    from pydantic import ValidationError

    from app.config import Settings

    for var in ("DATABASE_URL", "JWT_SECRET_KEY", "SECRETS_ENCRYPTION_KEY", "APP_ENV"):
        monkeypatch.delenv(var, raising=False)
    good = {
        "app_env": "production",
        "database_url": "postgresql://u:p@db.example.com:5432/cloudcost?sslmode=require",
        "jwt_secret_key": "x" * 40,
        "secrets_encryption_key": "y" * 40,
    }
    assert Settings(_env_file=None, **good).database_url.startswith("postgresql+psycopg://")
    for key, value, message in (
        ("database_url", None, "DATABASE_URL"),
        ("jwt_secret_key", "short", "JWT_SECRET_KEY"),
        ("secrets_encryption_key", "", "SECRETS_ENCRYPTION_KEY"),
    ):
        kwargs = {k: v for k, v in good.items() if not (k == key and value is None)}
        if value is not None:
            kwargs[key] = value
        with pytest.raises(ValidationError, match=message):
            Settings(_env_file=None, **kwargs)


def test_db_schema_keeps_cloudcost_tables_apart_in_a_shared_database() -> None:
    """DB_SCHEMA lets CloudCost share one PostgreSQL database with another app (e.g. one free Render database)."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    from pydantic import ValidationError
    from sqlalchemy import create_engine, text

    from app.config import Settings

    for bad in ("Public;drop", "pg_catalog", "a-b", "1abc"):
        with pytest.raises(ValidationError, match="DB_SCHEMA"):
            Settings(_env_file=None, db_schema=bad)
    assert Settings(_env_file=None, db_schema="  ").db_schema is None

    schema = "cc_schema_check"
    url = os.environ["DATABASE_URL"]
    admin = create_engine(url)
    with admin.begin() as conn:
        conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
    try:
        env = {**os.environ, "DB_SCHEMA": schema}
        backend = Path(__file__).resolve().parents[1]
        done = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
        )
        assert done.returncode == 0, done.stderr[-2000:]
        with admin.connect() as conn:
            tables = set(
                conn.scalars(
                    text("SELECT table_name FROM information_schema.tables WHERE table_schema = :s"),
                    {"s": schema},
                )
            )
            # The same table names already exist in the default schema (the test database): no clash.
            assert {"alembic_version", "users", "workspaces", "cost_records"} <= tables
            assert (
                conn.scalar(text("SELECT count(*) FROM information_schema.tables WHERE table_name = 'users'"))
                == 2
            )
        settings = Settings(_env_file=None, database_url=url, db_schema=schema)
        engine = create_engine(settings.database_url, connect_args=settings.db_connect_args())
        with engine.connect() as conn:
            assert conn.scalar(text("SELECT current_schema()")) == schema
            assert conn.scalar(text("SELECT version_num FROM alembic_version"))
            assert conn.scalar(text("SELECT count(*) FROM users")) == 0
        engine.dispose()
    finally:
        with admin.begin() as conn:
            conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
        admin.dispose()
