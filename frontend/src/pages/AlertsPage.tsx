import { useApi } from "../lib/useApi";
import { Alert, Paged } from "../api/client";
import { Panel, SeverityBadge, StatusText, Spinner, Empty, timeAgo } from "../components/ui";

export default function AlertsPage() {
  const { data, loading } = useApi<Paged<Alert>>("/alerts?limit=100");
  return (
    <div className="flex flex-col gap-6">
      <h1 className="text-xl font-semibold">Alerts</h1>
      <Panel>
        {loading ? <Spinner /> : !data?.items.length ? <Empty>No alerts.</Empty> : (
          <table className="w-full text-sm">
            <thead><tr className="text-ink-dim text-xs uppercase text-left border-b border-line">
              <th className="pb-2 font-medium">Alert</th><th className="pb-2 font-medium">Service</th>
              <th className="pb-2 font-medium">Severity</th><th className="pb-2 font-medium">Status</th>
              <th className="pb-2 font-medium">Events</th><th className="pb-2 font-medium">Last seen</th>
            </tr></thead>
            <tbody>
              {data.items.map((a) => (
                <tr key={a.id} className="border-b border-line/50 hover:bg-surface-2">
                  <td className="py-2.5 max-w-md truncate">{a.title}</td>
                  <td className="font-mono text-xs">{a.service}</td>
                  <td><SeverityBadge severity={a.severity} /></td>
                  <td><StatusText status={a.status} /></td>
                  <td className="text-ink-dim">{a.count}</td>
                  <td className="text-ink-dim text-xs">{timeAgo(a.last_seen)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Panel>
    </div>
  );
}
