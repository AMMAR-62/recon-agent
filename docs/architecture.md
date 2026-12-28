# ReconAgent Architecture & State Machine

## LangGraph Nodes
1. `ingest_extract`: Normalizes unstructured PDF text, gateway webhook JSON, or email/Slack alerts into a strict `DiscrepancyEvent` Pydantic model.
2. `sql_check`: Queries `ledger_orders`, `settlement_records`, and `bank_transactions` via SQLAlchemy 2.0 async.
3. `gateway_api`: Queries `/mock-gateway/transactions/{order_id}` using `tenacity` exponential backoff + jitter (`429`, `503`, timeouts). Exhaustion routes cleanly to `NEEDS_MANUAL_REVIEW`.
4. `draft_plan`: Executes `compute_reconciliation_math` in `Decimal` and builds a `ResolutionPlan` with double-entry ledger proposal.
5. `PAUSED_HITL`: `interrupt_before=["execute_resolution"]` halts execution (`AWAITING_APPROVAL`) and snapshots state to PostgreSQL + Redis.
6. `execute_resolution`: Resumes on `/api/v1/approve/{run_id}`, writes `LedgerAdjustment` + `AuditLog` atomically with idempotency protection.
