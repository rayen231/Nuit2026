import { useCallback, useEffect, useState } from "react";
import { api, type Doc } from "./api";
import { Assistant } from "./components/Assistant";
import { DocumentView } from "./components/DocumentView";
import { History } from "./components/History";
import { Review } from "./components/Review";
import { Sidebar } from "./components/Sidebar";
import { Empty } from "./components/ui";

type Tab = "assistant" | "review" | "document" | "history";
const TABS: [Tab, string][] = [["assistant", "Assistant"], ["review", "Relecture"], ["document", "Document"], ["history", "Historique"]];

export default function App() {
  const [docs, setDocs] = useState<Doc[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>("assistant");
  const [refreshKey, setRefreshKey] = useState(0);
  const [viewVersion, setViewVersion] = useState<number | null>(null);
  const [pending, setPending] = useState(0);
  const [health, setHealth] = useState<{ gemini: boolean; groq: boolean } | null>(null);
  const [offline, setOffline] = useState(false);

  const loadDocs = useCallback(async () => {
    try { setDocs(await api.documents()); setOffline(false); } catch { setOffline(true); }
  }, []);
  const changed = useCallback(() => { setRefreshKey((k) => k + 1); void loadDocs(); }, [loadDocs]);

  useEffect(() => { void loadDocs(); api.health().then((h) => setHealth(h.providers)).catch(() => setOffline(true)); }, [loadDocs]);
  useEffect(() => { setViewVersion(null); }, [selected]);
  useEffect(() => {
    if (!selected) { setPending(0); return; }
    void api.proposals(selected).then((p) => setPending(p.filter((x) => x.status === "pending_review" || x.status === "approved").length)).catch(() => undefined);
  }, [selected, refreshKey]);

  const doc = docs.find((d) => d.id === selected) ?? null;

  return (
    <div className="app">
      <Sidebar docs={docs} selected={selected} health={health} onSelect={(id) => { setSelected(id); setTab("assistant"); }}
        onUploaded={(d) => { setDocs((x) => [d, ...x]); setSelected(d.id); setTab("assistant"); }} />
      <main>
        {offline && <div className="error banner">Backend injoignable. Lancez <code>uv run uvicorn app.main:app</code> dans backend/.</div>}
        {!doc ? <Empty><h2>Bienvenue dans DocAgent</h2><p>Importez un document ou sélectionnez-en un pour lancer l'analyse par les agents.</p></Empty> : (
          <>
            <header className="topbar">
              <div><h1>{doc.title ?? doc.name}</h1><small className="muted">{doc.name} · version {doc.current_version}</small></div>
              <nav className="tabs">
                {TABS.map(([k, label]) => (
                  <button key={k} className={tab === k ? "on" : ""} onClick={() => setTab(k)}>
                    {label}{k === "review" && pending > 0 && <span className="count">{pending}</span>}
                  </button>
                ))}
              </nav>
            </header>
            <section className="panel">
              {tab === "assistant" && <Assistant key={doc.id} doc={doc} docs={docs} onChanged={changed} />}
              {tab === "review" && <Review doc={doc} docs={docs} refreshKey={refreshKey} onChanged={changed} />}
              {tab === "document" && <DocumentView doc={doc} version={viewVersion} onVersion={setViewVersion} refreshKey={refreshKey} />}
              {tab === "history" && <History doc={doc} refreshKey={refreshKey} onChanged={changed} onView={(v) => { setViewVersion(v); setTab("document"); }} />}
            </section>
          </>
        )}
      </main>
    </div>
  );
}
