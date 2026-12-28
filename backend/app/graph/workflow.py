from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Literal, TypedDict
import uuid

import httpx
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.db.models import (
    AuditLog,
    BankTransaction,
    LedgerAdjustment,
    LedgerOrder,
    ReconciliationRun,
    SettlementRecord,
)
from app.schemas.reconciliation import LedgerEntryProposal, ResolutionPlan
from app.services.gateway_client import GatewayClient, GatewayExhaustedError
from app.services.llm_adapter import extract_discrepancy_event
from app.services.reconciliation_math import compute_reconciliation_math
from app.services.redis_client import cache_run_checkpoint

logger = get_logger(__name__)


class ReconState(TypedDict, total=False):
    run_id: str
    idempotency_key: str
    source_type: str
    raw_input: str
    simulate_flaky: bool
    status: str
    current_node: str
    extracted_event: dict[str, Any] | None
    sql_evidence: dict[str, Any] | None
    gateway_evidence: dict[str, Any] | None
    math_result: dict[str, Any] | None
    resolution_plan: dict[str, Any] | None
    node_history: list[dict[str, Any]]
    error_message: str | None
    approval_actor: str | None
    approval_notes: str | None
    approval_idempotency_key: str | None


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _append_history(
    history: list[dict[str, Any]] | None, node: str, status: str, detail: str
) -> list[dict[str, Any]]:
    items = list(history or [])
    items.append(
        {
            "node": node,
            "status": status,
            "detail": detail,
            "timestamp": _now_iso(),
        }
    )
    return items


