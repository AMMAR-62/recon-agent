from decimal import ROUND_HALF_UP, Decimal

from app.schemas.reconciliation import MathAuditResult

TWO_PLACES = Decimal("0.01")


def q2(value: Decimal) -> Decimal:
    """Quantize a Decimal to 2 decimal places using standard financial ROUND_HALF_UP."""
    return value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def compute_reconciliation_math(
    *,
    order_id: str,
    gross_amount: Decimal,
    mdr_rate: Decimal,
    gst_rate: Decimal,
    actual_settled: Decimal,
    refunded_amount: Decimal = Decimal("0.00"),
    bank_credited: Decimal | None = None,
) -> MathAuditResult:
    """
    Deterministically compute MDR, 18% GST on MDR, expected net settlement, and variance.

    Never uses float. All arithmetic is performed in exact Decimal.
    Formula:
      mdr_fee = q2(gross_amount * mdr_rate)
      gst_on_mdr = q2(mdr_fee * gst_rate)
      total_fee = mdr_fee + gst_on_mdr
      expected_net = q2(gross_amount - refunded_amount - total_fee)
      variance = q2(expected_net - actual_settled)
        (positive variance => merchant received less than expected / shortfall)
        (negative variance => merchant received more than expected / excess)
    """
    gross = q2(Decimal(gross_amount))
    refunded = q2(Decimal(refunded_amount))
    mdr = Decimal(mdr_rate)
    gst = Decimal(gst_rate)
    settled = q2(Decimal(actual_settled))

    mdr_fee = q2(gross * mdr)
    gst_on_mdr = q2(mdr_fee * gst)
    total_fee = q2(mdr_fee + gst_on_mdr)
    expected_net = q2(gross - refunded - total_fee)
    variance = q2(expected_net - settled)
    is_balanced = variance == Decimal("0.00")

    breakdown = (
        f"Gross ({gross}) - Refund ({refunded}) - "
        f"[MDR {mdr * Decimal('100'):.2f}% = {mdr_fee} + GST {gst * Decimal('100'):.0f}% = {gst_on_mdr} "
        f"=> Total Fee {total_fee}] = Expected Net {expected_net}; "
        f"Actual Settled = {settled}; Variance = {variance}"
    )

    return MathAuditResult(
        order_id=order_id,
        gross_amount=str(gross),
        refunded_amount=str(refunded),
        mdr_rate=str(mdr),
        gst_rate=str(gst),
        mdr_fee=str(mdr_fee),
        gst_on_mdr=str(gst_on_mdr),
        total_fee=str(total_fee),
        expected_net=str(expected_net),
        actual_settled=str(settled),
        bank_credited=str(q2(Decimal(bank_credited))) if bank_credited is not None else None,
        variance_amount=str(variance),
        is_balanced=is_balanced,
        formula_breakdown=breakdown,
    )
