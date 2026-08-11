import { useParams } from "react-router-dom";
import { useState, useEffect } from "react";
import { useApi } from "../lib/useApi";
import { api, ApiError, Incident, Alert, Anomaly, roleAtLeast } from "../api/client";
import { Panel, SeverityBadge, StatusText, Button, Spinner, Empty, AiBadge, timeAgo, fmtTime } from "../components/ui";

interface Detail extends Incident { alerts: Alert[]; }
interface Evidence {
  alerts: Alert[]; anomalies: Anomaly[];
  logs: { id: string; timestamp: string; service: string; severity: string; message: string; trace_id: string | null }[];
  metric_evidence: Record<string, Record<string, { observed_max: number; baseline: number; expected_upper: number }>>;
  dependency_context: { affected_services: string[]; suspected_origin: string | null; edges: { service: string; depends_on: string }[] };
}
interface TimelineEvent { timestamp: string; type: string; summary: string; }
interface RetrievedChunk { doc_ref: string; doc_title: string; text: string; semantic_score: number | null; citation: string; }
interface Analyses {
  summary: { content: any; provider: string; unverified_citations: string[]; created_at: string } | null;
  rca: { content: any; provider: string; created_at: string } | null;
  recommendation: { content: any; provider: string } | null;
  recommendations: Rec[];
}
interface Rec {
  id: string; title: string; description: string; reason: string; supporting_evidence: string[];
  risk_level: string; requires_approval: boolean; validation_steps: string[]; rollback_steps: string[];
  status: string; status_reason: string; decided_by: string | null;
}

