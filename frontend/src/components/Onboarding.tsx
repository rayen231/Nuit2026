import { useCallback, useEffect, useLayoutEffect, useState } from "react";

const KEY = "docagent.onboarding.v2";
export const onboardingDone = (): boolean => { try { return localStorage.getItem(KEY) === "done"; } catch { return false; } };
const markDone = () => { try { localStorage.setItem(KEY, "done"); } catch { /* storage may be blocked: the tour just shows again */ } };

interface Step { anchor?: string; title: string; body: string; place?: "right" | "left" | "top" | "bottom"; demo?: boolean; welcome?: boolean }

const STEPS: Step[] = [
  { welcome: true, title: "Bienvenue dans DocAgent", body: "Un assistant documentaire à plusieurs agents : il analyse, vérifie et propose des corrections sur vos documents. Vous gardez toujours la main : rien n'est modifié sans votre approbation." },
  { anchor: "[data-tour=upload]", place: "right", title: "Importez vos documents", body: "PDF, DOCX, TXT/MD, CSV/XLSX, formulaires JSON ou PDF, images et scans. Le type est détecté tout seul ; l'OCR/vision se lance si nécessaire. Vous pouvez aussi glisser-déposer n'importe où sur la barre." },
  { anchor: "[data-tour=docs]", place: "right", title: "Vos documents, en un coup d'œil", body: "Chaque icône est un document (texte, données, formulaire, visuel). Survolez pour le détail, ou dépliez la barre avec la flèche pour voir les noms." },
  { anchor: "[data-tour=composer]", place: "top", demo: true, title: "Demandez en langage naturel", body: "L'orchestrateur choisit la stratégie : réponse directe, un agent, ou plusieurs agents en parallèle. Cochez « Comparer avec » pour croiser plusieurs documents, joignez une image avec le trombone." },
  { anchor: "[data-tour=run]", place: "left", title: "Regardez les agents travailler", body: "Plan de l'orchestrateur, agents en parallèle, outils appelés, constats avec preuves, puis une revue indépendante par un autre modèle. Annulable à tout moment." },
  { anchor: "[data-tour=results]", place: "top", title: "Validez directement dans le chat", body: "Les propositions apparaissent sous la réponse : comparez l'original et le proposé, approuvez, rejetez, demandez une autre option ou modifiez à la main. Une seule action à la fois, rien n'est appliqué sans vous." },
  { anchor: "[data-tour=journey]", place: "bottom", title: "Toujours la prochaine étape", body: "Cette pastille résume l'avancement (analyser, relire, appliquer, exporter) et propose la prochaine action utile." },
  { anchor: "[data-tour=drawer]", place: "bottom", title: "Le détail, quand vous le voulez", body: "« Détails » ouvre un panneau avec tous les constats (grille de qualité) et toutes les propositions. Les onglets donnent accès au document lui-même et à l'historique (versions, comparaison, restauration, exports, audit)." },
  { anchor: "[data-tour=help]", place: "right", title: "Revoir cette visite", body: "Le bouton ? rouvre ce guide à tout moment. Le soleil/la lune change le thème. C'est tout : à vous de jouer !" },
];

interface Props { open: boolean; hasDoc: boolean; loadingSamples: boolean; onClose: () => void; onRunDemo: () => void; onGoTab: () => void }

