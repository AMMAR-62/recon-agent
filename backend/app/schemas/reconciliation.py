from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field


class DiscrepancyEvent(BaseModel):
    """Normalized discrepancy extracted from unstructured PDF, webhook, or alert text."""

    order_id: str = Field(..., description="Internal order ID, e.g. ORD-2026-8841")
    gateway_txn_id: str | None = Field(default=None, description="Payment gateway transaction ID")
    utr_number: str | None = Field(default=None, description="Bank UTR reference number")
    reported_amount: Decimal | None = Field(
        default=None, description="Settled or credited amount reported in the input"
    )
    currency: str = Field(default="INR")
    discrepancy_hint: str = Field(
        ...,
        description="Category hint: MDR_GST_OVERCHARGE, PARTIAL_REFUND_DRIFT, BANK_CUTOFF_UTR_MISMATCH, COD_REMITTANCE_NETTING, CHARGEBACK_HOLD, OTHER",
    )
    source_summary: str = Field(..., description="Concise summary of the raw alert/payload")
    confidence: float = Field(default=0.95, ge=0.0, le=1.0)


class MathAuditResult(BaseModel):
    """Deterministic Python Decimal calculation output."""

    order_id: str
    gross_amount: str
    refunded_amount: str
    mdr_rate: str
    gst_rate: str
    mdr_fee: str
    gst_on_mdr: str
    total_fee: str
    expected_net: str
    actual_settled: str
    bank_credited: str | None = None
    variance_amount: str  # expected_net - actual_settled (positive = shortfall, negative = excess)
    is_balanced: bool
    formula_breakdown: str


class LedgerEntryProposal(BaseModel):
    """Proposed compensating double-entry ledger adjustment."""

    adjustment_type: str
    amount: str
    currency: str = "INR"
    debit_account: str
    credit_account: str
    notes: str


class ResolutionPlan(BaseModel):
    """Structured resolution plan produced before HITL pause."""

    root_cause_code: Literal[
        "MDR_GST_OVERCHARGE",
        "PARTIAL_REFUND_DRIFT",
        "BANK_CUTOFF_UTR_MISMATCH",
        "COD_REMITTANCE_NETTING",
        "CHARGEBACK_HOLD",
        "NO_VARIANCE",
        "NEEDS_MANUAL_INVESTIGATION",
    ]
    root_cause_summary: str
    monetary_variance: str
    currency: str = "INR"
    confidence_score: float = Field(ge=0.0, le=1.0)
    requires_hitl: bool = True
    evidence_trace: dict[str, Any]
    proposed_adjustment: LedgerEntryProposal | None = None


class IngestRequest(BaseModel):
    """API request payload for starting a reconciliation run."""

    source_type: Literal["webhook", "email", "pdf_text"] = "webhook"
    raw_input: str = Field(..., min_length=5)
    idempotency_key: str | None = None


class ApprovalRequest(BaseModel):
    """API request payload for approving or rejecting a paused run."""

    actor: str = Field(default="ops-lead@reconagent.dev")
    notes: str = Field(default="Verified against gateway & bank evidence.")
    idempotency_key: str | None = None


class RunResponse(BaseModel):
    """Serialized reconciliation run returned to the UI and API clients."""

    run_id: str
    idempotency_key: str
    source_type: str
    status: str
    current_node: str
    extracted_event: dict[str, Any] | None = None
    sql_evidence: dict[str, Any] | None = None
    gateway_evidence: dict[str, Any] | None = None
    math_result: dict[str, Any] | None = None
    resolution_plan: dict[str, Any] | None = None
    node_history: list[dict[str, Any]] = Field(default_factory=list)
    error_message: str | None = None
    created_at: str
    updated_at: str
