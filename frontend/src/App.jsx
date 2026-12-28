import React, { useEffect, useState } from 'react'
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Clock,
  Database,
  FileText,
  GitBranch,
  Play,
  RefreshCw,
  ShieldCheck,
  Upload,
  XCircle,
} from 'lucide-react'

const API_BASE = import.meta.env.VITE_API_BASE_URL || ''

const PIPELINE_NODES = [
  { id: 'INGEST', label: 'Ingest & Extract', sub: 'Structured LLM' },
  { id: 'SQL_CHECK', label: 'Ledger SQL Check', sub: 'Asyncpg Query' },
  { id: 'GATEWAY_API', label: 'Gateway API', sub: 'Tenacity Retries' },
  { id: 'DRAFT_PLAN', label: 'Draft Plan', sub: 'Decimal Math' },
  { id: 'PAUSED_HITL', label: 'HITL Gate', sub: 'Awaiting Approval' },
  { id: 'EXECUTED', label: 'Atomic Commit', sub: 'Ledger + Audit' },
]

const SCENARIOS = [
  {
    id: 'mdr-gst',
    title: 'MDR + GST Shortfall',
    badge: '₹59.00 Variance',
    source_type: 'webhook',
    raw_input: JSON.stringify(
      {
        event: 'settlement.discrepancy',
        order_id: 'ORD-2026-8841',
        gateway_txn_id: 'pay_rzp_8841xyz',
        utr_number: 'UTR202612280001',
        settled_amount: '9705.00',
        currency: 'INR',
        discrepancy_hint: 'MDR_GST_OVERCHARGE',
      },
      null,
      2
    ),
  },
  {
    id: 'partial-refund',
    title: 'Partial Refund Drift',
    badge: '₹295.00 Variance',
    source_type: 'email',
    raw_input:
      'Ops Alert: Gateway settled ₹19,410.00 for ORD-2026-8842 (pay_rzp_8842abc) after ₹5,000 partial refund, but MDR+GST fee reversal appears omitted.',
  },
  {
    id: 'delayed-utr',
    title: 'Delayed Bank UTR',
    badge: 'Cutoff Rollover',
    source_type: 'email',
    raw_input:
      'Slack #fin-ops: Bank NEFT cutoff rollover on ORD-2026-8843. Provisional UTR202612279999 not credited; settled amount ₹18,063.40.',
  },
  {
    id: 'cod-netting',
    title: 'COD Remittance Netting',
    badge: '₹450.00 RTO Netted',
    source_type: 'webhook',
    raw_input: JSON.stringify(
      {
        event: 'cod.remittance.shortfall',
        order_id: 'ORD-2026-8844',
        gateway_txn_id: 'cod_dlv_8844ghi',
        settled_amount: '11337.60',
        discrepancy_hint: 'COD_REMITTANCE_NETTING',
      },
      null,
      2
    ),
  },
]

function statusColor(status) {
  switch (status) {
    case 'AWAITING_APPROVAL':
      return 'bg-amber-500/15 text-amber-300 border-amber-500/30'
    case 'EXECUTED':
      return 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30'
    case 'REJECTED':
      return 'bg-rose-500/15 text-rose-300 border-rose-500/30'
    case 'NEEDS_MANUAL_REVIEW':
      return 'bg-orange-500/15 text-orange-300 border-orange-500/30'
    default:
      return 'bg-sky-500/15 text-sky-300 border-sky-500/30'
  }
}

