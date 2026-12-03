import { useEffect, useState } from "react";
import { api, type Doc, type Finding, type Proposal, type QualityDim } from "../api";
import { ProposalCard, type CardActions } from "./ProposalCard";
import { Badge, Empty, ReviewBadge, StatusBadge } from "./ui";

const DIM_LABEL: Record<string, string> = { completeness: "Complétude", clarity: "Clarté", consistency: "Cohérence", accuracy: "Exactitude", structure: "Structure", language: "Langue", formatting: "Mise en forme", relevance: "Pertinence" };

function QualityGrid({ dims }: { dims: QualityDim[] }) {
  if (!dims.some((d) => d.status !== "not_assessed")) return null;
  return (
    <div className="qgrid">
      {dims.map((d) => (
        <div key={d.dimension} className={`qcell ${d.status}`} title={`${d.question}${d.covered_by.length ? ` (agents : ${d.covered_by.join(", ")})` : ""}`}>
          <b>{DIM_LABEL[d.dimension] ?? d.dimension}</b>
          <span>{d.status === "issues_found" ? `${d.findings} constat(s)` : d.status === "no_issues_found" ? "RAS" : "non évalué"}</span>
        </div>
      ))}
    </div>
  );
}

function FindingsPanel({ findings, dims, names, onChange }: { findings: Finding[]; dims: QualityDim[]; names: Record<string, string>; onChange: () => void }) {
  if (findings.length === 0 && !dims.some((d) => d.status !== "not_assessed")) return <Empty>Aucun constat pour l'instant.</Empty>;
  return (
    <div className="findings">
      <QualityGrid dims={dims} />
      {findings.map((f) => (
        <div key={f.id} className={`finding sev-${f.severity} ${f.status}`}>
          <div className="fhead"><Badge kind={`sev-${f.severity}`}>{f.severity}</Badge> <Badge>{f.finding_type}</Badge> {f.dimension && <Badge>{DIM_LABEL[f.dimension] ?? f.dimension}</Badge>} {(f.documents ?? []).length > 0 || new Set(f.evidence.map((e) => e.document_id)).size > 1 ? <Badge kind="warn">inter-documents</Badge> : null} {f.agent && <Badge>{f.agent}</Badge>} <StatusBadge status={f.status} /> <ReviewBadge review={f.review} /></div>
          <p>{f.description}</p>
          {f.evidence.map((e, i) => (
            <blockquote key={i}><q>{e.quote}</q><small>{e.document_id && names[e.document_id] ? `${names[e.document_id]} · ` : ""}{e.element_id} · {e.location} {e.verified && "· ✓ citation vérifiée"}</small></blockquote>
          ))}
          <div className="factions">
            {f.status !== "acknowledged" && <button className="ghost" onClick={() => void api.setFindingStatus(f.id, "acknowledged").then(onChange)}>Pris en compte</button>}
            {f.status !== "dismissed" && <button className="ghost" onClick={() => void api.setFindingStatus(f.id, "dismissed").then(onChange)}>Écarter</button>}
          </div>
        </div>
      ))}
    </div>
  );
}

