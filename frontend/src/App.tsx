import { useEffect, useState } from "react";
import { Routes, Route } from "react-router-dom";
import { isAuthed, onAuthChange } from "./api/client";
import Shell from "./components/Shell";
import LoginPage from "./pages/LoginPage";
import OverviewPage from "./pages/OverviewPage";
import IncidentsPage from "./pages/IncidentsPage";
import IncidentDetailPage from "./pages/IncidentDetailPage";
import AlertsPage from "./pages/AlertsPage";
import AnomaliesPage from "./pages/AnomaliesPage";
import LogsPage from "./pages/LogsPage";
import MetricsPage from "./pages/MetricsPage";
import TopologyPage from "./pages/TopologyPage";
import KnowledgePage from "./pages/KnowledgePage";
import EvaluationPage from "./pages/EvaluationPage";
import SettingsPage from "./pages/SettingsPage";

export default function App() {
  const [authed, setAuthed] = useState(isAuthed());
  useEffect(() => { const off = onAuthChange(() => setAuthed(isAuthed())); return () => { off(); }; }, []);
  if (!authed) return <LoginPage />;
  return (
    <Routes>
      <Route element={<Shell />}>
        <Route index element={<OverviewPage />} />
        <Route path="incidents" element={<IncidentsPage />} />
        <Route path="incidents/:id" element={<IncidentDetailPage />} />
        <Route path="alerts" element={<AlertsPage />} />
        <Route path="anomalies" element={<AnomaliesPage />} />
        <Route path="logs" element={<LogsPage />} />
        <Route path="metrics" element={<MetricsPage />} />
        <Route path="topology" element={<TopologyPage />} />
        <Route path="knowledge" element={<KnowledgePage />} />
        <Route path="evaluation" element={<EvaluationPage />} />
        <Route path="settings" element={<SettingsPage />} />
      </Route>
    </Routes>
  );
}
