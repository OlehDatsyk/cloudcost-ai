"""SQLAlchemy ORM models.

Every tenant-owned row carries ``workspace_id`` (ON DELETE CASCADE). Isolation is enforced by filtering on it in
every query; deleting a workspace removes all its data.

Money is stored as NUMERIC (exact decimals) together with its ISO 4217 currency code. Amounts in different
currencies are never added together anywhere in the application, and no exchange rates are stored or invented.
"""

from __future__ import annotations

import enum
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base

MONEY = Numeric(24, 10)
QUANTITY = Numeric(30, 10)


def utcnow() -> datetime:
    return datetime.now(UTC)


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


def _created() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


def _updated() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


def _ws_fk() -> Mapped[uuid.UUID]:
    return mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )


def _user_fk() -> Any:
    return mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )


class Role(enum.StrEnum):
    VIEWER = "viewer"
    MEMBER = "member"
    ADMIN = "admin"
    OWNER = "owner"


ROLE_RANK: dict[Role, int] = {Role.VIEWER: 0, Role.MEMBER: 1, Role.ADMIN: 2, Role.OWNER: 3}


# --------------------------------------------------------------------------- accounts


class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = _uuid_pk()
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(200), nullable=False)
    full_name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    token_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_workspace_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created()

    __table_args__ = (Index("uq_users_email_lower", text("lower(email)"), unique=True),)


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    family_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    user_agent: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    ip_address: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    created_at: Mapped[datetime] = _created()


class Workspace(Base):
    __tablename__ = "workspaces"
    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    # Per-workspace switch: AI features send aggregated billing figures to the configured AI provider.
    ai_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # Anomaly sensitivity: changes smaller than this absolute amount (in the series' own currency) are ignored.
    anomaly_min_amount: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("10"), nullable=False)
    created_by: Mapped[uuid.UUID | None] = _user_fk()
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = _updated()


class Membership(Base):
    __tablename__ = "memberships"
    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = _ws_fk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    created_at: Mapped[datetime] = _created()

    __table_args__ = (UniqueConstraint("workspace_id", "user_id", name="uq_membership"),)


class AuditEvent(Base):
    __tablename__ = "audit_events"
    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True, index=True
    )
    user_id: Mapped[uuid.UUID | None] = _user_fk()
    action: Mapped[str] = mapped_column(String(80), nullable=False)
    target_type: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    target_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    ip_address: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class UsageCounter(Base):
    """Per-workspace daily counters (AI requests) for quotas."""

    __tablename__ = "usage_counters"
    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = _ws_fk()
    day: Mapped[str] = mapped_column(String(10), nullable=False)
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    __table_args__ = (UniqueConstraint("workspace_id", "day", "kind", name="uq_usage_counter"),)


# --------------------------------------------------------------------------- cloud accounts and imports


class CloudAccount(Base):
    """A cloud billing source. ``status`` is "manual" (CSV only), "not_connected" (API credentials missing),
    "connected" (credentials verified by a read-only call) or "error". Credentials are encrypted at rest and
    never returned by the API."""

    __tablename__ = "cloud_accounts"
    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = _ws_fk()
    provider: Mapped[str] = mapped_column(String(10), nullable=False)  # aws | azure | gcp
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    # Billing account / subscription / project id as the user entered it (not secret).
    external_id: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    connection_type: Mapped[str] = mapped_column(String(10), default="manual", nullable=False)  # manual | api
    status: Mapped[str] = mapped_column(String(20), default="manual", nullable=False)
    # Non-secret provider settings (e.g. BigQuery export table, Azure subscription id).
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    credentials_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    credentials_hint: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    credentials_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[uuid.UUID | None] = _user_fk()
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = _updated()


class BillingImport(Base):
    """One CSV upload or one provider API sync. Counts and errors describe exactly what happened to each row."""

    __tablename__ = "billing_imports"
    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = _ws_fk()
    cloud_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("cloud_accounts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    source: Mapped[str] = mapped_column(String(10), nullable=False)  # csv | api
    provider: Mapped[str] = mapped_column(String(10), default="", nullable=False)
    detected_format: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    filename: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), default="", nullable=False, index=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    options: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    # pending | processing | completed | completed_with_errors | failed
    status: Mapped[str] = mapped_column(String(30), default="pending", nullable=False)
    rows_total: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rows_imported: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rows_duplicate: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rows_rejected: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rows_skipped: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    errors: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, nullable=False)
    warnings: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    # {"GBP": {"cost": "...", "discount": "...", "tax": "...", "net": "..."}} for imported rows
    totals: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date | None] = mapped_column(Date)
    error_message: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[uuid.UUID | None] = _user_fk()
    created_at: Mapped[datetime] = _created()
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (Index("ix_billing_imports_ws_created", "workspace_id", "created_at"),)


