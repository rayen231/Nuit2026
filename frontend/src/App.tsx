import { useCallback, useEffect, useRef, useState } from "react";
import { api, type Doc } from "./api";
import { Assistant } from "./components/Assistant";
import { DocumentView } from "./components/DocumentView";
import { History } from "./components/History";
import { Journey } from "./components/Journey";
import { Onboarding, onboardingDone } from "./components/Onboarding";
import { Review } from "./components/Review";
import { Sidebar } from "./components/Sidebar";
import { Empty } from "./components/ui";
import { IconClose, IconList } from "./icons";
import { useTheme } from "./theme";
import { ToastProvider, useToast } from "./toast";
import { useProposals } from "./useProposals";

type Tab = "assistant" | "document" | "history";
const TABS: [Tab, string][] = [["assistant", "Assistant"], ["document", "Document"], ["history", "Historique"]];
const DEMO_PROMPT = "Fais un audit complet de ce document (qualité, cohérence, complétude).";
const RAIL_KEY = "docagent.rail";

function Workspace({ doc, docs, tab, setTab, refreshKey, changed, autoPrompt, usedPrompt }: {
  doc: Doc; docs: Doc[]; tab: Tab; setTab: (t: Tab) => void; refreshKey: number; changed: () => void; autoPrompt: string | null; usedPrompt: () => void;
}) {
  const ctl = useProposals(doc, refreshKey, changed);
  const [viewVersion, setViewVersion] = useState<number | null>(null);
  const [state, setState] = useState({ hasChat: false, running: false });
  const [drawer, setDrawer] = useState(false);
  const open = ctl.proposals.filter((p) => p.status === "pending_review" || p.status === "approved").length;

  useEffect(() => {
    if (!drawer) return;
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") setDrawer(false); };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [drawer]);

  const next = (kind: "review" | "apply" | "export") => {
    if (kind === "export") { setTab("history"); return; }
    setTab("assistant");
    setTimeout(() => document.querySelector(kind === "apply" ? ".bulkbar, .proposal.approved" : ".proposal.pending_review")?.scrollIntoView({ behavior: "smooth", block: "center" }), 150);
  };

  return (
    <>
      <header className="topbar">
        <div className="titleblock">
          <h1 title={doc.title ?? doc.name}>{doc.title ?? doc.name}</h1>
          <span className="vpill">v{doc.current_version}</span>
        </div>
        <nav className="seg" data-tour="tabs">
          {TABS.map(([k, label]) => <button key={k} className={tab === k ? "on" : ""} onClick={() => setTab(k)}>{label}</button>)}
        </nav>
        <div className="topactions">
          <Journey doc={doc} ctl={ctl} hasChat={state.hasChat} running={state.running} onNext={next} />
          <button className="detailsbtn" data-tour="drawer" onClick={() => setDrawer(true)} title="Tous les constats et propositions">
            <IconList size={16} /><span>Détails</span>{open > 0 && <span className="count">{open}</span>}
          </button>
        </div>
      </header>
      <section className="panel">
        {tab === "assistant" && <Assistant doc={doc} docs={docs} ctl={ctl} onChanged={changed} onJourney={setState} autoPrompt={autoPrompt} usedPrompt={usedPrompt} />}
        {tab === "document" && <DocumentView doc={doc} version={viewVersion} onVersion={setViewVersion} refreshKey={refreshKey} />}
        {tab === "history" && <History doc={doc} refreshKey={refreshKey} onChanged={changed} onView={(v) => { setViewVersion(v); setTab("document"); }} />}
      </section>
      {drawer && (
        <div className="drawerback" onClick={() => setDrawer(false)}>
          <aside className="drawer" onClick={(e) => e.stopPropagation()} role="dialog" aria-label="Constats et propositions">
            <div className="drawerhead"><h2>Constats & propositions</h2><button className="iconbtn ghostbtn" onClick={() => setDrawer(false)} aria-label="Fermer"><IconClose /></button></div>
            <div className="drawerbody"><Review doc={doc} docs={docs} ctl={ctl} /></div>
          </aside>
        </div>
      )}
    </>
  );
}

function Shell() {
  const toast = useToast();
  const { theme, toggle } = useTheme();
  const [docs, setDocs] = useState<Doc[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>("assistant");
  const [refreshKey, setRefreshKey] = useState(0);
  const [health, setHealth] = useState<{ gemini: boolean; groq: boolean } | null>(null);
  const [offline, setOffline] = useState(false);
  const [tour, setTour] = useState<boolean>(() => !onboardingDone());   // the demo starts immediately on the very first visit
  const [loadingSamples, setLoadingSamples] = useState(false);
  const [autoPrompt, setAutoPrompt] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<boolean>(() => { try { return localStorage.getItem(RAIL_KEY) === "open"; } catch { return false; } });

  const loadDocs = useCallback(async (): Promise<Doc[]> => {
    try { const d = await api.documents(); setDocs(d); setOffline(false); return d; } catch { setOffline(true); return []; }
  }, []);
  const changed = useCallback(() => { setRefreshKey((k) => k + 1); void loadDocs(); }, [loadDocs]);

  const samplesLoading = useRef<Promise<void> | null>(null);   // idempotent: StrictMode / double clicks never upload twice
  const loadSamples = useCallback((): Promise<void> => {
    if (!samplesLoading.current) samplesLoading.current = doLoadSamples().finally(() => { samplesLoading.current = null; });
    return samplesLoading.current;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const doLoadSamples = async () => {
    setLoadingSamples(true);
    try {
      let first: Doc | null = null;
      for (const f of ["rapport_projet.pdf", "budget_projet.xlsx"]) {
        const blob = await (await fetch(`/samples/${f}`)).blob();
        const d = await api.upload(new File([blob], f, { type: blob.type }));
        setDocs((x) => [d, ...x.filter((y) => y.id !== d.id)]);
        first = first ?? d;
      }
      if (first) { setSelected(first.id); setTab("assistant"); }
    } catch (e) { toast.error(`Exemple indisponible : ${(e as Error).message}`); } finally { setLoadingSamples(false); }
  };

  useEffect(() => {
    void (async () => {
      const existing = await loadDocs();
      api.health().then((h) => setHealth(h.providers)).catch(() => setOffline(true));
      // first visit: prepare the demo document in the background while the tour is already on screen
      if (!onboardingDone() && existing.length === 0) void loadSamples();
      else if (existing.length > 0) setSelected((s) => s ?? existing[0].id);
    })();
  }, [loadDocs, loadSamples]);

  const doc = docs.find((d) => d.id === selected) ?? null;
  const setRail = (v: boolean) => { setExpanded(v); try { localStorage.setItem(RAIL_KEY, v ? "open" : "closed"); } catch { /* ignore */ } };
  return (
    <div className="app">
      <Sidebar docs={docs} selected={selected} health={health} onHelp={() => setTour(true)} theme={theme} onTheme={toggle}
        expanded={expanded} onExpand={() => setRail(!expanded)}
        onSelect={(id) => { setSelected(id); setTab("assistant"); }}
        onUploaded={(d) => { setDocs((x) => [d, ...x.filter((y) => y.id !== d.id)]); setSelected(d.id); setTab("assistant"); }} />
      <main>
        {offline && <div className="error banner">Backend injoignable. Lancez <code>uv run uvicorn app.main:app</code> dans backend/.</div>}
        {!doc ? (
          <Empty>
            <div className="logo big">D</div>
            <h2>Déposez un document pour commencer</h2>
            <p>Glissez un fichier sur la barre de gauche, ou essayez avec un exemple prêt à l'emploi.</p>
            <div className="modalactions" style={{ justifyContent: "center" }}>
              <button className="primary lg" disabled={loadingSamples} onClick={() => void loadSamples()}>{loadingSamples && <span className="spin" />}Charger un exemple (rapport + budget)</button>
              <button className="ghost" onClick={() => setTour(true)}>Visite guidée</button>
            </div>
          </Empty>
        ) : (
          <Workspace key={doc.id} doc={doc} docs={docs} tab={tab} setTab={setTab} refreshKey={refreshKey} changed={changed}
            autoPrompt={autoPrompt} usedPrompt={() => setAutoPrompt(null)} />
        )}
      </main>
      <Onboarding open={tour} hasDoc={!!doc} loadingSamples={loadingSamples} onClose={() => setTour(false)}
        onRunDemo={() => { setTab("assistant"); setAutoPrompt(DEMO_PROMPT); }} onGoTab={() => setTab("assistant")} />
    </div>
  );
}

export default function App() { return <ToastProvider><Shell /></ToastProvider>; }