def build_reconciliation_graph(
    db: AsyncSession,
    gateway_transport: httpx.AsyncBaseTransport | None = None,
    checkpointer: MemorySaver | None = None,
):
    """Build and compile the stateful LangGraph reconciliation workflow with HITL pause."""
    gw_client = GatewayClient(transport=gateway_transport)

    async def ingest_extract(state: ReconState) -> ReconState:
        event = await extract_discrepancy_event(state["raw_input"])
        event_dict = event.model_dump(mode="json")
        history = _append_history(
            state.get("node_history"),
            "INGEST",
            "COMPLETED",
            f"Extracted order {event.order_id} ({event.discrepancy_hint})",
        )
        return {
            **state,
            "current_node": "INGEST",
            "status": "RUNNING",
            "extracted_event": event_dict,
            "node_history": history,
        }

    async def sql_check(state: ReconState) -> ReconState:
        event = state.get("extracted_event") or {}
        order_id = str(event.get("order_id", ""))

        order = await db.scalar(select(LedgerOrder).where(LedgerOrder.order_id == order_id))
        settlement = await db.scalar(
            select(SettlementRecord).where(SettlementRecord.order_id == order_id)
        )
        bank_txn = await db.scalar(
            select(BankTransaction).where(BankTransaction.matched_order_id == order_id)
        )

        sql_evidence = {
            "order": {
                "order_id": order.order_id,
                "merchant_id": order.merchant_id,
                "gross_amount": str(order.gross_amount),
                "currency": order.currency,
                "payment_method": order.payment_method,
                "status": order.status,
            }
            if order
            else None,
            "settlement": {
                "settlement_id": settlement.settlement_id,
                "gateway_txn_id": settlement.gateway_txn_id,
                "utr_number": settlement.utr_number,
                "expected_gross": str(settlement.expected_gross),
                "mdr_rate": str(settlement.mdr_rate),
                "gst_rate": str(settlement.gst_rate),
                "expected_net": str(settlement.expected_net),
                "settled_amount": str(settlement.settled_amount),
                "refunded_amount": str(settlement.refunded_amount),
                "status": settlement.status,
            }
            if settlement
            else None,
            "bank_transaction": {
                "bank_txn_id": bank_txn.bank_txn_id,
                "utr_number": bank_txn.utr_number,
                "credit_amount": str(bank_txn.credit_amount),
                "value_date": bank_txn.value_date,
                "narration": bank_txn.narration,
            }
            if bank_txn
            else None,
        }

        history = _append_history(
            state.get("node_history"),
            "SQL_CHECK",
            "COMPLETED",
            f"Queried ledger, settlement & bank rows for {order_id}",
        )
        return {
            **state,
            "current_node": "SQL_CHECK",
            "sql_evidence": sql_evidence,
            "node_history": history,
        }

    async def gateway_api(state: ReconState) -> ReconState:
        event = state.get("extracted_event") or {}
        order_id = str(event.get("order_id", ""))
        try:
            gw_data = await gw_client.fetch_transaction(
                order_id=order_id,
                idempotency_key=f"gw-{state['run_id']}",
                simulate_flaky=bool(state.get("simulate_flaky", False)),
            )
            history = _append_history(
                state.get("node_history"),
                "GATEWAY_API",
                "COMPLETED",
                f"Fetched gateway status {gw_data.get('gateway_status')} for {order_id}",
            )
            return {
                **state,
                "current_node": "GATEWAY_API",
                "gateway_evidence": gw_data,
                "node_history": history,
            }
        except GatewayExhaustedError as exc:
            history = _append_history(
                state.get("node_history"),
                "GATEWAY_API",
                "FAILED",
                f"Gateway retries exhausted: {exc}",
            )
            return {
                **state,
                "current_node": "GATEWAY_API",
                "status": "NEEDS_MANUAL_REVIEW",
                "error_message": str(exc),
                "node_history": history,
            }

    def route_after_gateway(state: ReconState) -> Literal["draft_plan", "__end__"]:
        if state.get("status") == "NEEDS_MANUAL_REVIEW":
            return "__end__"
        return "draft_plan"

    async def draft_plan(state: ReconState) -> ReconState:
        sql_ev = state.get("sql_evidence") or {}
        gw_ev = state.get("gateway_evidence") or {}
        event = state.get("extracted_event") or {}

        order = sql_ev.get("order")
        settlement = sql_ev.get("settlement")
        bank_txn = sql_ev.get("bank_transaction")

        if not order or not settlement:
            history = _append_history(
                state.get("node_history"),
                "DRAFT_PLAN",
                "FAILED",
                "Missing internal order or settlement record",
            )
            return {
                **state,
                "current_node": "DRAFT_PLAN",
                "status": "NEEDS_MANUAL_REVIEW",
                "error_message": "Order or settlement record not found in internal ledger.",
                "node_history": history,
            }

        math_res = compute_reconciliation_math(
            order_id=order["order_id"],
            gross_amount=Decimal(order["gross_amount"]),
            mdr_rate=Decimal(settlement["mdr_rate"]),
            gst_rate=Decimal(settlement["gst_rate"]),
            actual_settled=Decimal(gw_ev.get("settled_amount", settlement["settled_amount"])),
            refunded_amount=Decimal(settlement.get("refunded_amount", "0.00")),
            bank_credited=Decimal(bank_txn["credit_amount"]) if bank_txn else None,
        )

        variance = Decimal(math_res.variance_amount)
        hint = str(event.get("discrepancy_hint", "MDR_GST_OVERCHARGE"))
        gw_status = str(gw_ev.get("gateway_status", ""))

        if gw_status == "ON_HOLD_CHARGEBACK" or hint == "CHARGEBACK_HOLD":
            root_cause = "CHARGEBACK_HOLD"
            summary = (
                f"Gateway placed full reserve hold on {order['order_id']} due to issuer chargeback. "
                f"Expected net {math_res.expected_net} INR vs settled {math_res.actual_settled} INR."
            )
            debit_acct = "CHARGEBACK_RESERVE_RECEIVABLE"
            credit_acct = "MERCHANT_SETTLEMENT_CLEARING"
            adj_type = "CHARGEBACK_RESERVE_ENTRY"
        elif gw_status == "SETTLED_NEXT_CYCLE" or hint == "BANK_CUTOFF_UTR_MISMATCH":
            root_cause = "BANK_CUTOFF_UTR_MISMATCH"
            summary = (
                f"Bank cutoff rollover detected: provisional UTR {settlement.get('utr_number')} "
                f"replaced by {gw_ev.get('utr_number')}. Bank credited {math_res.bank_credited} INR."
            )
            debit_acct = "BANK_CLEARING_SUSPENSE"
            credit_acct = "MERCHANT_SETTLEMENT_CLEARING"
            adj_type = "UTR_RECONCILIATION_RECLASS"
        elif hint == "PARTIAL_REFUND_DRIFT":
            root_cause = "PARTIAL_REFUND_DRIFT"
            summary = (
                f"Partial refund fee reversal omitted by gateway on {order['order_id']}. "
                f"Deterministic variance: {math_res.variance_amount} INR."
            )
            debit_acct = "GATEWAY_FEE_RECEIVABLE"
            credit_acct = "MERCHANT_SETTLEMENT_CLEARING"
            adj_type = "REFUND_FEE_CLAWBACK"
        elif hint == "COD_REMITTANCE_NETTING":
            root_cause = "COD_REMITTANCE_NETTING"
            summary = (
                f"COD courier netted logistics/RTO charge from remittance for {order['order_id']}. "
                f"Deterministic variance: {math_res.variance_amount} INR."
            )
            debit_acct = "LOGISTICS_RTO_EXPENSE"
            credit_acct = "COD_REMITTANCE_CLEARING"
            adj_type = "COD_NETTING_ADJUSTMENT"
        elif variance == Decimal("0.00"):
            root_cause = "NO_VARIANCE"
            summary = f"Order {order['order_id']} is deterministically balanced."
            debit_acct = "NONE"
            credit_acct = "NONE"
            adj_type = "NO_OP"
        else:
            root_cause = "MDR_GST_OVERCHARGE"
            summary = (
                f"Gateway applied {gw_ev.get('applied_mdr_rate')} MDR instead of contracted "
                f"{settlement['mdr_rate']} + 18% GST. Variance: {math_res.variance_amount} INR."
            )
            debit_acct = "GATEWAY_FEE_RECEIVABLE"
            credit_acct = "MERCHANT_SETTLEMENT_CLEARING"
            adj_type = "MDR_GST_RECOVERY_CLAIM"

        proposal = LedgerEntryProposal(
            adjustment_type=adj_type,
            amount=str(abs(variance)) if variance != Decimal("0.00") else "0.00",
            currency=order["currency"],
            debit_account=debit_acct,
            credit_account=credit_acct,
            notes=summary,
        )

        plan = ResolutionPlan(
            root_cause_code=root_cause,  # type: ignore[arg-type]
            root_cause_summary=summary,
            monetary_variance=math_res.variance_amount,
            currency=order["currency"],
            confidence_score=float(event.get("confidence", 0.95)),
            requires_hitl=True,
            evidence_trace={
                "sql_settlement_id": settlement["settlement_id"],
                "gateway_txn_id": gw_ev.get("gateway_txn_id"),
                "utr_number": gw_ev.get("utr_number"),
                "math_formula": math_res.formula_breakdown,
            },
            proposed_adjustment=proposal,
        )

        history = _append_history(
            state.get("node_history"),
            "DRAFT_PLAN",
            "COMPLETED",
            f"Drafted {root_cause} plan (variance {math_res.variance_amount} INR)",
        )
        history = _append_history(
            history,
            "PAUSED_HITL",
            "WAITING",
            "Paused before ledger mutation; awaiting human approval",
        )

        return {
            **state,
            "current_node": "PAUSED_HITL",
            "status": "AWAITING_APPROVAL",
            "math_result": math_res.model_dump(mode="json"),
            "resolution_plan": plan.model_dump(mode="json"),
            "node_history": history,
        }

    async def execute_resolution(state: ReconState) -> ReconState:
        """Commit compensating ledger adjustment inside an atomic DB transaction."""
        plan = state.get("resolution_plan") or {}
        proposal = plan.get("proposed_adjustment") or {}
        sql_ev = state.get("sql_evidence") or {}
        order = sql_ev.get("order") or {}
        order_id = order.get("order_id", "UNKNOWN")

        adj_idem_key = state.get("approval_idempotency_key") or f"adj-{state['run_id']}"
        existing_adj = await db.scalar(
            select(LedgerAdjustment).where(LedgerAdjustment.idempotency_key == adj_idem_key)
        )

        if existing_adj is None:
            adjustment = LedgerAdjustment(
                adjustment_id=f"ADJ-{uuid.uuid4().hex[:8].upper()}",
                run_id=state["run_id"],
                order_id=order_id,
                adjustment_type=str(proposal.get("adjustment_type", "RECON_ADJUSTMENT")),
                amount=Decimal(str(proposal.get("amount", "0.00"))),
                currency=str(proposal.get("currency", "INR")),
                debit_account=str(proposal.get("debit_account", "GATEWAY_FEE_RECEIVABLE")),
                credit_account=str(proposal.get("credit_account", "MERCHANT_SETTLEMENT_CLEARING")),
                idempotency_key=adj_idem_key,
                notes=str(state.get("approval_notes") or proposal.get("notes", "")),
            )
            db.add(adjustment)

            settlement = await db.scalar(
                select(SettlementRecord).where(SettlementRecord.order_id == order_id)
            )
            if settlement:
                settlement.status = "RECONCILED_ADJUSTED"

            audit = AuditLog(
                run_id=state["run_id"],
                action="LEDGER_ADJUSTMENT_COMMITTED",
                actor=str(state.get("approval_actor") or "ops-lead@reconagent.dev"),
                details={
                    "order_id": order_id,
                    "adjustment_id": adjustment.adjustment_id,
                    "amount": str(adjustment.amount),
                    "root_cause": plan.get("root_cause_code"),
                },
            )
            db.add(audit)
            await db.flush()

        history = _append_history(
            state.get("node_history"),
            "EXECUTED",
            "COMPLETED",
            f"Committed atomic ledger adjustment for {order_id}",
        )
        return {
            **state,
            "current_node": "EXECUTED",
            "status": "EXECUTED",
            "node_history": history,
        }

    builder = StateGraph(ReconState)
    builder.add_node("ingest_extract", ingest_extract)
    builder.add_node("sql_check", sql_check)
    builder.add_node("gateway_api", gateway_api)
    builder.add_node("draft_plan", draft_plan)
    builder.add_node("execute_resolution", execute_resolution)

    builder.add_edge(START, "ingest_extract")
    builder.add_edge("ingest_extract", "sql_check")
    builder.add_edge("sql_check", "gateway_api")
    builder.add_conditional_edges("gateway_api", route_after_gateway)
    builder.add_edge("draft_plan", "execute_resolution")
    builder.add_edge("execute_resolution", END)

    cp = checkpointer or MemorySaver()
    return builder.compile(checkpointer=cp, interrupt_before=["execute_resolution"])


async def sync_run_to_db_and_redis(
    db: AsyncSession, run_record: ReconciliationRun, state: ReconState
) -> ReconciliationRun:
    """Persist LangGraph state to PostgreSQL and Redis checkpoint."""
    run_record.status = state.get("status", run_record.status)
    run_record.current_node = state.get("current_node", run_record.current_node)
    run_record.extracted_event = state.get("extracted_event")
    run_record.sql_evidence = state.get("sql_evidence")
    run_record.gateway_evidence = state.get("gateway_evidence")
    run_record.math_result = state.get("math_result")
    run_record.resolution_plan = state.get("resolution_plan")
    run_record.node_history = state.get("node_history", [])
    run_record.error_message = state.get("error_message")
    await db.flush()
    await cache_run_checkpoint(run_record.run_id, dict(state))
    return run_record
