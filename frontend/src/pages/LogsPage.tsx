import { useState } from "react";
import { useApi } from "../lib/useApi";
import { Paged } from "../api/client";
import { Panel, Spinner, Empty, Field, fmtTime } from "../components/ui";

interface LogRow { id: string; timestamp: string; service: string; severity: string; message: string; trace_id: string | null; }

export default function LogsPage() {
  const [service, setService] = useState("");
  const [severity, setSeverity] = useState("");
  const [q, setQ] = useState("");
  const params = new URLSearchParams({ limit: "100" });
  if (service) params.set("service", service);
  if (severity) params.set("severity", severity);
  if (q) params.set("q", q);
  const { data, loading } = useApi<Paged<LogRow>>(`/logs?${params}`, [service, severity, q]);
  const sevClass: Record<string, string> = { ERROR: "text-crit", CRITICAL: "text-crit", WARNING: "text-warn", INFO: "text-ink-dim", DEBUG: "text-ink-dim" };

  return (
    <div className="flex flex-col gap-6">
      <h1 className="text-xl font-semibold">Logs Explorer</h1>
      <Panel>
        <div className="flex gap-3 mb-4">
          <Field label="Service"><input value={service} onChange={(e) => setService(e.target.value)} placeholder="all"
            className="rounded border border-line bg-surface-0 px-2 py-1 text-sm w-40 outline-none focus:border-signal/50" /></Field>
          <Field label="Severity"><select value={severity} onChange={(e) => setSeverity(e.target.value)}
            className="rounded border border-line bg-surface-0 px-2 py-1 text-sm outline-none focus:border-signal/50">
            <option value="">all</option>{["DEBUG","INFO","WARNING","ERROR","CRITICAL"].map(s => <option key={s}>{s}</option>)}
          </select></Field>
          <Field label="Search"><input value={q} onChange={(e) => setQ(e.target.value)} placeholder="message text"
            className="rounded border border-line bg-surface-0 px-2 py-1 text-sm w-64 outline-none focus:border-signal/50" /></Field>
        </div>
        {loading ? <Spinner /> : !data?.items.length ? <Empty>No matching logs.</Empty> : (
          <div className="flex flex-col gap-0.5 font-mono text-xs max-h-[60vh] overflow-y-auto">
            {data.items.map((l) => (
              <div key={l.id} className="flex gap-3 px-2 py-1 hover:bg-surface-2 rounded">
                <span className="text-ink-dim shrink-0 w-28">{fmtTime(l.timestamp)}</span>
                <span className={`shrink-0 w-16 ${sevClass[l.severity]}`}>{l.severity}</span>
                <span className="shrink-0 w-40 text-signal">{l.service}</span>
                <span className="text-ink">{l.message}</span>
              </div>
            ))}
          </div>
        )}
      </Panel>
    </div>
  );
}
