import { useState } from "react";
import type { Doc, Proposal } from "../api";
import type { ProposalsCtl } from "../useProposals";
import { ProposalCard, type CardActions } from "./ProposalCard";
import { Empty } from "./ui";

/** Proposals grouped by state with a sticky bulk bar. Used in the Assistant (inline) and in Relecture. */
export function ProposalList({ doc, ctl, only, compact, empty }: {
  doc: Doc; ctl: ProposalsCtl; only?: string[]; compact?: boolean; empty?: string;
}) {
  const [chosen, setChosen] = useState<Record<string, string>>({});
  const [checked, setChecked] = useState<Set<string>>(new Set());
  const all = ctl.proposals.filter((p) => !only || only.includes(p.id));
  const pending = all.filter((p) => p.status === "pending_review");
  const approved = all.filter((p) => p.status === "approved");
  const history = all.filter((p) => !["pending_review", "approved"].includes(p.status));
  const altOf = (p: Proposal) => chosen[p.id] ?? p.recommended_alternative ?? p.alternatives[0]?.id ?? "";
  const selected = pending.filter((p) => checked.has(p.id));
  const locked = ctl.lock !== null;

  const actions: CardActions = {
    approve: ctl.actions.approve, reject: ctl.actions.reject, regenerate: ctl.actions.regenerate,
    manual: ctl.actions.manual, apply: ctl.actions.apply,
  };
  const destructive = (p: Proposal) => p.operation === "delete_section" || p.operation === "delete_rows";
  const acceptSelected = async () => {
    const ok = await ctl.actions.applyMany(
      [...approved.filter((p) => !p.stale).map((p) => p.id), ...selected.map((p) => p.id)],
      selected.map((p) => ({ id: p.id, alt: altOf(p), confirm: destructive(p) })));
    if (ok) setChecked(new Set());
  };
  const applyApproved = () => ctl.actions.applyMany(approved.filter((p) => !p.stale).map((p) => p.id), []);

  const card = (p: Proposal) => (
    <ProposalCard key={p.id} p={p} chosen={altOf(p)} onChoose={(a) => setChosen((c) => ({ ...c, [p.id]: a }))}
      checked={checked.has(p.id)} lock={ctl.lock} actions={actions} currentVersion={doc.current_version}
      onCheck={(v) => setChecked((s) => { const n = new Set(s); if (v) n.add(p.id); else n.delete(p.id); return n; })} />
  );

  if (!ctl.loaded && all.length === 0) return <div className="skeleton" aria-busy="true"><i /><i /><i /></div>;
  if (all.length === 0) return <Empty>{empty ?? "Aucune proposition."}</Empty>;
  return (
    <div className={compact ? "plist compact" : "plist"}>
      {(selected.length > 0 || approved.length > 0 || pending.length > 1) && (
        <div className="bulkbar">
          {selected.length > 0 && <button className="primary" disabled={locked} onClick={() => void acceptSelected()}>{ctl.lock === "bulk" && <span className="spin" />}Approuver et appliquer la sélection ({selected.length})</button>}
          {approved.length > 0 && <button className="primary" disabled={locked} onClick={() => void applyApproved()}>{ctl.lock === "bulk" && <span className="spin" />}Appliquer les {approved.filter((p) => !p.stale).length} approuvée(s)</button>}
          {pending.length > 1 && <button className="ghost" disabled={locked} onClick={() => setChecked(selected.length === pending.length ? new Set() : new Set(pending.map((p) => p.id)))}>{selected.length === pending.length ? "Tout désélectionner" : "Tout sélectionner"}</button>}
          {locked && <small className="muted">Action en cours… les autres boutons se réactivent ensuite.</small>}
        </div>
      )}
      {pending.length > 0 && <h3>À relire ({pending.length})</h3>}{pending.map(card)}
      {approved.length > 0 && <h3>Approuvées, prêtes à appliquer ({approved.length})</h3>}{approved.map(card)}
      {history.length > 0 && <h3>Historique ({history.length})</h3>}{history.map(card)}
    </div>
  );
}
