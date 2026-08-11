import { useState } from "react";
import { useApi } from "../lib/useApi";
import { api, roleAtLeast, ApiError } from "../api/client";
import { Panel, Button, Spinner, Empty } from "../components/ui";

interface RunResult {
  run_id: string; status: string; summary: { cases: number; passed: number; failed: number; pass_rate: number };
  finished_at: string | null; results: any[];
}

export default function EvaluationPage() {
  const { data, loading, reload } = useApi<RunResult>("/evaluation/results");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const isAdmin = roleAtLeast("ADMIN");

  async function run() {
    setBusy(true); setErr(null);
    try { await api.post("/evaluation/run"); reload(); }
    catch (e) { setErr(e instanceof ApiError ? e.message : String(e)); }
    finally { setBusy(false); }
  }

  return (
    <div className="flex flex-col gap-6">
      <div className="flex items-center justify-between">
        <h1 className="text-xl font-semibold">Evaluation</h1>
        {isAdmin && <Button variant="primary" onClick={run} disabled={busy}>{busy ? "Running (~30s)…" : "Run golden dataset"}</Button>}
      </div>
      {err && <div className="rounded border border-crit/40 bg-crit/10 px-3 py-2 text-sm text-crit">{err}</div>}

      {loading ? <Spinner /> : !data ? <Empty>No evaluation runs yet. {isAdmin ? "Run the golden dataset above." : "Ask an admin to run it, or use `make evaluate`."}</Empty> : (
        <>
          <div className="grid grid-cols-4 gap-4">
            <Stat label="Cases" value={data.summary.cases} />
            <Stat label="Passed" value={data.summary.passed} tone="ok" />
            <Stat label="Failed" value={data.summary.failed} tone={data.summary.failed ? "crit" : "ok"} />
            <Stat label="Pass rate" value={`${Math.round(data.summary.pass_rate * 100)}%`}
              tone={data.summary.pass_rate === 1 ? "ok" : "warn"} />
          </div>

          {data.results.map((r) => (
            <Panel key={r.scenario} title={`Scenario ${r.scenario} — ${r.description ?? ""}`}
              right={<span className={`font-mono text-xs ${r.passed ? "text-ok" : "text-crit"}`}>{r.passed ? "PASS" : "FAIL"}</span>}>
              <div className="grid grid-cols-5 gap-3 text-xs">
                {Object.entries(r.stages ?? {}).map(([stage, detail]: [string, any]) => (
                  <div key={stage} className={`rounded border px-3 py-2 ${detail.passed ? "border-ok/30 bg-ok/5" : "border-crit/30 bg-crit/5"}`}>
                    <div className="flex items-center justify-between mb-1">
                      <span className="uppercase text-ink-dim">{stage}</span>
                      <span className={detail.passed ? "text-ok" : "text-crit"}>{detail.passed ? "✓" : "✗"}</span>
                    </div>
                    <StageDetail stage={stage} detail={detail} />
                  </div>
                ))}
              </div>
            </Panel>
          ))}
        </>
      )}
    </div>
  );
}

function StageDetail({ stage, detail }: { stage: string; detail: any }) {
  const rows: [string, string][] = [];
  if (stage === "anomaly") { rows.push(["recall", detail.recall], ["signals", detail.required_signals_found]); }
  if (stage === "correlation") { rows.push(["origin", detail.suspected_origin], ["services", detail.service_count]); }
  if (stage === "retrieval") { rows.push(["runbook", detail.runbooks?.["mrr"] != null ? `MRR ${detail.runbooks.mrr}` : "—"], ["incident", detail.incidents?.mrr != null ? `MRR ${detail.incidents.mrr}` : "—"]); }
  if (stage === "rca") { rows.push(["category", String(detail.category_correct)], ["grounded", String(detail.citation_grounded)]); }
  if (stage === "remediation") { rows.push(["approval", String(detail.all_require_approval)], ["count", detail.count]); }
  return (
    <div className="flex flex-col gap-0.5 font-mono text-ink-dim">
      {rows.map(([k, v]) => <div key={k}>{k}: <span className="text-ink">{String(v)}</span></div>)}
    </div>
  );
}

function Stat({ label, value, tone }: { label: string; value: number | string; tone?: string }) {
  const c = tone === "crit" ? "text-crit" : tone === "ok" ? "text-ok" : tone === "warn" ? "text-warn" : "text-ink";
  return (
    <div className="rounded-lg border border-line bg-surface-1 p-4">
      <div className="text-ink-dim text-xs uppercase tracking-wide">{label}</div>
      <div className={`text-2xl font-semibold mt-1 ${c}`}>{value}</div>
    </div>
  );
}