class ImportFile(Base):
    """The original uploaded bytes (gzip-compressed), kept unchanged so every import can be audited."""

    __tablename__ = "import_files"
    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = _ws_fk()
    import_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("billing_imports.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    content_gzip: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[datetime] = _created()


class CostRecord(Base):
    """One normalised billing line.

    ``cost`` is the charge as billed by the provider before credits (negative for refunds), ``discount`` the
    credits/discounts applied to it (normally <= 0) and ``tax`` the tax where the provider supplies it.
    Net cost = cost + discount + tax. ``usage_date`` is the UTC calendar date the usage started.
    """

    __tablename__ = "cost_records"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    import_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("billing_imports.id", ondelete="CASCADE"), nullable=False, index=True
    )
    provider: Mapped[str] = mapped_column(String(10), nullable=False)
    account_id: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    account_name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    service: Mapped[str] = mapped_column(String(200), nullable=False)
    resource_id: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    region: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    usage_date: Mapped[date] = mapped_column(Date, nullable=False)
    usage_quantity: Mapped[Decimal | None] = mapped_column(QUANTITY, nullable=True)
    unit: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    cost: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    discount: Mapped[Decimal] = mapped_column(MONEY, default=Decimal(0), nullable=False)
    tax: Mapped[Decimal] = mapped_column(MONEY, default=Decimal(0), nullable=False)
    # usage | tax | credit | refund | discount | fee | purchase | adjustment | other
    charge_type: Mapped[str] = mapped_column(String(20), default="usage", nullable=False)
    tags: Mapped[dict[str, str]] = mapped_column(JSONB, default=dict, nullable=False)
    source_line: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    dedupe_key: Mapped[str] = mapped_column(String(64), nullable=False)

    __table_args__ = (
        UniqueConstraint("workspace_id", "dedupe_key", name="uq_cost_record_dedupe"),
        Index("ix_cost_records_ws_currency_date", "workspace_id", "currency", "usage_date"),
        Index("ix_cost_records_ws_service_date", "workspace_id", "service", "usage_date"),
    )


# --------------------------------------------------------------------------- budgets and alerts


class Budget(Base):
    """A monthly budget in one explicit currency, for the whole workspace or one provider/service/account."""

    __tablename__ = "budgets"
    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = _ws_fk()
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    scope_type: Mapped[str] = mapped_column(String(20), default="total", nullable=False)
    scope_value: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    thresholds: Mapped[list[int]] = mapped_column(JSONB, default=lambda: [50, 80, 100], nullable=False)
    alert_on_forecast: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_by: Mapped[uuid.UUID | None] = _user_fk()
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = _updated()


class CostAlert(Base):
    """An alert with the data and the calculation behind it (``explanation`` and ``data``)."""

    __tablename__ = "cost_alerts"
    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = _ws_fk()
    budget_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("budgets.id", ondelete="CASCADE"), nullable=True, index=True
    )
    kind: Mapped[str] = mapped_column(
        String(30), nullable=False
    )  # budget_threshold | budget_forecast | anomaly
    period: Mapped[str] = mapped_column(String(10), default="", nullable=False)  # 2026-11 or 2026-11-23
    severity: Mapped[str] = mapped_column(String(10), default="medium", nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    explanation: Mapped[str] = mapped_column(Text, default="", nullable=False)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    dedupe_key: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(15), default="open", nullable=False)  # open | acknowledged
    acknowledged_by: Mapped[uuid.UUID | None] = _user_fk()
    created_at: Mapped[datetime] = _created()

    __table_args__ = (UniqueConstraint("workspace_id", "dedupe_key", name="uq_cost_alert_dedupe"),)


# --------------------------------------------------------------------------- AI


class AIAnalysis(Base):
    """A stored AI (or rule-based) analysis with the evidence it was given and the validated output."""

    __tablename__ = "ai_analyses"
    id: Mapped[uuid.UUID] = _uuid_pk()
    workspace_id: Mapped[uuid.UUID] = _ws_fk()
    task: Mapped[str] = mapped_column(String(40), nullable=False)
    title: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    output: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    source: Mapped[str] = mapped_column(String(10), default="rules", nullable=False)  # ai | rules
    provider: Mapped[str] = mapped_column(String(20), default="", nullable=False)
    model: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    input_chars: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    validation: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    created_by: Mapped[uuid.UUID | None] = _user_fk()
    created_at: Mapped[datetime] = _created()

    __table_args__ = (Index("ix_ai_analyses_ws_created", "workspace_id", "created_at"),)
