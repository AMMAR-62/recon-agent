import asyncio
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Query

from app.core.logging import get_logger

logger = get_logger(__name__)
router = APIRouter(prefix="/mock-gateway", tags=["mock-gateway"])

# In-memory simulated gateway records matching seed orders
MOCK_GATEWAY_DB: dict[str, dict[str, Any]] = {
    "ORD-2026-8841": {
        "order_id": "ORD-2026-8841",
        "gateway_txn_id": "pay_rzp_8841xyz",
        "utr_number": "UTR202612280001",
        "gross_amount": "10000.00",
        "applied_mdr_rate": "0.0250",  # Gateway mistakenly billed 2.5% instead of 2.0%
        "applied_gst_rate": "0.1800",
        "fee_deducted": "295.00",
        "settled_amount": "9705.00",
        "refunded_amount": "0.00",
        "gateway_status": "SETTLED",
        "remarks": "Applied Tier-2 MDR 2.50% + 18% GST instead of contracted 2.00%",
    },
    "ORD-2026-8842": {
        "order_id": "ORD-2026-8842",
        "gateway_txn_id": "pay_rzp_8842abc",
        "utr_number": "UTR202612280002",
        "gross_amount": "25000.00",
        "applied_mdr_rate": "0.0100",
        "applied_gst_rate": "0.1800",
        "fee_deducted": "590.00",  # Double-charged MDR+GST on refund reversal
        "settled_amount": "19410.00",
        "refunded_amount": "5000.00",
        "gateway_status": "SETTLED",
        "remarks": "Partial refund 5000.00 processed; fee reversal 295.00 omitted",
    },
    "ORD-2026-8843": {
        "order_id": "ORD-2026-8843",
        "gateway_txn_id": "pay_rzp_8843def",
        "utr_number": "UTR202612289999",  # Rolled over to next day's bank cutoff UTR
        "gross_amount": "18500.00",
        "applied_mdr_rate": "0.0200",
        "applied_gst_rate": "0.1800",
        "fee_deducted": "436.60",
        "settled_amount": "18063.40",
        "refunded_amount": "0.00",
        "gateway_status": "SETTLED_NEXT_CYCLE",
        "remarks": "NEFT cutoff rollover: provisional UTR202612279999 replaced by UTR202612289999",
    },
    "ORD-2026-8844": {
        "order_id": "ORD-2026-8844",
        "gateway_txn_id": "cod_dlv_8844ghi",
        "utr_number": "UTR202612280004",
        "gross_amount": "12000.00",
        "applied_mdr_rate": "0.0150",
        "applied_gst_rate": "0.1800",
        "fee_deducted": "662.40",
        "settled_amount": "11337.60",
        "refunded_amount": "0.00",
        "gateway_status": "SETTLED",
        "remarks": "COD remittance netted 450.00 RTO logistics charge from batch",
    },
    "ORD-2026-8845": {
        "order_id": "ORD-2026-8845",
        "gateway_txn_id": "pay_rzp_8845jkl",
        "utr_number": "UTR202612280005",
        "gross_amount": "64000.00",
        "applied_mdr_rate": "0.0200",
        "applied_gst_rate": "0.1800",
        "fee_deducted": "0.00",
        "settled_amount": "0.00",
        "refunded_amount": "0.00",
        "gateway_status": "ON_HOLD_CHARGEBACK",
        "remarks": "Issuer chargeback dispute CBK-4491; full amount held in reserve",
    },
}

_FLAKY_ATTEMPT_COUNTER: dict[str, int] = {}


@router.get("/transactions/{order_id}")
async def get_gateway_transaction(
    order_id: str,
    simulate_flaky: bool = Query(default=False),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    """Simulate external Payment Gateway REST API with realistic latency & transient faults."""
    await asyncio.sleep(0.08)

    if simulate_flaky:
        count = _FLAKY_ATTEMPT_COUNTER.get(order_id, 0) + 1
        _FLAKY_ATTEMPT_COUNTER[order_id] = count
        if count % 3 == 1:
            logger.warning("mock_gateway_transient_429", order_id=order_id, attempt=count)
            raise HTTPException(status_code=429, detail="Rate limit exceeded; retry with backoff")
        if count % 3 == 2:
            logger.warning("mock_gateway_transient_503", order_id=order_id, attempt=count)
            raise HTTPException(status_code=503, detail="Upstream bank switch temporarily unavailable")

    record = MOCK_GATEWAY_DB.get(order_id.upper())
    if not record:
        raise HTTPException(status_code=404, detail=f"Order {order_id} not found at gateway")

    return {
        **record,
        "idempotency_key": idempotency_key,
        "api_source": "mock-razorpay-gateway-v2",
    }
