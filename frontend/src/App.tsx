import { useCallback, useEffect, useState } from "react";
import { api, type Doc } from "./api";
import { Assistant } from "./components/Assistant";
import { DocumentView } from "./components/DocumentView";
import { History } from "./components/History";
import { Journey } from "./components/Journey";
import { Onboarding, onboardingDone } from "./components/Onboarding";
import { Review } from "./components/Review";
import { Sidebar } from "./components/Sidebar";
import { Empty } from "./components/ui";
import { ToastProvider, useToast } from "./toast";
import { useProposals } from "./useProposals";

type Tab = "assistant" | "review" | "document" | "history";
const TABS: [Tab, string][] = [["assistant", "Assistant"], ["review", "Relecture"], ["document", "Document"], ["history", "Historique"]];
const DEMO_PROMPT = "Fais un audit complet de ce document (qualité, cohérence, complétude).";

function Workspace({ doc, docs, tab, setTab, refreshKey, changed, autoPrompt, usedPrompt }: {
  doc: Doc; docs: Doc[]; tab: Tab; setTab: (t: Tab) => void; refreshKey: number; changed: () => void; autoPrompt: string | null; usedPrompt: () => void;
}) {
  const ctl = useProposals(doc, refreshKey, changed);
  const [viewVersion, setViewVersion] = useState<number | null>(null);
  const [state, setState] = useState({ hasChat: false, running: false });
  const open = ctl.proposals.filter((p) => p.status === "pending_review" || p.status === "approved").length;
  const go = (t: "assistant" | "review" | "history", scroll?: string) => {
    setTab(t);
    if (scroll) setTimeout(() => document.querySelector(scroll)?.scrollIntoView({ behavior: "smooth", block: "center" }), 120);
  };
  return (
    <>
      <header className="topbar">
        <div><h1>{doc.title ?? doc.name}</h1><small className="muted">{doc.name} · version {doc.current_version}</small></div>
        <nav className="tabs" data-tour="tabs">
          {TABS.map(([k, label]) => (
            <button key={k} className={tab === k ? "on" : ""} onClick={() => setTab(k)}>
              {label}{k === "review" && open > 0 && <span className="count">{open}</span>}
            </button>
          ))}
        </nav>
      </header>
      <Journey doc={doc} ctl={ctl} hasChat={state.hasChat} running={state.running} onGo={go} />
      <section className="panel">
        {tab === "assistant" && <Assistant doc={doc} docs={docs} ctl={ctl} onChanged={changed} onJourney={setState} autoPrompt={autoPrompt} usedPrompt={usedPrompt} />}
        {tab === "review" && <Review doc={doc} docs={docs} ctl={ctl} />}
        {tab === "document" && <DocumentView doc={doc} version={viewVersion} onVersion={setViewVersion} refreshKey={refreshKey} />}
        {tab === "history" && <History doc={doc} refreshKey={refreshKey} onChanged={changed} onView={(v) => { setViewVersion(v); setTab("document"); }} />}
      </section>
    </>
  );
}

function Shell() {
  const toast = useToast();
  const [docs, setDocs] = useState<Doc[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>("assistant");
  const [refreshKey, setRefreshKey] = useState(0);
  const [health, setHealth] = useState<{ gemini: boolean; groq: boolean } | null>(null);
  const [offline, setOffline] = useState(false);
  const [onb, setOnb] = useState<"welcome" | "tour" | null>(null);
  const [autoPrompt, setAutoPrompt] = useState<string | null>(null);

  const loadDocs = useCallback(async () => {
    try { setDocs(await api.documents()); setOffline(false); } catch { setOffline(true); }
  }, []);
  const changed = useCallback(() => { setRefreshKey((k) => k + 1); void loadDocs(); }, [loadDocs]);
  useEffect(() => {
    void loadDocs();
    api.health().then((h) => setHealth(h.providers)).catch(() => setOffline(true));
    if (!onboardingDone()) setOnb("welcome");
  }, [loadDocs]);

  const loadSamples = useCallback(async () => {
    try {
      let first: Doc | null = null;
      for (const f of ["rapport_projet.pdf", "budget_projet.xlsx"]) {
        const res = await fetch(`/samples/${f}`);
        const blob = await res.blob();
        const d = await api.upload(new File([blob], f, { type: blob.type }));
        setDocs((x) => [d, ...x.filter((y) => y.id !== d.id)]);
        first = first ?? d;
      }
      if (first) { setSelected(first.id); setTab("assistant"); }
    } catch (e) { toast.error(`Exemple indisponible : ${(e as Error).message}`); }
  }, [toast]);

  const doc = docs.find((d) => d.id === selected) ?? null;
  return (
    <div className="app">
      <Sidebar docs={docs} selected={selected} health={health} onHelp={() => setOnb("welcome")}
        onSelect={(id) => { setSelected(id); setTab("assistant"); }}
        onUploaded={(d) => { setDocs((x) => [d, ...x.filter((y) => y.id !== d.id)]); setSelected(d.id); setTab("assistant"); }} />
      <main>
        {offline && <div className="error banner">Backend injoignable. Lancez <code>uv run uvicorn app.main:app</code> dans backend/.</div>}
        {!doc ? (
          <Empty>
            <h2>Bienvenue dans DocAgent</h2>
            <p>Importez un document (colonne de gauche) ou essayez avec un exemple prêt à l'emploi.</p>
            <div className="modalactions" style={{ justifyContent: "center" }}>
              <button className="primary" onClick={() => void loadSamples()}>Charger un exemple (rapport + budget)</button>
              <button className="ghost" onClick={() => setOnb("tour")}>Visite guidée</button>
            </div>
          </Empty>
        ) : (
          <Workspace key={doc.id} doc={doc} docs={docs} tab={tab} setTab={setTab} refreshKey={refreshKey} changed={changed}
            autoPrompt={autoPrompt} usedPrompt={() => setAutoPrompt(null)} />
        )}
      </main>
      <Onboarding open={onb} hasDoc={!!doc} onClose={() => setOnb(null)} onStartTour={() => setOnb("tour")}
        onLoadSamples={loadSamples} onRunDemo={() => { setTab("assistant"); setAutoPrompt(DEMO_PROMPT); }}
        onGoTab={(t) => setTab(t)} />
    </div>
  );
}

export default function App() { return <ToastProvider><Shell /></ToastProvider>; }