export function Onboarding({ open, hasDoc, loadingSamples, onClose, onRunDemo, onGoTab }: Props) {
  const [step, setStep] = useState(0);
  const [rect, setRect] = useState<DOMRect | null>(null);
  const [never, setNever] = useState(true);
  const s = STEPS[step];

  const measure = useCallback(() => {
    const el = s?.anchor ? document.querySelector(s.anchor) : null;
    setRect(el ? el.getBoundingClientRect() : null);
  }, [s]);

  useEffect(() => { if (open) setStep(0); }, [open]);
  useLayoutEffect(() => {
    if (!open) return;
    if (step >= 3) onGoTab();
    const el = s.anchor ? document.querySelector(s.anchor) : null;
    el?.scrollIntoView({ block: "nearest", behavior: "smooth" });
    const t = setTimeout(measure, 250);
    const iv = setInterval(measure, 500);
    window.addEventListener("resize", measure);
    return () => { clearTimeout(t); clearInterval(iv); window.removeEventListener("resize", measure); };
  }, [open, step, s, measure, onGoTab]);

  const finish = useCallback(() => { if (never) markDone(); onClose(); }, [never, onClose]);
  useEffect(() => {
    if (!open) return;
    const k = (e: KeyboardEvent) => {
      if (e.key === "Escape") finish();
      if (e.key === "ArrowRight") setStep((x) => Math.min(x + 1, STEPS.length - 1));
      if (e.key === "ArrowLeft") setStep((x) => Math.max(x - 1, 0));
    };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [open, finish]);

  if (!open) return null;
  const last = step === STEPS.length - 1;

  if (s.welcome) {
    return (
      <div className="modalback" role="dialog" aria-modal="true" aria-label="Bienvenue">
        <div className="modal welcomecard">
          <div className="logo big">D</div>
          <h2>{s.title}</h2>
          <p>{s.body}</p>
          <ul className="points">
            <li><b>Orchestrateur + agents</b> spécialisés : texte, données, formulaires, images, comparaison de documents</li>
            <li><b>Constats prouvés</b> (citations vérifiées) et revue indépendante par un autre modèle</li>
            <li><b>Versions immuables</b>, comparaison, restauration, exports, journal d'audit</li>
          </ul>
          <div className="modalactions">
            <button className="primary lg" onClick={() => setStep(1)}>Démarrer la visite (1 min)</button>
            <button className="linkbtn" onClick={finish}>Passer</button>
          </div>
          <small className="muted">{loadingSamples ? <><span className="spin" />Chargement d'un exemple pour la démo…</> : hasDoc ? "Un exemple (rapport + budget) est prêt pour la démo." : ""}</small>
        </div>
      </div>
    );
  }

  const pad = 8;
  const hole = rect ? { top: rect.top - pad, left: rect.left - pad, width: rect.width + pad * 2, height: rect.height + pad * 2 } : null;
  const vw = window.innerWidth, vh = window.innerHeight, W = 380;
  let pos: { top: number; left: number } = { top: vh / 2 - 110, left: vw / 2 - W / 2 };
  if (hole) {
    const place = s.place ?? "bottom";
    const left = place === "right" ? hole.left + hole.width + 16 : place === "left" ? hole.left - W - 16 : hole.left + hole.width / 2 - W / 2;
    const top = place === "bottom" ? hole.top + hole.height + 16 : place === "top" ? hole.top - 232 : hole.top + 8;
    pos = { left: Math.max(12, Math.min(vw - W - 12, left)), top: Math.max(12, Math.min(vh - 250, top)) };
  }
  return (
    <div className="tour" role="dialog" aria-modal="true" aria-label="Visite guidée">
      {hole ? <div className="spot" style={hole} /> : <div className="shade" />}
      <div className="tourcard" style={{ ...pos, width: W }}>
        <div className="tourdots">{STEPS.map((_, i) => <i key={i} className={i === step ? "on" : i < step ? "past" : ""} />)}</div>
        <h4>{s.title}</h4>
        <p>{s.body}</p>
        {!rect && s.anchor && <p className="muted small">(Cet élément apparaît après une première analyse.)</p>}
        {s.demo && hasDoc && <button className="primary demobtn" onClick={() => { onRunDemo(); setStep((x) => x + 1); }}>▶ Lancer l'analyse d'exemple</button>}
        {s.demo && !hasDoc && <p className="muted small">{loadingSamples ? "Chargement de l'exemple…" : "Importez un document pour lancer une analyse."}</p>}
        <div className="tourfoot">
          <label className="small"><input type="checkbox" checked={never} onChange={(e) => setNever(e.target.checked)} /> Ne plus afficher</label>
          <span className="spacer" />
          <button className="linkbtn" onClick={finish}>Passer</button>
          {step > 1 && <button className="ghost" onClick={() => setStep(step - 1)}>Précédent</button>}
          <button className="primary" onClick={() => (last ? finish() : setStep(step + 1))}>{last ? "Terminer" : "Suivant"}</button>
        </div>
      </div>
    </div>
  );
}
