import { useState } from "react";
import { useApi } from "../lib/useApi";
import { Paged } from "../api/client";
import { Panel, Spinner, Empty, Field } from "../components/ui";

interface MetricRow { id: string; timestamp: string; service: string; name: string; value: number; }

export default function MetricsPage() {
  const [service, setService] = useState("postgres");
  const [name, setName] = useState("db_connections");
  const params = new URLSearchParams({ limit: "500", order: "asc", service, name });
  const { data, loading } = useApi<Paged<MetricRow>>(`/metrics?${params}`, [service, name]);
  const values = data?.items.map((m) => m.value) ?? [];
  const max = Math.max(...values, 1), min = Math.min(...values, 0);
  const w = 900, h = 220, pad = 30;
  const pts = values.map((v, i) => {
    const x = pad + (i / Math.max(values.length - 1, 1)) * (w - 2 * pad);
    const y = h - pad - ((v - min) / Math.max(max - min, 1)) * (h - 2 * pad);
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  }).join(" ");

  return (
    <div className="flex flex-col gap-6">
      <h1 className="text-xl font-semibold">Metrics Explorer</h1>
      <Panel>
        <div className="flex gap-3 mb-4">
          <Field label="Service"><input value={service} onChange={(e) => setService(e.target.value)}
            className="rounded border border-line bg-surface-0 px-2 py-1 text-sm w-44 outline-none focus:border-signal/50" /></Field>
          <Field label="Metric"><input value={name} onChange={(e) => setName(e.target.value)}
            className="rounded border border-line bg-surface-0 px-2 py-1 text-sm w-52 outline-none focus:border-signal/50" /></Field>
        </div>
        {loading ? <Spinner /> : !values.length ? <Empty>No data for {service}/{name}.</Empty> : (
          <div>
            <svg viewBox={`0 0 ${w} ${h}`} className="w-full">
              <polyline points={pts} fill="none" stroke="var(--color-signal)" strokeWidth="1.5" />
              <text x={pad} y={16} className="fill-ink-dim" fontSize="11" fontFamily="monospace">max {max.toFixed(1)}</text>
              <text x={pad} y={h - 8} className="fill-ink-dim" fontSize="11" fontFamily="monospace">min {min.toFixed(1)}</text>
            </svg>
            <div className="text-ink-dim text-xs mt-2 font-mono">{values.length} points · latest {values[values.length-1]?.toFixed(1)}</div>
          </div>
        )}
      </Panel>
    </div>
  );
}
