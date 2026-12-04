import { useState } from "react";
import { api, type Doc, type Finding, type QualityDim } from "../api";
import type { ProposalsCtl } from "../useProposals";
import { ProposalList } from "./ProposalList";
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

export function FindingsPanel({ findings, dims, names, ctl, limit }: { findings: Finding[]; dims: QualityDim[]; names: Record<string, string>; ctl: ProposalsCtl; limit?: number }) {
  if (findings.length === 0 && !dims.some((d) => d.status !== "not_assessed")) return <Empty>Aucun constat pour l'instant.</Empty>;
  const shown = limit ? findings.slice(0, limit) : findings;
  return (
    <div className="findings">
      {!limit && <QualityGrid dims={dims} />}
      {shown.map((f) => (
        <div key={f.id} className={`finding sev-${f.severity} ${f.status}`}>
          <div className="fhead"><Badge kind={`sev-${f.severity}`}>{f.severity}</Badge> <Badge>{f.finding_type}</Badge> {f.dimension && <Badge>{DIM_LABEL[f.dimension] ?? f.dimension}</Badge>} {(f.documents ?? []).length > 0 || new Set(f.evidence.map((e) => e.document_id)).size > 1 ? <Badge kind="warn">inter-documents</Badge> : null} {f.agent && <Badge>{f.agent}</Badge>} <StatusBadge status={f.status} /> <ReviewBadge review={f.review} /></div>
          <p>{f.description}</p>
          {f.evidence.map((e, i) => (
            <blockquote key={i}><q>{e.quote}</q><small>{e.document_id && names[e.document_id] ? `${names[e.document_id]} · ` : ""}{e.element_id} · {e.location} {e.verified && "· ✓ citation vérifiée"}</small></blockquote>
          ))}
          <div className="factions">
            {f.status !== "acknowledged" && <button className="ghost" disabled={ctl.lock !== null} onClick={() => void ctl.actions.finding(f.id, "acknowledged")}>Pris en compte</button>}
            {f.status !== "dismissed" && <button className="ghost" disabled={ctl.lock !== null} onClick={() => void ctl.actions.finding(f.id, "dismissed")}>Écarter</button>}
          </div>
        </div>
      ))}
      {limit && findings.length > limit && <small className="muted">+ {findings.length - limit} autre(s) constat(s) dans l'onglet Relecture.</small>}
    </div>
  );
}

export function Review({ doc, docs, ctl }: { doc: Doc; docs: Doc[]; ctl: ProposalsCtl }) {
  const [tab, setTab] = useState<"proposals" | "findings">("proposals");
  const open = ctl.proposals.filter((p) => p.status === "pending_review" || p.status === "approved").length;
  void api;
  return (
    <div className="review">
      <div className="subtabs">
        <button className={tab === "proposals" ? "on" : ""} onClick={() => setTab("proposals")}>Propositions <Badge>{open}</Badge></button>
        <button className={tab === "findings" ? "on" : ""} onClick={() => setTab("findings")}>Constats <Badge>{ctl.findings.length}</Badge></button>
        <span className="spacer" />
        <small className="muted">Suggestion → Approuvée → Appliquée : aucune modification sans votre validation.</small>
      </div>
      {tab === "findings"
        ? <FindingsPanel findings={ctl.findings} dims={ctl.dims} names={Object.fromEntries(docs.map((d) => [d.id, d.name]))} ctl={ctl} />
        : <ProposalList doc={doc} ctl={ctl} empty="Aucune proposition. Demandez une analyse dans l'onglet Assistant." />}
    </div>
  );
}
