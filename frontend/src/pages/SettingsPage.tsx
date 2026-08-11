import { useState } from "react";
import { useApi } from "../lib/useApi";
import { api, roleAtLeast, ApiError } from "../api/client";
import { Panel, Button, Spinner } from "../components/ui";

interface LlmStatus { provider: string; model: string; reachable: boolean; note: string; }
interface Scenario { key: string; name: string; description: string; target: string; }

export default function SettingsPage() {
  const llm = useApi<LlmStatus>("/llm/status");
  const scenarios = useApi<Scenario[]>("/simulate/scenarios");
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const isOp = roleAtLeast("OPERATOR");

  async function trigger(key: string) {
    setBusy(key); setMsg(null);
    try {
      const r = await api.post<any>("/simulate", { scenario: key, duration_minutes: 30 });
      await api.post("/pipeline/run", {});
      setMsg(`Scenario ${key}: ${r.logs.accepted} logs, ${r.metrics.accepted} metrics ingested; pipeline run. Check Incidents.`);
    } catch (e) { setMsg(e instanceof ApiError ? e.message : String(e)); }
    finally { setBusy(null); }
  }

  return (
    <div className="flex flex-col gap-6">
      <h1 className="text-xl font-semibold">Settings</h1>
      {msg && <div className="rounded border border-signal/40 bg-signal/10 px-3 py-2 text-sm">{msg}</div>}

      <Panel title="LLM provider">
        {llm.loading ? <Spinner /> : (
          <div className="text-sm flex flex-col gap-1 font-mono">
            <div><span className="text-ink-dim">provider: </span>{llm.data?.provider}</div>
            <div><span className="text-ink-dim">reachable: </span><span className={llm.data?.reachable ? "text-ok" : "text-warn"}>{String(llm.data?.reachable)}</span></div>
            {llm.data?.note && <div className="text-ink-dim text-xs mt-1">{llm.data.note}</div>}
          </div>
        )}
      </Panel>

      <Panel title="Simulate incident scenarios">
        {!isOp && <div className="text-ink-dim text-sm mb-2">OPERATOR role required to trigger scenarios.</div>}
        {scenarios.loading ? <Spinner /> : (
          <div className="flex flex-col gap-2">
            {scenarios.data?.map((s) => (
              <div key={s.key} className="flex items-center justify-between rounded border border-line px-3 py-2">
                <div><div className="text-sm font-medium">{s.key} · {s.name}</div>
                  <div className="text-ink-dim text-xs">{s.description}</div></div>
                {isOp && <Button size="sm" variant="primary" disabled={!!busy} onClick={() => trigger(s.key)}>
                  {busy === s.key ? "running…" : "Trigger"}</Button>}
              </div>
            ))}
          </div>
        )}
      </Panel>

      <IntegrationsPanel isAdmin={roleAtLeast("ADMIN")} setMsg={setMsg} />
    </div>
  );
}

interface IntegrationStatus {
  analytics_enabled: boolean; analytics_configured: boolean; posthog_host: string;
  notifications_enabled: boolean; teams_configured: boolean;
}

function IntegrationsPanel({ isAdmin, setMsg }: { isAdmin: boolean; setMsg: (m: string) => void }) {
  const status = useApi<IntegrationStatus>("/analytics/status");
  const [testing, setTesting] = useState(false);

  async function sendTest() {
    setTesting(true); setMsg("");
    try {
      const r = await api.post<any>("/analytics/notifications/test", {});
      const chans = Object.entries(r.dispatched || {})
        .map(([c, ok]) => `${c}: ${ok ? "sent" : "failed"}`).join(", ");
      setMsg(`Test notification dispatched — ${chans}. If Teams is configured, check your channel.`);
    } catch (e) { setMsg(e instanceof ApiError ? e.message : String(e)); }
    finally { setTesting(false); }
  }

  const Dot = ({ on }: { on: boolean }) => (
    <span className={on ? "text-ok" : "text-ink-dim"}>{on ? "● configured" : "○ not configured"}</span>
  );

  return (
    <Panel title="Integrations (Teams & PostHog)">
      {status.loading ? <Spinner /> : (
        <div className="flex flex-col gap-3 text-sm">
          <div className="flex items-center justify-between rounded border border-line px-3 py-2">
            <div>
              <div className="font-medium">Microsoft Teams notifications</div>
              <div className="text-ink-dim text-xs">
                Enabled: {String(status.data?.notifications_enabled)} · <Dot on={!!status.data?.teams_configured} />
              </div>
            </div>
            {isAdmin && (
              <Button size="sm" variant="primary" disabled={testing} onClick={sendTest}>
                {testing ? "sending…" : "Send test notification"}
              </Button>
            )}
          </div>
          <div className="rounded border border-line px-3 py-2">
            <div className="font-medium">PostHog analytics</div>
            <div className="text-ink-dim text-xs">
              Enabled: {String(status.data?.analytics_enabled)} · <Dot on={!!status.data?.analytics_configured} />
              {" · "}host: <span className="font-mono">{status.data?.posthog_host}</span>
            </div>
          </div>
          <div className="text-ink-dim text-xs">
            Configure both in <span className="font-mono">.env</span> — see docs/INTEGRATIONS.md for click-by-click setup.
          </div>
        </div>
      )}
    </Panel>
  );
}
