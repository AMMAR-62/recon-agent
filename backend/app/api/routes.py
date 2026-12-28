from datetime import datetime, timezone
from typing import Any
import uuid

from fastapi import APIRouter, Depends, File, Header, HTTPException, Query, Request, UploadFile
from langgraph.checkpoint.memory import MemorySaver
from sqlalchemy import desc, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.db.models import (
    AuditLog,
    IdempotencyRecord,
    LedgerAdjustment,
    ReconciliationRun,
)
from app.db.session import get_db
from app.graph.workflow import (
    ReconState,
    build_reconciliation_graph,
    sync_run_to_db_and_redis,
)
from app.schemas.reconciliation import ApprovalRequest, IngestRequest, RunResponse
from app.services.pdf_parser import extract_text_from_pdf_bytes
from app.services.redis_client import check_redis_health

logger = get_logger(__name__)
router = APIRouter()

# Shared checkpointer instance for HITL pause/resume across requests
_CHECKPOINTER = MemorySaver()


def _serialize_run(run: ReconciliationRun, idempotent_replay: bool = False) -> dict[str, Any]:
    payload = RunResponse(
        run_id=run.run_id,
        idempotency_key=run.idempotency_key,
        source_type=run.source_type,
        status=run.status,
        current_node=run.current_node,
        extracted_event=run.extracted_event,
        sql_evidence=run.sql_evidence,
        gateway_evidence=run.gateway_evidence,
        math_result=run.math_result,
        resolution_plan=run.resolution_plan,
        node_history=run.node_history or [],
        error_message=run.error_message,
        created_at=run.created_at.isoformat(),
        updated_at=run.updated_at.isoformat(),
    ).model_dump()
    if idempotent_replay:
        payload["idempotent_replay"] = True
    return payload


