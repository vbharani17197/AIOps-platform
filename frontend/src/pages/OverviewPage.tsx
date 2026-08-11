import { Link } from "react-router-dom";
import { useApi } from "../lib/useApi";
import { Health, Incident, Paged, Alert } from "../api/client";
import { Panel, SeverityBadge, StatusText, Spinner, timeAgo, Empty } from "../components/ui";

export default function OverviewPage() {
  const health = useApi<Health>("/health");
  const incidents = useApi<Paged<Incident>>("/incidents?limit=8");
  const alerts = useApi<Paged<Alert>>("/alerts?limit=8");

  const open = incidents.data?.items.filter((i) => !["RESOLVED", "CLOSED"].includes(i.status)) ?? [];

  return (
    <div className="flex flex-col gap-6">
      <h1 className="text-xl font-semibold">Overview</h1>
      <div className="grid grid-cols-4 gap-4">
        <Stat label="Open incidents" value={open.length} tone={open.length ? "crit" : "ok"} />
        <Stat label="Active alerts" value={alerts.data?.items.filter(a => a.status !== "RESOLVED").length ?? "—"} />
        <Stat label="Total incidents" value={incidents.data?.total ?? "—"} />
        <Stat label="System" value={health.data?.status ?? "—"}
          tone={health.data?.status === "ok" ? "ok" : "warn"} />
      </div>

      <div className="grid grid-cols-2 gap-6">
        <Panel title="Component health">
          {health.loading ? <Spinner /> : (
            <div className="flex flex-col divide-y divide-line">
              {Object.entries(health.data?.components ?? {}).map(([name, c]) => (
                <div key={name} className="flex justify-between py-2 font-mono text-sm">
                  <span>{name}</span><StatusText status={c.status} />
                </div>
              ))}
            </div>
          )}
        </Panel>
        <Panel title="Active incidents">
          {incidents.loading ? <Spinner /> : open.length === 0 ? <Empty>No active incidents</Empty> : (
            <div className="flex flex-col gap-2">
              {open.map((i) => (
                <Link key={i.id} to={`/incidents/${i.id}`}
                  className="flex items-center justify-between rounded border border-line px-3 py-2 hover:border-signal/40">
                  <div className="min-w-0">
                    <div className="truncate text-sm">{i.title}</div>
                    <div className="text-ink-dim text-xs">{timeAgo(i.detected_at)}</div>
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    <SeverityBadge severity={i.severity} /><StatusText status={i.status} />
                  </div>
                </Link>
              ))}
            </div>
          )}
        </Panel>
      </div>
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
