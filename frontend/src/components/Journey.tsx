import type { Doc } from "../api";
import { IconArrow } from "../icons";
import type { ProposalsCtl } from "../useProposals";

const STEPS = ["Importer", "Analyser", "Relire", "Appliquer", "Exporter"];

/** One compact element for the header: 5 dots + the single next action. */
export function Journey({ doc, ctl, hasChat, running, onNext }: {
  doc: Doc; ctl: ProposalsCtl; hasChat: boolean; running: boolean; onNext: (kind: "review" | "apply" | "export") => void;
}) {
  const pending = ctl.proposals.filter((p) => p.status === "pending_review").length;
  const approved = ctl.proposals.filter((p) => p.status === "approved" && !p.stale).length;
  const applied = doc.current_version > 0;
  const step = running ? 1 : approved > 0 ? 3 : pending > 0 ? 2 : applied ? 4 : hasChat ? 2 : 1;
  const cta = running ? { text: "Analyse en cours…", go: null as null | (() => void) }
    : approved > 0 ? { text: `Appliquer ${approved}`, go: () => onNext("apply") }
    : pending > 0 ? { text: `${pending} à relire`, go: () => onNext("review") }
    : applied ? { text: "Exporter", go: () => onNext("export") }
    : { text: hasChat ? "Analyse terminée" : "Posez une question", go: null };
  return (
    <div className="journey" data-tour="journey">
      <ol aria-label="Progression">{STEPS.map((s, i) => <li key={s} title={s} className={i < step ? "done" : i === step ? "now" : ""} />)}</ol>
      {cta.go
        ? <button className="nextpill" onClick={cta.go}>{cta.text}<IconArrow size={14} /></button>
        : <span className="nextpill idle">{running && <span className="spin" />}{cta.text}</span>}
    </div>
  );
}
