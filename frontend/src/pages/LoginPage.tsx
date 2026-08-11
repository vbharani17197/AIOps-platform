import { useState } from "react";
import { login } from "../api/client";
import { Button, Field } from "../components/ui";

export default function LoginPage() {
  const [username, setUsername] = useState("operator");
  const [password, setPassword] = useState("operator_dev_password");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit() {
    setBusy(true); setError(null);
    try { await login(username, password); }
    catch (e) { setError(String(e instanceof Error ? e.message : e)); }
    finally { setBusy(false); }
  }

  return (
    <div className="min-h-screen flex items-center justify-center">
      <div className="w-80 rounded-lg border border-line bg-surface-1 p-6">
        <div className="font-mono text-signal tracking-widest">AIOPS</div>
        <div className="text-ink-dim text-xs mb-6">Incident Intelligence Platform</div>
        <div className="flex flex-col gap-3">
          <Field label="Username">
            <input value={username} onChange={(e) => setUsername(e.target.value)}
              className="rounded border border-line bg-surface-0 px-3 py-1.5 text-sm outline-none focus:border-signal/50" />
          </Field>
          <Field label="Password">
            <input type="password" value={password} onChange={(e) => setPassword(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && submit()}
              className="rounded border border-line bg-surface-0 px-3 py-1.5 text-sm outline-none focus:border-signal/50" />
          </Field>
          {error && <div className="text-crit text-xs">{error}</div>}
          <Button variant="primary" onClick={submit} disabled={busy}>
            {busy ? "Signing in…" : "Sign in"}
          </Button>
          <div className="text-ink-dim text-xs mt-1">
            Dev logins: viewer / operator / admin (password: &lt;role&gt;_dev_password)
          </div>
        </div>
      </div>
    </div>
  );
}