@router.get("/healthz", tags=["health"])
async def healthz(db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Check PostgreSQL and Redis connectivity."""
    db_ok = False
    try:
        await db.execute(text("SELECT 1"))
        db_ok = True
    except Exception as exc:
        logger.error("db_healthcheck_failed", error=str(exc))

    redis_ok = await check_redis_health()
    if not db_ok:
        raise HTTPException(
            status_code=503,
            detail={"status": "unhealthy", "postgres": db_ok, "redis": redis_ok},
        )
    return {
        "status": "ok",
        "postgres": "connected" if db_ok else "error",
        "redis": "connected" if redis_ok else "degraded",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


async def _execute_ingest(
    *,
    db: AsyncSession,
    request: Request,
    source_type: str,
    raw_input: str,
    idem_key: str,
    simulate_flaky: bool = False,
) -> dict[str, Any]:
    # 1. Idempotency check
    existing_idem = await db.scalar(
        select(IdempotencyRecord).where(
            IdempotencyRecord.endpoint == "ingest",
            IdempotencyRecord.idempotency_key == idem_key,
        )
    )
    if existing_idem is not None:
        logger.info("idempotent_ingest_replay", idempotency_key=idem_key)
        return {**existing_idem.response_payload, "idempotent_replay": True}

    run_id = f"RUN-{uuid.uuid4().hex[:10].upper()}"
    run_record = ReconciliationRun(
        run_id=run_id,
        idempotency_key=idem_key,
        source_type=source_type,
        raw_input=raw_input,
        status="RUNNING",
        current_node="INGEST",
        node_history=[],
    )
    db.add(run_record)
    await db.flush()

    transport = getattr(request.app.state, "gateway_transport", None)
    graph = build_reconciliation_graph(
        db=db, gateway_transport=transport, checkpointer=_CHECKPOINTER
    )

    config = {"configurable": {"thread_id": run_id}}
    initial_state: ReconState = {
        "run_id": run_id,
        "idempotency_key": idem_key,
        "source_type": source_type,
        "raw_input": raw_input,
        "simulate_flaky": simulate_flaky,
        "node_history": [],
    }

    final_state = await graph.ainvoke(initial_state, config=config)
    await sync_run_to_db_and_redis(db, run_record, final_state)

    db.add(
        AuditLog(
            run_id=run_id,
            action="RUN_PAUSED_OR_COMPLETED",
            actor="recon-agent",
            details={
                "status": run_record.status,
                "current_node": run_record.current_node,
                "source_type": source_type,
            },
        )
    )

    serialized = _serialize_run(run_record)
    db.add(
        IdempotencyRecord(
            endpoint="ingest",
            idempotency_key=idem_key,
            response_payload=serialized,
            status_code=200,
        )
    )
    await db.commit()
    await db.refresh(run_record)
    return _serialize_run(run_record)


@router.post("/api/v1/ingest", tags=["reconciliation"])
async def ingest_event(
    payload: IngestRequest,
    request: Request,
    simulate_flaky: bool = Query(default=False),
    idempotency_key_header: str | None = Header(default=None, alias="Idempotency-Key"),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Ingest a webhook, email, or text alert and run LangGraph until HITL pause."""
    idem_key = idempotency_key_header or payload.idempotency_key
    if not idem_key:
        raise HTTPException(
            status_code=400,
            detail="Idempotency-Key header or idempotency_key field is required.",
        )
    return await _execute_ingest(
        db=db,
        request=request,
        source_type=payload.source_type,
        raw_input=payload.raw_input,
        idem_key=idem_key,
        simulate_flaky=simulate_flaky,
    )


@router.post("/api/v1/ingest/pdf", tags=["reconciliation"])
async def ingest_pdf_statement(
    request: Request,
    file: UploadFile = File(...),
    idempotency_key_header: str | None = Header(default=None, alias="Idempotency-Key"),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Upload a bank statement PDF, extract text, and trigger reconciliation."""
    idem_key = idempotency_key_header or f"pdf-{uuid.uuid4().hex[:12]}"
    pdf_bytes = await file.read()
    extracted_text = extract_text_from_pdf_bytes(pdf_bytes)
    if not extracted_text:
        raise HTTPException(status_code=400, detail="Could not extract text from PDF.")
    return await _execute_ingest(
        db=db,
        request=request,
        source_type="pdf",
        raw_input=extracted_text,
        idem_key=idem_key,
    )


@router.get("/api/v1/runs", tags=["reconciliation"])
async def list_runs(
    limit: int = Query(default=20, le=100),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    """List recent reconciliation runs."""
    result = await db.scalars(
        select(ReconciliationRun).order_by(desc(ReconciliationRun.created_at)).limit(limit)
    )
    return [_serialize_run(r) for r in result.all()]


@router.get("/api/v1/runs/{run_id}", tags=["reconciliation"])
async def get_run(run_id: str, db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Fetch a single reconciliation run by run_id."""
    run = await db.scalar(
        select(ReconciliationRun).where(ReconciliationRun.run_id == run_id)
    )
    if not run:
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found")
    return _serialize_run(run)


@router.post("/api/v1/approve/{run_id}", tags=["hitl"])
async def approve_run(
    run_id: str,
    payload: ApprovalRequest,
    request: Request,
    idempotency_key_header: str | None = Header(default=None, alias="Idempotency-Key"),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Approve a paused HITL run and resume LangGraph to commit the ledger entry."""
    idem_key = idempotency_key_header or payload.idempotency_key or f"approve-{run_id}"

    existing_idem = await db.scalar(
        select(IdempotencyRecord).where(
            IdempotencyRecord.endpoint == f"approve:{run_id}",
            IdempotencyRecord.idempotency_key == idem_key,
        )
    )
    if existing_idem is not None:
        logger.info("idempotent_approve_replay", run_id=run_id, idempotency_key=idem_key)
        return {**existing_idem.response_payload, "idempotent_replay": True}

    run = await db.scalar(
        select(ReconciliationRun).where(ReconciliationRun.run_id == run_id)
    )
    if not run:
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found")
    if run.status != "AWAITING_APPROVAL":
        raise HTTPException(
            status_code=409,
            detail=f"Run {run_id} is in status {run.status}; expected AWAITING_APPROVAL",
        )

    transport = getattr(request.app.state, "gateway_transport", None)
    graph = build_reconciliation_graph(
        db=db, gateway_transport=transport, checkpointer=_CHECKPOINTER
    )
    config = {"configurable": {"thread_id": run_id}}

    # Update state with approval metadata before resuming past interrupt_before
    snapshot = await graph.aget_state(config)
    if snapshot and snapshot.values:
        await graph.aupdate_state(
            config,
            {
                "approval_actor": payload.actor,
                "approval_notes": payload.notes,
                "approval_idempotency_key": idem_key,
            },
        )
        final_state = await graph.ainvoke(None, config=config)
    else:
        # Fallback if server restarted and MemorySaver was cleared: reconstruct & execute
        reconstructed: ReconState = {
            "run_id": run.run_id,
            "idempotency_key": run.idempotency_key,
            "source_type": run.source_type,
            "raw_input": run.raw_input,
            "status": run.status,
            "current_node": run.current_node,
            "extracted_event": run.extracted_event,
            "sql_evidence": run.sql_evidence,
            "gateway_evidence": run.gateway_evidence,
            "math_result": run.math_result,
            "resolution_plan": run.resolution_plan,
            "node_history": run.node_history or [],
            "approval_actor": payload.actor,
            "approval_notes": payload.notes,
            "approval_idempotency_key": idem_key,
        }
        # Run execute_resolution directly via graph update
        await graph.aupdate_state(config, reconstructed, as_node="draft_plan")
        final_state = await graph.ainvoke(None, config=config)

    await sync_run_to_db_and_redis(db, run, final_state)
    serialized = _serialize_run(run)

    db.add(
        IdempotencyRecord(
            endpoint=f"approve:{run_id}",
            idempotency_key=idem_key,
            response_payload=serialized,
            status_code=200,
        )
    )
    await db.commit()
    await db.refresh(run)
    return _serialize_run(run)


@router.post("/api/v1/reject/{run_id}", tags=["hitl"])
async def reject_run(
    run_id: str,
    payload: ApprovalRequest,
    idempotency_key_header: str | None = Header(default=None, alias="Idempotency-Key"),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Reject a paused HITL resolution plan without mutating the ledger."""
    idem_key = idempotency_key_header or payload.idempotency_key or f"reject-{run_id}"
    existing_idem = await db.scalar(
        select(IdempotencyRecord).where(
            IdempotencyRecord.endpoint == f"reject:{run_id}",
            IdempotencyRecord.idempotency_key == idem_key,
        )
    )
    if existing_idem is not None:
        return {**existing_idem.response_payload, "idempotent_replay": True}

    run = await db.scalar(
        select(ReconciliationRun).where(ReconciliationRun.run_id == run_id)
    )
    if not run:
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found")
    if run.status != "AWAITING_APPROVAL":
        raise HTTPException(
            status_code=409,
            detail=f"Run {run_id} is in status {run.status}; expected AWAITING_APPROVAL",
        )

    history = list(run.node_history or [])
    history.append(
        {
            "node": "REJECTED",
            "status": "COMPLETED",
            "detail": f"Rejected by {payload.actor}: {payload.notes}",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
    )
    run.status = "REJECTED"
    run.current_node = "REJECTED"
    run.node_history = history

    db.add(
        AuditLog(
            run_id=run_id,
            action="RESOLUTION_REJECTED",
            actor=payload.actor,
            details={"notes": payload.notes},
        )
    )
    serialized = _serialize_run(run)
    db.add(
        IdempotencyRecord(
            endpoint=f"reject:{run_id}",
            idempotency_key=idem_key,
            response_payload=serialized,
            status_code=200,
        )
    )
    await db.commit()
    await db.refresh(run)
    return _serialize_run(run)


@router.get("/api/v1/audit-logs", tags=["audit"])
async def list_audit_logs(
    limit: int = Query(default=30, le=100),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Return recent audit logs and committed ledger adjustments."""
    logs = (
        await db.scalars(select(AuditLog).order_by(desc(AuditLog.created_at)).limit(limit))
    ).all()
    adjustments = (
        await db.scalars(
            select(LedgerAdjustment).order_by(desc(LedgerAdjustment.created_at)).limit(limit)
        )
    ).all()

    return {
        "audit_logs": [
            {
                "id": log.id,
                "run_id": log.run_id,
                "action": log.action,
                "actor": log.actor,
                "details": log.details,
                "created_at": log.created_at.isoformat(),
            }
            for log in logs
        ],
        "ledger_adjustments": [
            {
                "adjustment_id": adj.adjustment_id,
                "run_id": adj.run_id,
                "order_id": adj.order_id,
                "adjustment_type": adj.adjustment_type,
                "amount": str(adj.amount),
                "currency": adj.currency,
                "debit_account": adj.debit_account,
                "credit_account": adj.credit_account,
                "notes": adj.notes,
                "created_at": adj.created_at.isoformat(),
            }
            for adj in adjustments
        ],
    }
