from decimal import Decimal

from app.services.reconciliation_math import compute_reconciliation_math


def test_mdr_plus_gst_shortfall_exact_decimal() -> None:
    """10,000 INR with 2% MDR (200.00) + 18% GST (36.00) = 9764.00 expected net."""
    res = compute_reconciliation_math(
        order_id="ORD-2026-8841",
        gross_amount=Decimal("10000.00"),
        mdr_rate=Decimal("0.0200"),
        gst_rate=Decimal("0.1800"),
        actual_settled=Decimal("9705.00"),
    )
    assert res.mdr_fee == "200.00"
    assert res.gst_on_mdr == "36.00"
    assert res.total_fee == "236.00"
    assert res.expected_net == "9764.00"
    assert res.variance_amount == "59.00"
    assert res.is_balanced is False


def test_partial_refund_drift_math() -> None:
    """25,000 INR gross - 5,000 partial refund - (250 MDR + 45 GST) = 19,705.00 expected."""
    res = compute_reconciliation_math(
        order_id="ORD-2026-8842",
        gross_amount=Decimal("25000.00"),
        refunded_amount=Decimal("5000.00"),
        mdr_rate=Decimal("0.0100"),
        gst_rate=Decimal("0.1800"),
        actual_settled=Decimal("19410.00"),
    )
    assert res.expected_net == "19705.00"
    assert res.variance_amount == "295.00"
    assert res.is_balanced is False


def test_zero_variance_balanced() -> None:
    """Exact match produces 0.00 variance and is_balanced=True."""
    res = compute_reconciliation_math(
        order_id="ORD-2026-8843",
        gross_amount=Decimal("18500.00"),
        mdr_rate=Decimal("0.0200"),
        gst_rate=Decimal("0.1800"),
        actual_settled=Decimal("18063.40"),
    )
    assert res.expected_net == "18063.40"
    assert res.variance_amount == "0.00"
    assert res.is_balanced is True


def test_fractional_rounding_half_up() -> None:
    """Ensure ROUND_HALF_UP avoids float binary representation drift."""
    res = compute_reconciliation_math(
        order_id="ORD-ROUND-1",
        gross_amount=Decimal("100.05"),
        mdr_rate=Decimal("0.0150"),
        gst_rate=Decimal("0.1800"),
        actual_settled=Decimal("98.28"),
    )
    # 100.05 * 0.015 = 1.50075 -> 1.50; GST = 1.50 * 0.18 = 0.27; expected = 100.05 - 1.77 = 98.28
    assert res.mdr_fee == "1.50"
    assert res.gst_on_mdr == "0.27"
    assert res.expected_net == "98.28"
    assert res.variance_amount == "0.00"
    assert res.is_balanced is True