export default function IncidentDetailPage() {
  const { id } = useParams();
  const incident = useApi<Detail>(`/incidents/${id}`);
  const timeline = useApi<TimelineEvent[]>(`/incidents/${id}/timeline`);
  const evidence = useApi<Evidence>(`/incidents/${id}/evidence`);
  const analysis = useApi<Analyses>(`/incidents/${id}/analysis`);
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);

  if (incident.loading) return <Spinner />;
  if (incident.error || !incident.data) return <Empty>Incident not found.</Empty>;
  const inc = incident.data;

  async function run(kind: "summarize" | "rca" | "recommendations") {
    setBusy(kind); setMsg(null);
    try { await api.post(`/incidents/${id}/${kind}`); analysis.reload(); timeline.reload(); }
    catch (e) { setMsg(e instanceof ApiError ? e.message : String(e)); }
    finally { setBusy(null); }
  }
  async function retrieve() {
    setBusy("retrieve"); setMsg(null);
    try { await api.post(`/incidents/${id}/retrieve`); knowledge.reload(); }
    catch (e) { setMsg(e instanceof ApiError ? e.message : String(e)); }
    finally { setBusy(null); }
  }
  async function transition(status: string) {
    setBusy(status);
    try { await api.post(`/incidents/${id}/status`, { status }); incident.reload(); timeline.reload(); }
    catch (e) { setMsg(e instanceof ApiError ? e.message : String(e)); }
    finally { setBusy(null); }
  }
  const knowledge = useApi<{ query: string; similar_incidents: RetrievedChunk[]; runbooks: RetrievedChunk[] }>(null);
  const isOp = roleAtLeast("OPERATOR");

  return (
    <div className="flex flex-col gap-5">
      {/* Header */}
      <div className="flex items-start justify-between gap-4">
        <div>
          <div className="flex items-center gap-3">
            <SeverityBadge severity={inc.severity} />
            <StatusText status={inc.status} />
            <span className="text-ink-dim text-xs">{inc.environment}</span>
          </div>
          <h1 className="text-xl font-semibold mt-2">{inc.title}</h1>
          <div className="text-ink-dim text-sm mt-1">
            origin <span className="font-mono text-ink">{inc.suspected_origin ?? "unknown"}</span>
            {" · "}started {timeAgo(inc.started_at)} · {inc.affected_services.length} services affected
          </div>
        </div>
        {isOp && (
          <div className="flex gap-2 shrink-0">
            {["INVESTIGATING", "MITIGATING", "RESOLVED", "CLOSED"].map((s) => (
              <Button key={s} size="sm" variant="ghost" disabled={busy === s} onClick={() => transition(s)}>{s}</Button>
            ))}
          </div>
        )}
      </div>
      {msg && <div className="rounded border border-crit/40 bg-crit/10 px-3 py-2 text-sm text-crit">{msg}</div>}

      <div className="grid grid-cols-3 gap-5">
        <div className="col-span-2 flex flex-col gap-5">
          {/* AI actions */}
          {isOp && (
            <Panel title="AI Analysis">
              <div className="flex gap-2 flex-wrap">
                <Button variant="primary" size="sm" disabled={!!busy} onClick={() => run("summarize")}>{busy === "summarize" ? "…" : "Generate summary"}</Button>
                <Button variant="primary" size="sm" disabled={!!busy} onClick={() => run("rca")}>{busy === "rca" ? "…" : "Run RCA"}</Button>
                <Button variant="primary" size="sm" disabled={!!busy} onClick={() => run("recommendations")}>{busy === "recommendations" ? "…" : "Recommend remediation"}</Button>
                <Button size="sm" disabled={!!busy} onClick={retrieve}>{busy === "retrieve" ? "…" : "Retrieve knowledge"}</Button>
              </div>
            </Panel>
          )}

          {/* Summary */}
          {analysis.data?.summary && <SummaryCard s={analysis.data.summary} incidentId={id!} onFeedback={() => setMsg("Feedback recorded.")} />}
          {/* RCA */}
          {analysis.data?.rca && <RcaCard rca={analysis.data.rca} incidentId={id!} onFeedback={() => setMsg("Feedback recorded.")} />}
          {/* Recommendations */}
          {analysis.data?.recommendations?.length ? (
            <RecommendationsCard recs={analysis.data.recommendations} onChange={() => { analysis.reload(); timeline.reload(); }} setMsg={setMsg} />
          ) : null}

          {/* Retrieved knowledge */}
          {knowledge.data && (
            <Panel title="Retrieved Knowledge (RAG)">
              <div className="text-ink-dim text-xs mb-2 font-mono">query: {knowledge.data.query.slice(0, 120)}…</div>
              {[["Similar incidents", knowledge.data.similar_incidents], ["Runbooks", knowledge.data.runbooks]].map(([label, chunks]) => (
                <div key={label as string} className="mb-3">
                  <div className="text-xs uppercase text-ink-dim mb-1">{label as string}</div>
                  {(chunks as RetrievedChunk[]).map((c, i) => (
                    <div key={i} className="rounded border border-line px-3 py-2 mb-1.5">
                      <div className="flex justify-between"><span className="font-mono text-xs text-signal">{c.citation}</span>
                        <span className="text-ink-dim text-xs">sim {c.semantic_score?.toFixed(2) ?? "—"}</span></div>
                      <div className="text-ink-dim text-xs mt-1 line-clamp-2">{c.text.slice(0, 220)}…</div>
                    </div>
                  ))}
                </div>
              ))}
            </Panel>
          )}

          {/* Correlated alerts */}
          <Panel title={`Correlated Alerts (${inc.alerts.length})`}>
            <div className="flex flex-col gap-1.5">
              {inc.alerts.map((a) => (
                <div key={a.id} className="flex items-center justify-between rounded border border-line px-3 py-2 text-sm">
                  <span className="truncate">{a.title}</span>
                  <div className="flex items-center gap-2 shrink-0"><span className="text-ink-dim text-xs">×{a.count}</span><SeverityBadge severity={a.severity} /></div>
                </div>
              ))}
            </div>
          </Panel>

          {/* Evidence: anomalies + logs */}
          <Panel title="Supporting Evidence">
            {evidence.loading ? <Spinner /> : (
              <div className="flex flex-col gap-4">
                <div>
                  <div className="text-xs uppercase text-ink-dim mb-1.5">Anomalies ({evidence.data?.anomalies.length})</div>
                  <div className="flex flex-col gap-1">
                    {evidence.data?.anomalies.slice(0, 8).map((a) => (
                      <div key={a.id} className="text-xs font-mono text-ink-dim px-2 py-1 rounded bg-surface-2">
                        <span className="text-signal">{a.service}/{a.metric_name}</span> — {a.explanation}
                      </div>
                    ))}
                  </div>
                </div>
                <div>
                  <div className="text-xs uppercase text-ink-dim mb-1.5">Log evidence ({evidence.data?.logs.length})</div>
                  <div className="flex flex-col gap-0.5 max-h-52 overflow-y-auto">
                    {evidence.data?.logs.slice(0, 20).map((l) => (
                      <div key={l.id} className="text-xs font-mono flex gap-2">
                        <span className="text-ink-dim shrink-0">{fmtTime(l.timestamp)}</span>
                        <span className="text-signal shrink-0">{l.service}</span>
                        <span className="text-ink truncate">{l.message}</span>
                      </div>
                    ))}
                  </div>
                </div>
              </div>
            )}
          </Panel>
        </div>

        {/* Right column: timeline, correlation, dependency, audit */}
        <div className="flex flex-col gap-5">
          <Panel title="Why correlated">
            <ul className="flex flex-col gap-1.5 text-sm">
              {inc.correlation_reasons.map((r, i) => (
                <li key={i} className="flex gap-2 text-ink-dim"><span className="text-signal">•</span><span>{r}</span></li>
              ))}
            </ul>
          </Panel>

          <Panel title="Dependency context">
            {evidence.data && (
              <div className="text-xs font-mono flex flex-col gap-1">
                <div className="text-ink-dim mb-1">origin: <span className="text-crit">{evidence.data.dependency_context.suspected_origin}</span></div>
                {evidence.data.dependency_context.edges.map((e, i) => (
                  <div key={i} className="text-ink-dim">{e.service} <span className="text-ink">→</span> {e.depends_on}</div>
                ))}
              </div>
            )}
          </Panel>

          <Panel title="Timeline">
            {timeline.loading ? <Spinner /> : (
              <div className="flex flex-col gap-2">
                {timeline.data?.map((e, i) => (
                  <div key={i} className="flex gap-2 text-xs">
                    <span className="text-ink-dim shrink-0 w-24 font-mono">{fmtTime(e.timestamp)}</span>
                    <span className={`shrink-0 uppercase w-16 ${e.type === "audit" ? "text-signal" : e.type === "alert" ? "text-warn" : "text-ink-dim"}`}>{e.type}</span>
                    <span className="text-ink">{e.summary}</span>
                  </div>
                ))}
              </div>
            )}
          </Panel>
        </div>
      </div>
    </div>
  );
}

