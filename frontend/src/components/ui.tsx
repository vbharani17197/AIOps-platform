import { ReactNode } from "react";
import { Severity } from "../api/client";

const sevColor: Record<string, string> = {
  CRITICAL: "text-crit border-crit/40 bg-crit/10",
  HIGH: "text-crit border-crit/30 bg-crit/5",
  MEDIUM: "text-warn border-warn/40 bg-warn/10",
  LOW: "text-ink-dim border-line bg-surface-2",
};
const statusColor: Record<string, string> = {
  OPEN: "text-crit", INVESTIGATING: "text-warn", MITIGATING: "text-warn",
  RESOLVED: "text-ok", CLOSED: "text-ink-dim",
  up: "text-ok", ok: "text-ok", down: "text-crit", degraded: "text-warn",
  CORRELATED: "text-signal", SUPPRESSED: "text-ink-dim", PROPOSED: "text-warn",
  APPROVED: "text-signal", EXECUTED: "text-ok", REJECTED: "text-ink-dim",
  FAILED: "text-crit", SUCCEEDED: "text-ok", RUNNING: "text-warn", ROLLED_BACK: "text-ink-dim",
};

export function SeverityBadge({ severity }: { severity: Severity | string }) {
  return (
    <span className={`inline-block rounded border px-2 py-0.5 text-xs font-mono ${sevColor[severity] ?? sevColor.LOW}`}>
      {severity}
    </span>
  );
}

export function StatusText({ status }: { status: string }) {
  return <span className={`font-mono text-sm ${statusColor[status] ?? "text-ink"}`}>{status}</span>;
}

export function Panel({ title, children, right }: { title?: string; children: ReactNode; right?: ReactNode }) {
  return (
    <section className="rounded-lg border border-line bg-surface-1">
      {title && (
        <header className="flex items-center justify-between border-b border-line px-4 py-2.5">
          <h2 className="text-sm font-semibold tracking-wide text-ink">{title}</h2>
          {right}
        </header>
      )}
      <div className="p-4">{children}</div>
    </section>
  );
}

export function Button({ children, onClick, variant = "default", disabled, size = "md" }: {
  children: ReactNode; onClick?: () => void; variant?: "default" | "primary" | "danger" | "ghost";
  disabled?: boolean; size?: "sm" | "md";
}) {
  const styles: Record<string, string> = {
    default: "border border-line bg-surface-2 text-ink hover:border-signal/50",
    primary: "bg-signal/20 border border-signal/50 text-signal hover:bg-signal/30",
    danger: "bg-crit/15 border border-crit/40 text-crit hover:bg-crit/25",
    ghost: "text-ink-dim hover:text-ink",
  };
  return (
    <button onClick={onClick} disabled={disabled}
      className={`rounded font-medium transition-colors disabled:opacity-40 disabled:cursor-not-allowed
        ${size === "sm" ? "px-2.5 py-1 text-xs" : "px-3.5 py-1.5 text-sm"} ${styles[variant]}`}>
      {children}
    </button>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="py-8 text-center text-sm text-ink-dim">{children}</div>;
}

export function Spinner() {
  return <div className="py-8 text-center text-sm text-ink-dim font-mono">loading…</div>;
}

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="flex flex-col gap-1 text-sm">
      <span className="text-ink-dim text-xs uppercase tracking-wide">{label}</span>
      {children}
    </label>
  );
}

export function AiBadge() {
  return (
    <span className="inline-flex items-center gap-1 rounded border border-signal/40 bg-signal/10 px-2 py-0.5 text-xs font-mono text-signal">
      ● AI-GENERATED ANALYSIS
    </span>
  );
}

export function timeAgo(iso: string): string {
  const s = Math.floor((Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
}

export function fmtTime(iso: string): string {
  return new Date(iso).toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}