export default function App() {
  const [runs, setRuns] = useState([])
  const [activeRun, setActiveRun] = useState(null)
  const [auditData, setAuditData] = useState({ audit_logs: [], ledger_adjustments: [] })
  const [health, setHealth] = useState(null)
  const [loading, setLoading] = useState(false)
  const [simulateFlaky, setSimulateFlaky] = useState(false)
  const [errorMsg, setErrorMsg] = useState('')
  const [customInput, setCustomInput] = useState(SCENARIOS[0].raw_input)

  async function refreshData(selectRunId = null) {
    try {
      const [runsRes, auditRes, healthRes] = await Promise.all([
        fetch(`${API_BASE}/api/v1/runs`),
        fetch(`${API_BASE}/api/v1/audit-logs`),
        fetch(`${API_BASE}/healthz`),
      ])
      if (runsRes.ok) {
        const runsJson = await runsRes.json()
        setRuns(runsJson)
        if (selectRunId) {
          const found = runsJson.find((r) => r.run_id === selectRunId)
          if (found) setActiveRun(found)
        } else if (!activeRun && runsJson.length > 0) {
          setActiveRun(runsJson[0])
        }
      }
      if (auditRes.ok) setAuditData(await auditRes.json())
      if (healthRes.ok) setHealth(await healthRes.json())
    } catch (err) {
      const target = API_BASE || 'http://localhost:8000 (Vite proxy)'
      setErrorMsg(
        `Cannot reach ReconAgent backend API at ${target}. If deployed on Render free tier, wait ~40s for cold start and click Refresh.`
      )
    }
  }

  useEffect(() => {
    refreshData()
  }, [])

  async function runScenario(scenario) {
    setLoading(true)
    setErrorMsg('')
    setCustomInput(scenario.raw_input)
    try {
      const idemKey = `ui-${scenario.id}-${Date.now()}`
      const res = await fetch(
        `${API_BASE}/api/v1/ingest?simulate_flaky=${simulateFlaky}`,
        {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'Idempotency-Key': idemKey,
          },
          body: JSON.stringify({
            source_type: scenario.source_type,
            raw_input: scenario.raw_input,
          }),
        }
      )
      const data = await res.json()
      if (!res.ok) throw new Error(data.detail || 'Ingest failed')
      setActiveRun(data)
      await refreshData(data.run_id)
    } catch (err) {
      setErrorMsg(err.message)
    } finally {
      setLoading(false)
    }
  }

  async function handlePdfUpload(e) {
    const file = e.target.files?.[0]
    if (!file) return
    setLoading(true)
    setErrorMsg('')
    try {
      const formData = new FormData()
      formData.append('file', file)
      const res = await fetch(`${API_BASE}/api/v1/ingest/pdf`, {
        method: 'POST',
        headers: { 'Idempotency-Key': `pdf-${Date.now()}` },
        body: formData,
      })
      const data = await res.json()
      if (!res.ok) throw new Error(data.detail || 'PDF upload failed')
      setActiveRun(data)
      await refreshData(data.run_id)
    } catch (err) {
      setErrorMsg(err.message)
    } finally {
      setLoading(false)
      e.target.value = ''
    }
  }

  async function handleHitlDecision(decision) {
    if (!activeRun) return
    setLoading(true)
    setErrorMsg('')
    try {
      const res = await fetch(`${API_BASE}/api/v1/${decision}/${activeRun.run_id}`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Idempotency-Key': `${decision}-${activeRun.run_id}-${Date.now()}`,
        },
        body: JSON.stringify({
          actor: 'finops-lead@reconagent.dev',
          notes:
            decision === 'approve'
              ? 'Verified deterministic Decimal math & gateway trace via UI'
              : 'Rejected via FinOps dashboard',
        }),
      })
      const data = await res.json()
      if (!res.ok) throw new Error(data.detail || `${decision} failed`)
      setActiveRun(data)
      await refreshData(data.run_id)
    } catch (err) {
      setErrorMsg(err.message)
    } finally {
      setLoading(false)
    }
  }

  const completedNodes = new Set((activeRun?.node_history || []).map((n) => n.node))

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      {/* Top Bar */}
      <header className="border-b border-slate-800/80 bg-slate-900/60 backdrop-blur">
        <div className="mx-auto flex max-w-7xl items-center justify-between px-6 py-4">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-indigo-500/20 text-indigo-400 ring-1 ring-indigo-500/30">
              <ShieldCheck className="h-6 w-6" />
            </div>
            <div>
              <h1 className="text-lg font-semibold tracking-tight text-white">
                ReconAgent
              </h1>
              <p className="text-xs text-slate-400">
                Stateful LangGraph Payment Reconciliation &amp; HITL Ops Console
              </p>
            </div>
          </div>

          <div className="flex items-center gap-3 text-xs">
            <span className="inline-flex items-center gap-1.5 rounded-full border border-slate-700 bg-slate-900 px-3 py-1 text-slate-300">
              <Database className="h-3.5 w-3.5 text-emerald-400" />
              Postgres: {health?.postgres || 'checking'}
            </span>
            <span className="inline-flex items-center gap-1.5 rounded-full border border-slate-700 bg-slate-900 px-3 py-1 text-slate-300">
              <Activity className="h-3.5 w-3.5 text-sky-400" />
              Redis: {health?.redis || 'checking'}
            </span>
            <button
              onClick={() => refreshData(activeRun?.run_id)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 font-medium text-slate-200 hover:bg-slate-700"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Refresh
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-7xl space-y-6 px-6 py-6">
        {errorMsg && (
          <div className="flex items-center gap-2 rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-sm text-rose-200">
            <AlertTriangle className="h-4 w-4 shrink-0" />
            <span>{errorMsg}</span>
          </div>
        )}

        {/* Scenario Picker */}
        <section className="rounded-2xl border border-slate-800 bg-slate-900/50 p-5">
          <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-300">
                1-Click Reconciliation Scenarios
              </h2>
              <p className="text-xs text-slate-400">
                Trigger deterministic LangGraph workflows across real fintech edge cases
              </p>
            </div>
            <label className="flex cursor-pointer items-center gap-2 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-slate-300">
              <input
                type="checkbox"
                checked={simulateFlaky}
                onChange={(e) => setSimulateFlaky(e.target.checked)}
                className="rounded border-slate-600 bg-slate-800 text-indigo-500"
              />
              Simulate Flaky Gateway (429/503 + Tenacity Backoff)
            </label>
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
            {SCENARIOS.map((sc) => (
              <button
                key={sc.id}
                disabled={loading}
                onClick={() => runScenario(sc)}
                className="group flex flex-col items-start justify-between rounded-xl border border-slate-800 bg-slate-950/70 p-3.5 text-left transition hover:border-indigo-500/50 hover:bg-slate-900 disabled:opacity-50"
              >
                <div className="flex w-full items-center justify-between">
                  <span className="text-xs font-medium text-indigo-400">
                    {sc.source_type.toUpperCase()}
                  </span>
                  <Play className="h-3.5 w-3.5 text-slate-500 group-hover:text-indigo-400" />
                </div>
                <div className="mt-2 font-medium text-slate-100">{sc.title}</div>
                <span className="mt-1.5 rounded bg-slate-800 px-2 py-0.5 text-[11px] text-slate-300">
                  {sc.badge}
                </span>
              </button>
            ))}

            {/* PDF Upload */}
            <label className="group flex cursor-pointer flex-col items-start justify-between rounded-xl border border-dashed border-slate-700 bg-slate-950/40 p-3.5 text-left transition hover:border-indigo-500/60 hover:bg-slate-900">
              <div className="flex w-full items-center justify-between">
                <span className="text-xs font-medium text-emerald-400">PDF UPLOAD</span>
                <Upload className="h-3.5 w-3.5 text-slate-500 group-hover:text-emerald-400" />
              </div>
              <div className="mt-2 font-medium text-slate-100">PDF Statement Upload</div>
              <span className="mt-1.5 rounded bg-slate-800 px-2 py-0.5 text-[11px] text-slate-300">
                pypdf extraction
              </span>
              <input
                type="file"
                accept=".pdf"
                onChange={handlePdfUpload}
                className="hidden"
              />
            </label>
          </div>
        </section>

        {/* Live Pipeline Visualizer */}
        <section className="rounded-2xl border border-slate-800 bg-slate-900/50 p-5">
          <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2.5">
              <GitBranch className="h-4 w-4 text-indigo-400" />
              <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-300">
                LangGraph State Machine
              </h2>
              {activeRun && (
                <span className="rounded-md bg-slate-800 px-2 py-0.5 font-mono text-xs text-slate-300">
                  {activeRun.run_id}
                </span>
              )}
            </div>
            {activeRun && (
              <span
                className={`rounded-full border px-3 py-1 text-xs font-semibold ${statusColor(
                  activeRun.status
                )}`}
              >
                {activeRun.status}
              </span>
            )}
          </div>

          <div className="grid grid-cols-2 gap-3 md:grid-cols-6">
            {PIPELINE_NODES.map((node) => {
              const isDone = completedNodes.has(node.id)
              const isPaused =
                node.id === 'PAUSED_HITL' && activeRun?.status === 'AWAITING_APPROVAL'
              const isExecuted =
                node.id === 'EXECUTED' && activeRun?.status === 'EXECUTED'

              let cardClass = 'border-slate-800 bg-slate-950/60 text-slate-500'
              if (isPaused) {
                cardClass = 'border-amber-500/60 bg-amber-500/10 text-amber-200 ring-1 ring-amber-500/30'
              } else if (isExecuted || isDone) {
                cardClass = 'border-emerald-500/40 bg-emerald-500/10 text-emerald-200'
              }

              return (
                <div key={node.id} className={`rounded-xl border p-3 ${cardClass}`}>
                  <div className="flex items-center justify-between text-xs font-semibold">
                    <span>{node.id}</span>
                    {isPaused ? (
                      <Clock className="h-3.5 w-3.5 text-amber-400" />
                    ) : isDone || isExecuted ? (
                      <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" />
                    ) : null}
                  </div>
                  <div className="mt-1 text-xs font-medium text-slate-200">{node.label}</div>
                  <div className="text-[11px] opacity-75">{node.sub}</div>
                </div>
              )
            })}
          </div>

          {/* HITL Action Banner */}
          {activeRun?.status === 'AWAITING_APPROVAL' && (
            <div className="mt-5 flex flex-wrap items-center justify-between gap-4 rounded-xl border border-amber-500/40 bg-amber-500/10 p-4">
              <div>
                <div className="text-sm font-semibold text-amber-200">
                  Human-in-the-Loop Approval Required
                </div>
                <p className="mt-0.5 text-xs text-amber-100/80">
                  {activeRun.resolution_plan?.root_cause_summary}
                </p>
              </div>
              <div className="flex items-center gap-2.5">
                <button
                  disabled={loading}
                  onClick={() => handleHitlDecision('reject')}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/40 bg-rose-500/20 px-4 py-2 text-xs font-semibold text-rose-200 hover:bg-rose-500/30 disabled:opacity-50"
                >
                  <XCircle className="h-4 w-4" />
                  Reject Plan
                </button>
                <button
                  disabled={loading}
                  onClick={() => handleHitlDecision('approve')}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-500 px-4 py-2 text-xs font-semibold text-slate-950 hover:bg-emerald-400 disabled:opacity-50"
                >
                  <CheckCircle2 className="h-4 w-4" />
                  Approve &amp; Commit Ledger Entry
                </button>
              </div>
            </div>
          )}
        </section>

        {/* Side-by-side Evidence Panel */}
        <section className="grid grid-cols-1 gap-4 lg:grid-cols-3">
          {/* Panel 1: LLM Extracted Event */}
          <div className="rounded-2xl border border-slate-800 bg-slate-900/50 p-4">
            <h3 className="mb-2 flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-indigo-300">
              <FileText className="h-4 w-4" />
              1. LLM Extracted Discrepancy
            </h3>
            <pre className="max-h-72 overflow-auto rounded-xl bg-slate-950 p-3 font-mono text-xs text-slate-300">
              {JSON.stringify(activeRun?.extracted_event || { info: 'Run a scenario to inspect' }, null, 2)}
            </pre>
          </div>

          {/* Panel 2: Deterministic Decimal Math */}
          <div className="rounded-2xl border border-slate-800 bg-slate-900/50 p-4">
            <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-emerald-300">
              2. Deterministic Decimal Math
            </h3>
            {activeRun?.math_result ? (
              <div className="space-y-2 rounded-xl bg-slate-950 p-3 text-xs">
                <div className="flex justify-between">
                  <span className="text-slate-400">Gross Amount</span>
                  <span className="font-mono">₹{activeRun.math_result.gross_amount}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-slate-400">Refunded</span>
                  <span className="font-mono">₹{activeRun.math_result.refunded_amount}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-slate-400">MDR Fee + 18% GST</span>
                  <span className="font-mono">
                    ₹{activeRun.math_result.mdr_fee} + ₹{activeRun.math_result.gst_on_mdr}
                  </span>
                </div>
                <div className="flex justify-between border-t border-slate-800 pt-2">
                  <span className="text-slate-300">Expected Net</span>
                  <span className="font-mono font-semibold text-white">
                    ₹{activeRun.math_result.expected_net}
                  </span>
                </div>
                <div className="flex justify-between">
                  <span className="text-slate-300">Actual Settled</span>
                  <span className="font-mono font-semibold text-white">
                    ₹{activeRun.math_result.actual_settled}
                  </span>
                </div>
                <div className="flex justify-between border-t border-slate-800 pt-2 text-sm">
                  <span className="font-semibold text-amber-300">Variance</span>
                  <span className="font-mono font-bold text-amber-300">
                    ₹{activeRun.math_result.variance_amount}
                  </span>
                </div>
                <p className="mt-2 rounded bg-slate-900 p-2 font-mono text-[11px] text-slate-400">
                  {activeRun.math_result.formula_breakdown}
                </p>
              </div>
            ) : (
              <div className="rounded-xl bg-slate-950 p-4 text-xs text-slate-500">
                No deterministic math audit yet.
              </div>
            )}
          </div>

          {/* Panel 3: Gateway API & SQL Trace */}
          <div className="rounded-2xl border border-slate-800 bg-slate-900/50 p-4">
            <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-sky-300">
              3. Gateway API &amp; SQL Evidence
            </h3>
            <pre className="max-h-72 overflow-auto rounded-xl bg-slate-950 p-3 font-mono text-xs text-slate-300">
              {JSON.stringify(
                {
                  gateway: activeRun?.gateway_evidence || null,
                  proposed_adjustment: activeRun?.resolution_plan?.proposed_adjustment || null,
                },
                null,
                2
              )}
            </pre>
          </div>
        </section>

        {/* Recent Runs & Ledger Adjustments */}
        <section className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <div className="rounded-2xl border border-slate-800 bg-slate-900/50 p-4">
            <h3 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-300">
              Recent Reconciliation Runs
            </h3>
            <div className="space-y-2">
              {runs.slice(0, 6).map((r) => (
                <button
                  key={r.run_id}
                  onClick={() => setActiveRun(r)}
                  className={`flex w-full items-center justify-between rounded-xl border px-3 py-2 text-left text-xs transition ${
                    activeRun?.run_id === r.run_id
                      ? 'border-indigo-500/60 bg-indigo-500/10'
                      : 'border-slate-800 bg-slate-950/60 hover:bg-slate-900'
                  }`}
                >
                  <div>
                    <div className="font-mono font-medium text-slate-200">{r.run_id}</div>
                    <div className="text-[11px] text-slate-400">
                      {r.extracted_event?.order_id || r.source_type} •{' '}
                      {r.resolution_plan?.root_cause_code || r.current_node}
                    </div>
                  </div>
                  <span className={`rounded-full border px-2 py-0.5 text-[10px] ${statusColor(r.status)}`}>
                    {r.status}
                  </span>
                </button>
              ))}
              {runs.length === 0 && (
                <p className="text-xs text-slate-500">Click any scenario above to start.</p>
              )}
            </div>
          </div>

          <div className="rounded-2xl border border-slate-800 bg-slate-900/50 p-4">
            <h3 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-300">
              Committed Ledger Adjustments &amp; Audit Trail
            </h3>
            <div className="space-y-2">
              {auditData.ledger_adjustments.slice(0, 5).map((adj) => (
                <div
                  key={adj.adjustment_id}
                  className="rounded-xl border border-emerald-500/20 bg-slate-950/80 p-3 text-xs"
                >
                  <div className="flex items-center justify-between">
                    <span className="font-mono font-semibold text-emerald-300">
                      {adj.adjustment_id} ({adj.order_id})
                    </span>
                    <span className="font-mono font-bold text-white">₹{adj.amount}</span>
                  </div>
                  <div className="mt-1 text-[11px] text-slate-400">
                    DR {adj.debit_account} / CR {adj.credit_account}
                  </div>
                </div>
              ))}
              {auditData.ledger_adjustments.length === 0 && (
                <p className="text-xs text-slate-500">
                  No ledger adjustments committed yet. Approve a paused run to commit.
                </p>
              )}
            </div>
          </div>
        </section>
      </main>
    </div>
  )
}