function FeedbackButtons({ target, targetId, incidentId, onDone }: { target: string; targetId: string; incidentId: string; onDone: () => void }) {
  return (
    <div className="flex gap-1.5 mt-3">
      {["HELPFUL", "NOT_HELPFUL", "INCORRECT", "IRRELEVANT"].map((r) => (
        <Button key={r} size="sm" variant="ghost" onClick={async () => {
          await api.post("/feedback", { incident_id: incidentId, target_type: target, target_id: targetId, rating: r });
          onDone();
        }}>{r.replace("_", " ").toLowerCase()}</Button>
      ))}
    </div>
  );
}

function SummaryCard({ s, incidentId, onFeedback }: { s: any; incidentId: string; onFeedback: () => void }) {
  const c = s.content;
  return (
    <Panel title="Incident Summary" right={<AiBadge />}>
      <div className="text-xs text-ink-dim mb-2 font-mono">provider: {s.provider}</div>
      <p className="text-sm mb-3">{c.executive_summary}</p>
      <p className="text-sm text-ink-dim mb-3">{c.technical_summary}</p>
      {c.customer_impact && <div className="text-sm mb-2"><span className="text-ink-dim">Customer impact: </span>{c.customer_impact}</div>}
      {c.key_evidence?.length ? <div className="text-xs mb-2"><span className="text-ink-dim">Evidence: </span>{c.key_evidence.join(", ")}</div> : null}
      {c.uncertainties?.length ? (
        <div className="rounded border border-warn/30 bg-warn/5 px-3 py-2 text-xs">
          <span className="text-warn uppercase">Uncertainties</span>
          <ul className="mt-1 flex flex-col gap-0.5 text-ink-dim">{c.uncertainties.map((u: string, i: number) => <li key={i}>• {u}</li>)}</ul>
        </div>
      ) : null}
      {s.unverified_citations?.length ? (
        <div className="mt-2 text-xs text-crit">⚠ {s.unverified_citations.length} unverified citation(s) removed from evidence.</div>
      ) : null}
      <FeedbackButtons target="SUMMARY" targetId={incidentId} incidentId={incidentId} onDone={onFeedback} />
    </Panel>
  );
}

