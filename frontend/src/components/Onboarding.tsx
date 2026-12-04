import { useCallback, useEffect, useLayoutEffect, useState } from "react";

const KEY = "docagent.onboarding.v1";
export const onboardingDone = (): boolean => { try { return localStorage.getItem(KEY) === "done"; } catch { return false; } };
const markDone = () => { try { localStorage.setItem(KEY, "done"); } catch { /* storage may be blocked: the tour just shows again */ } };

interface Step { anchor?: string; title: string; body: string; place?: "right" | "left" | "top" | "bottom"; demo?: boolean; before?: string }

const STEPS: Step[] = [
  { anchor: "[data-tour=upload]", place: "right", title: "1 · Importez vos documents", body: "Glissez des PDF, DOCX, TXT/MD, CSV/XLSX, formulaires JSON ou PDF, images et scans. Le type est détecté tout seul (texte, données, formulaire, visuel) et l'OCR/vision se lance si nécessaire." },
  { anchor: "[data-tour=journey]", place: "bottom", title: "2 · Suivez le parcours", body: "Importer → Analyser → Relire → Appliquer → Exporter. Une barre vous indique toujours la prochaine action utile." },
  { anchor: "[data-tour=composer]", place: "top", demo: true, title: "3 · Demandez en langage naturel", body: "L'orchestrateur choisit la bonne stratégie : réponse directe, un agent, ou plusieurs agents en parallèle. Cochez « Comparer avec » pour croiser plusieurs documents, 📎 pour joindre une image." },
  { anchor: "[data-tour=run]", place: "left", title: "4 · Regardez les agents travailler", body: "Plan de l'orchestrateur, sous-agents en parallèle, outils appelés, constats avec preuves, puis une revue indépendante par un autre modèle. Vous pouvez annuler à tout moment." },
  { anchor: "[data-tour=results]", place: "top", title: "5 · Validez directement dans le chat", body: "Les propositions apparaissent sous la réponse : comparez l'original et le proposé, choisissez une option, approuvez, rejetez, demandez une autre option ou modifiez à la main. Rien n'est appliqué sans votre validation." },
  { anchor: "[data-tour=tabs]", place: "bottom", title: "6 · Et aussi", body: "Relecture (vue détaillée + constats), Document (lecture, OCR, tableaux), Historique (versions, comparaison, restauration, exports, journal d'audit)." },
  { anchor: "[data-tour=help]", place: "right", title: "Besoin de revoir ceci ?", body: "Le bouton ? rouvre cette visite et charge un document d'exemple à tout moment." },
];

interface Props {
  open: "welcome" | "tour" | null;
  hasDoc: boolean;
  onClose: () => void;
  onStartTour: () => void;
  onLoadSamples: () => Promise<void>;
  onRunDemo: () => void;
  onGoTab: (t: "assistant" | "review" | "history") => void;
}

export function Onboarding({ open, hasDoc, onClose, onStartTour, onLoadSamples, onRunDemo, onGoTab }: Props) {
  const [step, setStep] = useState(0);
  const [busy, setBusy] = useState(false);
  const [rect, setRect] = useState<DOMRect | null>(null);
  const [never, setNever] = useState(true);
  const s = STEPS[step];

  const measure = useCallback(() => {
    const el = s?.anchor ? document.querySelector(s.anchor) : null;
    setRect(el ? el.getBoundingClientRect() : null);
  }, [s]);

  useEffect(() => { if (open === "tour") setStep(0); }, [open]);
  useLayoutEffect(() => {
    if (open !== "tour") return;
    if (step >= 2 && step <= 4) onGoTab("assistant");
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
      if (open === "tour" && e.key === "ArrowRight") setStep((x) => Math.min(x + 1, STEPS.length - 1));
      if (open === "tour" && e.key === "ArrowLeft") setStep((x) => Math.max(x - 1, 0));
    };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [open, finish]);

  if (!open) return null;

  if (open === "welcome") {
    return (
      <div className="modalback" role="dialog" aria-modal="true" aria-label="Bienvenue">
        <div className="modal welcomecard">
          <div className="logo big">D</div>
          <h2>Bienvenue dans DocAgent</h2>
          <p>Un assistant documentaire à plusieurs agents : il <b>analyse</b>, <b>vérifie</b> et <b>propose</b> des corrections sur vos documents, et vous gardez <b>toujours la main</b> : rien n'est modifié sans votre approbation.</p>
          <ul className="points">
            <li>🧠 Orchestrateur + agents spécialisés (texte, données, formulaires, images, comparaison de documents)</li>
            <li>🔎 Constats avec preuves vérifiées et revue indépendante par un autre modèle</li>
            <li>🕓 Versions immuables, comparaison, restauration, exports, journal d'audit</li>
          </ul>
          <div className="modalactions">
            <button className="primary" disabled={busy} onClick={() => { setBusy(true); void onLoadSamples().finally(() => { setBusy(false); onStartTour(); }); }}>{busy ? <><span className="spin" />Chargement de l'exemple…</> : "Visite guidée avec un exemple (1 min)"}</button>
            <button className="ghost" disabled={busy} onClick={() => { onStartTour(); }}>Visite guidée sans exemple</button>
            <button className="linkbtn" disabled={busy} onClick={() => { markDone(); onClose(); }}>Passer, j'explore seul</button>
          </div>
        </div>
      </div>
    );
  }

  const pad = 8;
  const hole = rect ? { top: rect.top - pad, left: rect.left - pad, width: rect.width + pad * 2, height: rect.height + pad * 2 } : null;
  const vw = window.innerWidth, vh = window.innerHeight, W = 340;
  let pos: { top: number; left: number } = { top: vh / 2 - 110, left: vw / 2 - W / 2 };
  if (hole) {
    const place = s.place ?? "bottom";
    const left = place === "right" ? hole.left + hole.width + 14 : place === "left" ? hole.left - W - 14 : hole.left + hole.width / 2 - W / 2;
    const top = place === "bottom" ? hole.top + hole.height + 14 : place === "top" ? hole.top - 210 : hole.top + 8;
    pos = { left: Math.max(12, Math.min(vw - W - 12, left)), top: Math.max(12, Math.min(vh - 230, top)) };
  }
  const last = step === STEPS.length - 1;
  return (
    <div className="tour" role="dialog" aria-modal="true" aria-label="Visite guidée">
      {hole ? <div className="spot" style={hole} /> : <div className="shade" />}
      <div className="tourcard" style={{ ...pos, width: W }}>
        <div className="tourdots">{STEPS.map((_, i) => <i key={i} className={i === step ? "on" : i < step ? "past" : ""} />)}</div>
        <h4>{s.title}</h4>
        <p>{s.body}</p>
        {!rect && s.anchor && <p className="muted small">(Cet élément apparaît après une première analyse.)</p>}
        {s.demo && hasDoc && <button className="primary demobtn" onClick={() => { onRunDemo(); setStep((x) => x + 1); }}>▶ Lancer l'analyse d'exemple</button>}
        <div className="tourfoot">
          <label className="small"><input type="checkbox" checked={never} onChange={(e) => setNever(e.target.checked)} /> Ne plus afficher</label>
          <span className="spacer" />
          <button className="linkbtn" onClick={finish}>Passer</button>
          {step > 0 && <button className="ghost" onClick={() => setStep(step - 1)}>Précédent</button>}
          <button className="primary" onClick={() => (last ? finish() : setStep(step + 1))}>{last ? "Terminer" : "Suivant"}</button>
        </div>
      </div>
    </div>
  );
}
