import type { ProposalsCtl } from "../useProposals";
import type { Doc } from "../api";

/** Where the user is in the flow + the one obvious next action. */
export function Journey({ doc, ctl, hasChat, running, onGo }: { doc: Doc; ctl: ProposalsCtl; hasChat: boolean; running: boolean; onGo: (tab: "assistant" | "review" | "history", scroll?: string) => void }) {
  const pending = ctl.proposals.filter((p) => p.status === "pending_review").length;
  const approved = ctl.proposals.filter((p) => p.status === "approved").length;
  const applied = doc.current_version > 0;
  const step = running ? 1 : approved > 0 ? 3 : pending > 0 ? 2 : applied ? 4 : hasChat ? 2 : 1;
  const steps = ["Importer", "Analyser", "Relire", "Appliquer", "Exporter"];
  const next = running ? { text: "Les agents travaillent… vous pouvez suivre l'exécution à droite.", cta: null as null | [string, () => void] }
    : approved > 0 ? { text: `${approved} proposition(s) approuvée(s) : appliquez-les pour créer une nouvelle version.`, cta: ["Appliquer", () => onGo("assistant", ".bulkbar")] as [string, () => void] }
    : pending > 0 ? { text: `${pending} proposition(s) attendent votre décision.`, cta: ["Relire", () => onGo("assistant", ".proposal")] as [string, () => void] }
    : applied ? { text: `Le document est en version ${doc.current_version}. Vous pouvez l'exporter ou comparer les versions.`, cta: ["Exporter", () => onGo("history")] as [string, () => void] }
    : { text: "Demandez une analyse à l'assistant : il planifie, délègue aux agents et propose des corrections.", cta: null };
  return (
    <div className="journey" data-tour="journey">
      <ol>{steps.map((s, i) => <li key={s} className={i < step ? "done" : i === step ? "now" : ""}><span>{i < step ? "✓" : i + 1}</span>{s}</li>)}</ol>
      <div className="nextstep"><span>{next.text}</span>{next.cta && <button className="primary" onClick={next.cta[1]}>{next.cta[0]}</button>}</div>
    </div>
  );
}
