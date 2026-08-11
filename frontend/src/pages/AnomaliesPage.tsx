import { useApi } from "../lib/useApi";
import { Anomaly, Paged } from "../api/client";
import { Panel, SeverityBadge, Spinner, Empty } from "../components/ui";

export default function AnomaliesPage() {
  const { data, loading } = useApi<Paged<Anomaly>>("/anomalies?limit=100&min_score=1");
  return (
    <div className="flex flex-col gap-6">
      <h1 className="text-xl font-semibold">Anomalies</h1>
      <Panel>
        {loading ? <Spinner /> : !data?.items.length ? <Empty>No anomalies detected.</Empty> : (
          <div className="flex flex-col gap-2">
            {data.items.map((a) => (
              <div key={a.id} className="rounded border border-line px-3 py-2 text-sm">
                <div className="flex items-center justify-between">
                  <span className="font-mono text-xs">{a.service}/{a.metric_name}</span>
                  <div className="flex items-center gap-2">
                    <span className="text-ink-dim text-xs">{a.detector}</span>
                    <SeverityBadge severity={a.severity} />
                  </div>
                </div>
                <div className="text-ink-dim text-xs mt-1">{a.explanation}</div>
              </div>
            ))}
          </div>
        )}
      </Panel>
    </div>
  );
}
