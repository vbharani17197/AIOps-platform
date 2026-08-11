import { Link } from "react-router-dom";
import { useApi } from "../lib/useApi";
import { Incident, Paged } from "../api/client";
import { Panel, SeverityBadge, StatusText, Spinner, Empty, timeAgo } from "../components/ui";

export default function IncidentsPage() {
  const { data, loading } = useApi<Paged<Incident>>("/incidents?limit=100");
  return (
    <div className="flex flex-col gap-6">
      <h1 className="text-xl font-semibold">Incidents</h1>
      <Panel>
        {loading ? <Spinner /> : !data?.items.length ? <Empty>No incidents yet — trigger a scenario from Settings.</Empty> : (
          <table className="w-full text-sm">
            <thead><tr className="text-ink-dim text-xs uppercase text-left border-b border-line">
              <th className="pb-2 font-medium">Incident</th><th className="pb-2 font-medium">Severity</th>
              <th className="pb-2 font-medium">Status</th><th className="pb-2 font-medium">Origin</th>
              <th className="pb-2 font-medium">Services</th><th className="pb-2 font-medium">Detected</th>
            </tr></thead>
            <tbody>
              {data.items.map((i) => (
                <tr key={i.id} className="border-b border-line/50 hover:bg-surface-2">
                  <td className="py-2.5"><Link to={`/incidents/${i.id}`} className="text-signal hover:underline">{i.title}</Link></td>
                  <td><SeverityBadge severity={i.severity} /></td>
                  <td><StatusText status={i.status} /></td>
                  <td className="font-mono text-xs">{i.suspected_origin ?? "—"}</td>
                  <td className="text-ink-dim text-xs">{i.affected_services.length}</td>
                  <td className="text-ink-dim text-xs">{timeAgo(i.detected_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Panel>
    </div>
  );
}
