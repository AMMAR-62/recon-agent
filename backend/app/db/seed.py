from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.db.models import BankTransaction, LedgerOrder, SettlementRecord

logger = get_logger(__name__)


async def seed_database(session: AsyncSession) -> None:
    """Load realistic fintech ledger, settlement, and bank data if empty."""
    existing = await session.scalar(select(LedgerOrder.id).limit(1))
    if existing is not None:
        return

    orders = [
        LedgerOrder(
            order_id="ORD-2026-8841",
            merchant_id="MRC-FIN-01",
            customer_ref="cust_99120",
            gross_amount=Decimal("10000.00"),
            currency="INR",
            payment_method="CARD",
            status="CAPTURED",
        ),
        LedgerOrder(
            order_id="ORD-2026-8842",
            merchant_id="MRC-FIN-01",
            customer_ref="cust_99121",
            gross_amount=Decimal("25000.00"),
            currency="INR",
            payment_method="UPI",
            status="PARTIALLY_REFUNDED",
        ),
        LedgerOrder(
            order_id="ORD-2026-8843",
            merchant_id="MRC-FIN-02",
            customer_ref="cust_99122",
            gross_amount=Decimal("18500.00"),
            currency="INR",
            payment_method="NETBANKING",
            status="CAPTURED",
        ),
        LedgerOrder(
            order_id="ORD-2026-8844",
            merchant_id="MRC-FIN-02",
            customer_ref="cust_99123",
            gross_amount=Decimal("12000.00"),
            currency="INR",
            payment_method="COD",
            status="DELIVERED",
        ),
        LedgerOrder(
            order_id="ORD-2026-8845",
            merchant_id="MRC-FIN-01",
            customer_ref="cust_99124",
            gross_amount=Decimal("64000.00"),
            currency="INR",
            payment_method="CARD",
            status="DISPUTED",
        ),
    ]

    settlements = [
        # Scenario 1: MDR 2% (200.00) + 18% GST on MDR (36.00) = 236.00 => expected_net 9764.00
        # Gateway over-deducted or applied 2.5% MDR + GST => settled 9705.00 (59.00 shortfall)
        SettlementRecord(
            settlement_id="SET-9001",
            order_id="ORD-2026-8841",
            gateway_txn_id="pay_rzp_8841xyz",
            utr_number="UTR202612280001",
            expected_gross=Decimal("10000.00"),
            mdr_rate=Decimal("0.0200"),
            gst_rate=Decimal("0.1800"),
            expected_net=Decimal("9764.00"),
            settled_amount=Decimal("9705.00"),
            refunded_amount=Decimal("0.00"),
            status="SETTLED_WITH_VARIANCE",
        ),
        # Scenario 2: Partial Refund Drift
        # Gross 25000, partial refund 5000, MDR 1% on 25000 (250 + 45 GST = 295) => expected 19705.00
        # Settled 19410.00 (gateway double-deducted fee or refund mismatch)
        SettlementRecord(
            settlement_id="SET-9002",
            order_id="ORD-2026-8842",
            gateway_txn_id="pay_rzp_8842abc",
            utr_number="UTR202612280002",
            expected_gross=Decimal("25000.00"),
            mdr_rate=Decimal("0.0100"),
            gst_rate=Decimal("0.1800"),
            expected_net=Decimal("19705.00"),
            settled_amount=Decimal("19410.00"),
            refunded_amount=Decimal("5000.00"),
            status="SETTLED_WITH_VARIANCE",
        ),
        # Scenario 3: Bank Cutoff UTR Mismatch (delayed settlement across cutoff)
        SettlementRecord(
            settlement_id="SET-9003",
            order_id="ORD-2026-8843",
            gateway_txn_id="pay_rzp_8843def",
            utr_number="UTR202612279999",
            expected_gross=Decimal("18500.00"),
            mdr_rate=Decimal("0.0200"),
            gst_rate=Decimal("0.1800"),
            expected_net=Decimal("18063.40"),
            settled_amount=Decimal("18063.40"),
            refunded_amount=Decimal("0.00"),
            status="UTR_PENDING_BANK_CREDIT",
        ),
        # Scenario 4: COD Remittance Netting (courier deducted RTO fee of 450.00)
        SettlementRecord(
            settlement_id="SET-9004",
            order_id="ORD-2026-8844",
            gateway_txn_id="cod_dlv_8844ghi",
            utr_number="UTR202612280004",
            expected_gross=Decimal("12000.00"),
            mdr_rate=Decimal("0.0150"),
            gst_rate=Decimal("0.1800"),
            expected_net=Decimal("11787.60"),
            settled_amount=Decimal("11337.60"),
            refunded_amount=Decimal("0.00"),
            status="SETTLED_WITH_VARIANCE",
        ),
        # Scenario 5: High-value Chargeback Hold
        SettlementRecord(
            settlement_id="SET-9005",
            order_id="ORD-2026-8845",
            gateway_txn_id="pay_rzp_8845jkl",
            utr_number="UTR202612280005",
            expected_gross=Decimal("64000.00"),
            mdr_rate=Decimal("0.0200"),
            gst_rate=Decimal("0.1800"),
            expected_net=Decimal("62489.60"),
            settled_amount=Decimal("0.00"),
            refunded_amount=Decimal("0.00"),
            status="CHARGEBACK_HOLD",
        ),
    ]

    bank_txns = [
        BankTransaction(
            bank_txn_id="BNK-TXN-701",
            utr_number="UTR202612280001",
            credit_amount=Decimal("9705.00"),
            currency="INR",
            value_date="2026-12-28",
            narration="NEFT/RZP/SET-9001/ORD-2026-8841",
            matched_order_id="ORD-2026-8841",
        ),
        BankTransaction(
            bank_txn_id="BNK-TXN-702",
            utr_number="UTR202612280002",
            credit_amount=Decimal("19410.00"),
            currency="INR",
            value_date="2026-12-28",
            narration="IMPS/RZP/SET-9002/ORD-2026-8842",
            matched_order_id="ORD-2026-8842",
        ),
        BankTransaction(
            bank_txn_id="BNK-TXN-703",
            utr_number="UTR202612289999",
            credit_amount=Decimal("18063.40"),
            currency="INR",
            value_date="2026-12-28",
            narration="NEFT/RZP/CUTOFF-ROLLOVER/ORD-2026-8843",
            matched_order_id="ORD-2026-8843",
        ),
        BankTransaction(
            bank_txn_id="BNK-TXN-704",
            utr_number="UTR202612280004",
            credit_amount=Decimal("11337.60"),
            currency="INR",
            value_date="2026-12-28",
            narration="NEFT/COD-REMIT/SET-9004/ORD-2026-8844",
            matched_order_id="ORD-2026-8844",
        ),
    ]

    session.add_all(orders + settlements + bank_txns)
    await session.commit()
    logger.info("database_seeded", orders=len(orders), settlements=len(settlements), bank_txns=len(bank_txns))