export function Review({ doc, docs, refreshKey, onChanged }: { doc: Doc; docs: Doc[]; refreshKey: number; onChanged: () => void }) {
  const [proposals, setProposals] = useState<Proposal[]>([]);
  const [findings, setFindings] = useState<Finding[]>([]);
  const [dims, setDims] = useState<QualityDim[]>([]);
  const [chosen, setChosen] = useState<Record<string, string>>({});
  const [checked, setChecked] = useState<Set<string>>(new Set());
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [tab, setTab] = useState<"proposals" | "findings">("proposals");

  const load = async () => {
    const [p, f, q] = await Promise.all([api.proposals(doc.id), api.findings(doc.id), api.quality(doc.id)]);
    setProposals(p); setFindings(f); setDims(q.dimensions);
  };
  useEffect(() => { void load(); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [doc.id, refreshKey]);

  const wrap = (fn: () => Promise<unknown>) => async () => {
    setError(null); setNotice(null);
    try { await fn(); await load(); onChanged(); } catch (e) { setError((e as Error).message); }
  };
  const altOf = (p: Proposal) => chosen[p.id] ?? p.recommended_alternative ?? p.alternatives[0]?.id;

  const actions: CardActions = {
    approve: (pid, alt, confirm) => wrap(() => api.approve(pid, alt, confirm))(),
    reject: (pid) => wrap(() => api.reject(pid))(),
    regenerate: (pid, instr) => wrap(() => api.regenerate(pid, instr))(),
    manual: (pid, text) => wrap(() => api.manualEdit(pid, text))(),
    apply: (p, rebase) => wrap(async () => { const r = await api.apply(doc.id, [p.id], rebase); setNotice(`Version ${r.version} créée.`); })(),
  };

  const pending = proposals.filter((p) => p.status === "pending_review");
  const approved = proposals.filter((p) => p.status === "approved");
  const history = proposals.filter((p) => !["pending_review", "approved"].includes(p.status));
  const selected = pending.filter((p) => checked.has(p.id));

  const acceptSelected = wrap(async () => {
    for (const p of selected) await api.approve(p.id, altOf(p)!, p.operation === "delete_section" || p.operation === "delete_rows");
    const ids = [...approved.map((p) => p.id), ...selected.map((p) => p.id)];
    const r = await api.apply(doc.id, ids);
    setChecked(new Set()); setNotice(`Version ${r.version} créée avec ${r.applied.length} modification(s).`);
  });
  const applyApproved = wrap(async () => {
    const r = await api.apply(doc.id, approved.filter((p) => !p.stale).map((p) => p.id));
    setNotice(`Version ${r.version} créée avec ${r.applied.length} modification(s).`);
  });

  const card = (p: Proposal) => (
    <ProposalCard key={p.id} p={p} chosen={altOf(p) ?? ""} onChoose={(a) => setChosen((c) => ({ ...c, [p.id]: a }))}
      checked={checked.has(p.id)} onCheck={(v) => setChecked((s) => { const n = new Set(s); if (v) n.add(p.id); else n.delete(p.id); return n; })}
      actions={actions} currentVersion={doc.current_version} />
  );

  return (
    <div className="review">
      <div className="subtabs">
        <button className={tab === "proposals" ? "on" : ""} onClick={() => setTab("proposals")}>Propositions <Badge>{pending.length + approved.length}</Badge></button>
        <button className={tab === "findings" ? "on" : ""} onClick={() => setTab("findings")}>Constats <Badge>{findings.length}</Badge></button>
        <span className="spacer" />
        <small className="muted">Suggestion → Approuvée → Appliquée : aucune modification sans votre validation.</small>
      </div>
      {error && <div className="error">{error}</div>}
      {notice && <div className="notice">{notice}</div>}
      {tab === "findings" ? <FindingsPanel findings={findings} dims={dims} names={Object.fromEntries(docs.map((d) => [d.id, d.name]))} onChange={() => void load()} /> : (
        <>
          {(selected.length > 0 || approved.length > 0) && (
            <div className="bulkbar">
              {selected.length > 0 && <button className="primary" onClick={() => void acceptSelected()}>Approuver et appliquer la sélection ({selected.length})</button>}
              {approved.length > 0 && <button className="primary" onClick={() => void applyApproved()}>Appliquer les {approved.length} approuvée(s)</button>}
              {pending.length > 0 && <button className="ghost" onClick={() => setChecked(new Set(pending.map((p) => p.id)))}>Tout sélectionner</button>}
            </div>
          )}
          {pending.length === 0 && approved.length === 0 && history.length === 0 && <Empty>Aucune proposition. Demandez une analyse dans l'onglet Assistant.</Empty>}
          {pending.length > 0 && <h3>À relire ({pending.length})</h3>}{pending.map(card)}
          {approved.length > 0 && <h3>Approuvées, prêtes à appliquer ({approved.length})</h3>}{approved.map(card)}
          {history.length > 0 && <h3>Historique ({history.length})</h3>}{history.map(card)}
        </>
      )}
    </div>
  );
}
