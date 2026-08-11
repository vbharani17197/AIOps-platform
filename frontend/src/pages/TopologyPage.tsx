import { useApi } from "../lib/useApi";
import { Panel, Spinner } from "../components/ui";

interface Topo { nodes: { name: string; display_name: string; tier: string }[]; edges: { service: string; depends_on: string }[]; }
const tierY: Record<string, number> = { edge: 80, application: 220, datastore: 360 };
const tierColor: Record<string, string> = { edge: "var(--color-signal)", application: "var(--color-ink)", datastore: "var(--color-warn)" };

export default function TopologyPage() {
  const { data, loading } = useApi<Topo>("/topology");
  if (loading) return <Spinner />;
  const nodes = data?.nodes ?? [];
  const byTier: Record<string, typeof nodes> = {};
  nodes.forEach((n) => (byTier[n.tier] ??= []).push(n));
  const pos: Record<string, { x: number; y: number }> = {};
  Object.entries(byTier).forEach(([tier, ns]) => {
    ns.forEach((n, i) => { pos[n.name] = { x: 120 + i * 150, y: tierY[tier] ?? 220 }; });
  });
  const W = Math.max(...Object.values(pos).map(p => p.x), 300) + 140;

  return (
    <div className="flex flex-col gap-6">
      <h1 className="text-xl font-semibold">Service Topology</h1>
      <Panel>
        <svg viewBox={`0 0 ${W} 440`} className="w-full">
          {data?.edges.map((e, i) => {
            const a = pos[e.service], b = pos[e.depends_on];
            if (!a || !b) return null;
            return <line key={i} x1={a.x} y1={a.y} x2={b.x} y2={b.y} stroke="var(--color-line)" strokeWidth="1.5" />;
          })}
          {nodes.map((n) => {
            const p = pos[n.name];
            return (
              <g key={n.name}>
                <circle cx={p.x} cy={p.y} r="8" fill={tierColor[n.tier]} />
                <text x={p.x} y={p.y - 14} textAnchor="middle" fontSize="12" fontFamily="monospace" className="fill-ink">{n.name}</text>
              </g>
            );
          })}
        </svg>
        <div className="flex gap-4 mt-3 text-xs text-ink-dim">
          {Object.entries(tierColor).map(([t, c]) => (
            <span key={t} className="flex items-center gap-1.5"><span className="inline-block w-2.5 h-2.5 rounded-full" style={{ background: c }} />{t}</span>
          ))}
        </div>
      </Panel>
    </div>
  );
}
