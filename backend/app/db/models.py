from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


def utcnow() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class LedgerOrder(Base):
    """Internal order ledger record."""

    __tablename__ = "ledger_orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    merchant_id: Mapped[str] = mapped_column(String(64), index=True)
    customer_ref: Mapped[str] = mapped_column(String(128))
    gross_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), default="INR")
    payment_method: Mapped[str] = mapped_column(String(32))  # UPI, CARD, COD, NETBANKING
    status: Mapped[str] = mapped_column(String(32), default="CAPTURED")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class SettlementRecord(Base):
    """Gateway settlement record linked to an order."""

    __tablename__ = "settlement_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    settlement_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    order_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("ledger_orders.order_id"), index=True
    )
    gateway_txn_id: Mapped[str] = mapped_column(String(64), index=True)
    utr_number: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    expected_gross: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    mdr_rate: Mapped[Decimal] = mapped_column(Numeric(6, 4), default=Decimal("0.0200"))
    gst_rate: Mapped[Decimal] = mapped_column(Numeric(6, 4), default=Decimal("0.1800"))
    expected_net: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    settled_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    refunded_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), default=Decimal("0.00")
    )
    status: Mapped[str] = mapped_column(String(32), default="SETTLED")
    settled_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class BankTransaction(Base):
    """Bank statement credit/debit entry."""

    __tablename__ = "bank_transactions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    bank_txn_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    utr_number: Mapped[str] = mapped_column(String(64), index=True)
    credit_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), default="INR")
    value_date: Mapped[str] = mapped_column(String(32))
    narration: Mapped[str] = mapped_column(Text)
    matched_order_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class ReconciliationRun(Base):
    """Stateful LangGraph reconciliation run persisted for HITL & auditability."""

    __tablename__ = "reconciliation_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    source_type: Mapped[str] = mapped_column(String(32))  # pdf, webhook, email
    raw_input: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(
        String(32), default="PENDING", index=True
    )  # PENDING, RUNNING, AWAITING_APPROVAL, EXECUTED, REJECTED, NEEDS_MANUAL_REVIEW, FAILED
    current_node: Mapped[str] = mapped_column(String(32), default="INGEST")
    extracted_event: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    sql_evidence: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    gateway_evidence: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    math_result: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    resolution_plan: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    node_history: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class LedgerAdjustment(Base):
    """Compensating double-entry ledger adjustment committed upon HITL approval."""

    __tablename__ = "ledger_adjustments"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_ledger_adjustment_idempotency"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    adjustment_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    run_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("reconciliation_runs.run_id"), index=True
    )
    order_id: Mapped[str] = mapped_column(String(64), index=True)
    adjustment_type: Mapped[str] = mapped_column(String(64))
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), default="INR")
    debit_account: Mapped[str] = mapped_column(String(64))
    credit_account: Mapped[str] = mapped_column(String(64))
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    notes: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class AuditLog(Base):
    """Immutable audit log for compliance and observability."""

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(64), index=True)
    action: Mapped[str] = mapped_column(String(64), index=True)
    actor: Mapped[str] = mapped_column(String(64), default="system")
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class IdempotencyRecord(Base):
    """Idempotency key store to prevent duplicate /ingest and /approve mutations."""

    __tablename__ = "idempotency_records"
    __table_args__ = (
        UniqueConstraint("endpoint", "idempotency_key", name="uq_endpoint_idempotency"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    endpoint: Mapped[str] = mapped_column(String(64), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    response_payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    status_code: Mapped[int] = mapped_column(Integer, default=200)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
