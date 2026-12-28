import json
import uuid

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.mock_gateway import _FLAKY_ATTEMPT_COUNTER
from app.db.models import AuditLog, LedgerAdjustment
from app.services.gateway_client import GatewayClient, GatewayExhaustedError


@pytest.mark.asyncio
async def test_healthz(async_client: httpx.AsyncClient) -> None:
    resp = await async_client.get("/healthz")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["postgres"] == "connected"
    assert data["redis"] == "connected"


@pytest.mark.asyncio
async def test_full_hitl_pause_approve_and_idempotency(
    async_client: httpx.AsyncClient, db_session: AsyncSession
) -> None:
    """Verify ingest -> LangGraph HITL pause -> idempotent replay -> approve -> atomic ledger commit."""
    idem_key = f"test-ingest-{uuid.uuid4().hex}"
    payload = {
        "source_type": "webhook",
        "raw_input": json.dumps(
            {
                "order_id": "ORD-2026-8841",
                "gateway_txn_id": "pay_rzp_8841xyz",
                "settled_amount": "9705.00",
                "discrepancy_hint": "MDR_GST_OVERCHARGE",
            }
        ),
    }

    # 1. Ingest -> should pause at AWAITING_APPROVAL
    resp = await async_client.post(
        "/api/v1/ingest",
        json=payload,
        headers={"Idempotency-Key": idem_key},
    )
    assert resp.status_code == 200
    run = resp.json()
    run_id = run["run_id"]
    assert run["status"] == "AWAITING_APPROVAL"
    assert run["current_node"] == "PAUSED_HITL"
    assert run["math_result"]["variance_amount"] == "59.00"
    assert run["resolution_plan"]["root_cause_code"] == "MDR_GST_OVERCHARGE"

    # 2. Idempotent replay on /ingest with same Idempotency-Key
    replay_resp = await async_client.post(
        "/api/v1/ingest",
        json=payload,
        headers={"Idempotency-Key": idem_key},
    )
    assert replay_resp.status_code == 200
    replay_data = replay_resp.json()
    assert replay_data["run_id"] == run_id
    assert replay_data["idempotent_replay"] is True

    # 3. Approve -> resumes LangGraph and commits LedgerAdjustment + AuditLog
    approve_key = f"test-approve-{uuid.uuid4().hex}"
    approve_resp = await async_client.post(
        f"/api/v1/approve/{run_id}",
        json={"actor": "qa-lead@reconagent.dev", "notes": "Approved MDR clawback"},
        headers={"Idempotency-Key": approve_key},
    )
    assert approve_resp.status_code == 200
    approved = approve_resp.json()
    assert approved["status"] == "EXECUTED"
    assert approved["current_node"] == "EXECUTED"

    # 4. Duplicate /approve with same Idempotency-Key must not double-post ledger
    approve_replay = await async_client.post(
        f"/api/v1/approve/{run_id}",
        json={"actor": "qa-lead@reconagent.dev", "notes": "Approved MDR clawback"},
        headers={"Idempotency-Key": approve_key},
    )
    assert approve_replay.status_code == 200
    assert approve_replay.json()["idempotent_replay"] is True

    adjustments = (
        await db_session.scalars(
            select(LedgerAdjustment).where(LedgerAdjustment.run_id == run_id)
        )
    ).all()
    assert len(adjustments) == 1
    assert str(adjustments[0].amount) == "59.00"

    audits = (
        await db_session.scalars(select(AuditLog).where(AuditLog.run_id == run_id))
    ).all()
    assert any(a.action == "LEDGER_ADJUSTMENT_COMMITTED" for a in audits)


@pytest.mark.asyncio
async def test_reject_flow_does_not_mutate_ledger(
    async_client: httpx.AsyncClient, db_session: AsyncSession
) -> None:
    """Verify /reject/{run_id} marks REJECTED without creating a LedgerAdjustment."""
    idem_key = f"test-reject-{uuid.uuid4().hex}"
    resp = await async_client.post(
        "/api/v1/ingest",
        json={
            "source_type": "email",
            "raw_input": "Ops alert: Partial refund drift on ORD-2026-8842 settled 19410.00 INR",
        },
        headers={"Idempotency-Key": idem_key},
    )
    assert resp.status_code == 200
    run_id = resp.json()["run_id"]
    assert resp.json()["status"] == "AWAITING_APPROVAL"

    reject_resp = await async_client.post(
        f"/api/v1/reject/{run_id}",
        json={"actor": "finance-mgr@reconagent.dev", "notes": "False alarm"},
        headers={"Idempotency-Key": f"rej-{run_id}"},
    )
    assert reject_resp.status_code == 200
    assert reject_resp.json()["status"] == "REJECTED"

    adjustments = (
        await db_session.scalars(
            select(LedgerAdjustment).where(LedgerAdjustment.run_id == run_id)
        )
    ).all()
    assert len(adjustments) == 0


@pytest.mark.asyncio
async def test_flaky_gateway_retries_and_succeeds(async_client: httpx.AsyncClient) -> None:
    """Mock gateway fails with 429 then 503 then succeeds on 3rd attempt via tenacity."""
    _FLAKY_ATTEMPT_COUNTER.clear()
    idem_key = f"test-flaky-{uuid.uuid4().hex}"
    resp = await async_client.post(
        "/api/v1/ingest?simulate_flaky=true",
        json={
            "source_type": "email",
            "raw_input": "Alert for ORD-2026-8844 COD remittance netting 11337.60 INR",
        },
        headers={"Idempotency-Key": idem_key},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "AWAITING_APPROVAL"
    assert data["resolution_plan"]["root_cause_code"] == "COD_REMITTANCE_NETTING"


@pytest.mark.asyncio
async def test_gateway_exhaustion_transitions_to_manual_review() -> None:
    """When gateway returns 503 on every attempt, GatewayClient raises GatewayExhaustedError."""
    async def always_503(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"detail": "Service Unavailable"})

    client = GatewayClient(transport=httpx.MockTransport(always_503))
    with pytest.raises(GatewayExhaustedError):
        await client.fetch_transaction("ORD-2026-8841", idempotency_key="exhaust-1")