function RcaCard({ rca, incidentId, onFeedback }: { rca: any; incidentId: string; onFeedback: () => void }) {
  const c = rca.content;
  if (c.insufficient_evidence) {
    return (
      <Panel title="Root Cause Analysis" right={<AiBadge />}>
        <div className="rounded border border-warn/30 bg-warn/5 px-3 py-2 text-sm">
          Insufficient evidence to determine a reliable root cause.
          {c.missing_information?.length ? <ul className="mt-1 text-xs text-ink-dim">{c.missing_information.map((m: string, i: number) => <li key={i}>• {m}</li>)}</ul> : null}
        </div>
      </Panel>
    );
  }
  return (
    <Panel title="Root Cause Analysis" right={<AiBadge />}>
      <div className="flex flex-col gap-3">
        {c.hypotheses?.map((h: any) => (
          <div key={h.rank} className="rounded border border-line px-3 py-2.5">
            <div className="flex items-center justify-between mb-1.5">
              <span className="text-sm font-medium">#{h.rank} {h.root_cause}</span>
              <span className="font-mono text-xs text-signal">{Math.round(h.confidence * 100)}% confidence</span>
            </div>
            <div className="h-1 rounded bg-surface-2 mb-2"><div className="h-1 rounded bg-signal" style={{ width: `${h.confidence * 100}%` }} /></div>
            <p className="text-xs text-ink-dim mb-2">{h.reasoning_summary}</p>
            {h.supporting_evidence?.length ? <div className="text-xs mb-1"><span className="text-ok">Supporting: </span><span className="text-ink-dim">{h.supporting_evidence.join(", ")}</span></div> : null}
            {h.contradicting_evidence?.length ? <div className="text-xs mb-1"><span className="text-crit">Contradicting: </span><span className="text-ink-dim">{h.contradicting_evidence.join(", ")}</span></div> : null}
            {h.recommended_validation_steps?.length ? <div className="text-xs text-ink-dim">Validate: {h.recommended_validation_steps.join("; ")}</div> : null}
          </div>
        ))}
      </div>
      <FeedbackButtons target="RCA" targetId={incidentId} incidentId={incidentId} onDone={onFeedback} />
    </Panel>
  );
}

function RecommendationsCard({ recs, onChange, setMsg }: { recs: Rec[]; onChange: () => void; setMsg: (m: string) => void }) {
  const isOp = roleAtLeast("OPERATOR");
  const [actions, setActions] = useState<{ action_id: string; risk_level: string; required_role: string; parameters: any }[]>([]);
  useEffect(() => {
    api.get<any[]>("/remediation/actions").then(setActions).catch(() => {});
  }, []);

  return (
    <Panel title="Remediation Recommendations" right={<AiBadge />}>
      <div className="text-xs text-ink-dim mb-3">
        <span className="font-mono text-warn">RECOMMENDED</span> — not executed. Every action requires explicit human approval.
      </div>
      <div className="flex flex-col gap-3">
        {recs.map((r) => (
          <RecRow key={r.id} rec={r} actions={actions} isOp={isOp} onChange={onChange} setMsg={setMsg} />
        ))}
      </div>
    </Panel>
  );
}

