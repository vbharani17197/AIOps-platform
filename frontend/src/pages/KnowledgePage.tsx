import { useState } from "react";
import { useApi } from "../lib/useApi";
import { api, Paged } from "../api/client";
import { Panel, Spinner, Empty, Button, Field } from "../components/ui";

interface Doc { id: string; ref: string; title: string; doc_type: string; flagged: boolean; indexed: boolean; tags: string[]; }
interface Chunk { doc_ref: string; doc_title: string; text: string; semantic_score: number | null; keyword_rank: number | null; citation: string; }

export default function KnowledgePage() {
  const docs = useApi<Paged<Doc>>("/knowledge/documents?limit=100");
  const [q, setQ] = useState("");
  const [results, setResults] = useState<Chunk[] | null>(null);
  const [busy, setBusy] = useState(false);

  async function search() {
    if (!q) return;
    setBusy(true);
    try { setResults(await api.post<Chunk[]>("/knowledge/search", { query: q, top_k: 5 })); }
    finally { setBusy(false); }
  }

  return (
    <div className="flex flex-col gap-6">
      <h1 className="text-xl font-semibold">Knowledge Base</h1>
      <Panel title="Retrieval test">
        <div className="flex items-end gap-2">
          <Field label="Query"><input value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === "Enter" && search()}
            placeholder="e.g. database connection pool exhausted"
            className="rounded border border-line bg-surface-0 px-3 py-1.5 text-sm w-96 outline-none focus:border-signal/50" /></Field>
          <Button variant="primary" onClick={search} disabled={busy}>{busy ? "…" : "Search"}</Button>
        </div>
        {results && (results.length === 0 ? <div className="mt-3 text-sm text-ink-dim">No results above the relevance threshold.</div> : (
          <div className="mt-3 flex flex-col gap-2">
            {results.map((c, i) => (
              <div key={i} className="rounded border border-line px-3 py-2">
                <div className="flex justify-between"><span className="font-mono text-xs text-signal">{c.citation}</span>
                  <span className="text-ink-dim text-xs">sim {c.semantic_score?.toFixed(2) ?? "—"} · kw {c.keyword_rank ?? "—"}</span></div>
                <div className="text-ink-dim text-xs mt-1 line-clamp-2">{c.text.slice(0, 240)}…</div>
              </div>
            ))}
          </div>
        ))}
      </Panel>
      <Panel title="Documents">
        {docs.loading ? <Spinner /> : !docs.data?.items.length ? <Empty>No documents. Run `make seed`.</Empty> : (
          <table className="w-full text-sm">
            <thead><tr className="text-ink-dim text-xs uppercase text-left border-b border-line">
              <th className="pb-2 font-medium">Ref</th><th className="pb-2 font-medium">Title</th>
              <th className="pb-2 font-medium">Type</th><th className="pb-2 font-medium">Status</th>
            </tr></thead>
            <tbody>
              {docs.data.items.map((d) => (
                <tr key={d.id} className="border-b border-line/50">
                  <td className="py-2 font-mono text-xs text-signal">{d.ref}</td>
                  <td>{d.title}</td>
                  <td className="text-ink-dim text-xs">{d.doc_type}</td>
                  <td>{d.flagged ? <span className="text-crit text-xs">flagged</span> : d.indexed ? <span className="text-ok text-xs">indexed</span> : <span className="text-ink-dim text-xs">—</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Panel>
    </div>
  );
}
