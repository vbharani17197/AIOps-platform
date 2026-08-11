import { Outlet, NavLink, useNavigate } from "react-router-dom";
import { getUser, logout } from "../api/client";

const NAV = [
  ["/", "Overview"], ["/incidents", "Incidents"], ["/alerts", "Alerts"],
  ["/anomalies", "Anomalies"], ["/logs", "Logs"], ["/metrics", "Metrics"],
  ["/topology", "Topology"], ["/knowledge", "Knowledge Base"],
  ["/evaluation", "Evaluation"], ["/settings", "Settings"],
];

export default function Shell() {
  const user = getUser();
  const nav = useNavigate();
  return (
    <div className="min-h-screen flex">
      <aside className="w-52 shrink-0 border-r border-line bg-surface-1 flex flex-col">
        <div className="p-4 border-b border-line">
          <div className="font-mono text-signal text-sm tracking-widest">AIOPS</div>
          <div className="text-ink-dim text-xs mt-0.5">Incident Intelligence</div>
        </div>
        <nav className="flex-1 flex flex-col gap-0.5 p-2 text-sm overflow-y-auto">
          {NAV.map(([to, label]) => (
            <NavLink key={to} to={to} end={to === "/"}
              className={({ isActive }) =>
                `rounded px-3 py-1.5 ${isActive ? "bg-surface-2 text-ink" : "text-ink-dim hover:text-ink"}`}>
              {label}
            </NavLink>
          ))}
        </nav>
        <div className="border-t border-line p-3 text-xs">
          <div className="text-ink">{user?.username}</div>
          <div className="text-signal font-mono">{user?.role}</div>
          <button onClick={() => { logout(); nav("/"); }}
            className="mt-2 text-ink-dim hover:text-crit">Sign out</button>
        </div>
      </aside>
      <main className="flex-1 overflow-y-auto h-screen"><div className="p-6 max-w-7xl">
        <Outlet />
      </div></main>
    </div>
  );
}