function RecRow({ rec, actions, isOp, onChange, setMsg }: { rec: Rec; actions: any[]; isOp: boolean; onChange: () => void; setMsg: (m: string) => void }) {
  const [actionId, setActionId] = useState("reset_demo_connection_pool");
  const [service, setService] = useState("postgres");
  const [busy, setBusy] = useState(false);
  const [exec, setExec] = useState<any>(null);

  async function approve() {
    setBusy(true);
    try { await api.post(`/remediation/${rec.id}/approve`, { action_id: actionId, parameters: { service } }); onChange(); }
    catch (e) { setMsg(e instanceof ApiError ? e.message : String(e)); }
    finally { setBusy(false); }
  }
  async function reject() {
    setBusy(true);
    try { await api.post(`/remediation/${rec.id}/reject`, { reason: "rejected via dashboard" }); onChange(); }
    catch (e) { setMsg(e instanceof ApiError ? e.message : String(e)); } finally { setBusy(false); }
  }
  async function execute() {
    setBusy(true);
    try { const r = await api.post<any>(`/remediation/${rec.id}/execute`, { environment: "production" }); setExec(r); onChange(); }
    catch (e) { setMsg(e instanceof ApiError ? e.message : String(e)); } finally { setBusy(false); }
  }

  return (
    <div className="rounded border border-line px-3 py-2.5">
      <div className="flex items-center justify-between mb-1">
        <span className="text-sm font-medium">{rec.title}</span>
        <div className="flex items-center gap-2">
          <SeverityBadge severity={rec.risk_level} /><StatusText status={rec.status} />
        </div>
      </div>
      <p className="text-xs text-ink-dim mb-1">{rec.description}</p>
      {rec.supporting_evidence?.length ? <div className="text-xs mb-1"><span className="text-ink-dim">Evidence: </span>{rec.supporting_evidence.join(", ")}</div> : null}
      {rec.validation_steps?.length ? <div className="text-xs text-ink-dim">Validate: {rec.validation_steps.join("; ")}</div> : null}

      {isOp && rec.status === "PROPOSED" && (
        <div className="flex items-end gap-2 mt-2 flex-wrap">
          <label className="text-xs flex flex-col gap-0.5"><span className="text-ink-dim">action</span>
            <select value={actionId} onChange={(e) => setActionId(e.target.value)} className="rounded border border-line bg-surface-0 px-2 py-1 text-xs">
              {(actions.length ? actions.map(a => a.action_id) : [actionId]).map((a) => <option key={a}>{a}</option>)}
            </select></label>
          <label className="text-xs flex flex-col gap-0.5"><span className="text-ink-dim">service</span>
            <input value={service} onChange={(e) => setService(e.target.value)} className="rounded border border-line bg-surface-0 px-2 py-1 text-xs w-32" /></label>
          <Button size="sm" variant="primary" disabled={busy} onClick={approve}>Approve</Button>
          <Button size="sm" variant="ghost" disabled={busy} onClick={reject}>Reject</Button>
        </div>
      )}
      {isOp && rec.status === "APPROVED" && (
        <div className="mt-2 flex items-center gap-2">
          <span className="text-xs text-signal">Approved by {rec.decided_by}</span>
          <Button size="sm" variant="danger" disabled={busy} onClick={execute}>Execute in sandbox</Button>
        </div>
      )}
      {exec && (
        <div className={`mt-2 rounded border px-3 py-2 text-xs ${exec.status === "SUCCEEDED" ? "border-ok/40 bg-ok/5" : "border-crit/40 bg-crit/5"}`}>
          <div className="font-mono">EXECUTED → {exec.status} ({exec.duration_ms}ms)</div>
          <div className="text-ink-dim mt-1">verification: {JSON.stringify(exec.verification?.checks ?? {})}</div>
        </div>
      )}
    </div>
  );
}
