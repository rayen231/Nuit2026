import { useState } from "react";
import type { Alternative, Proposal } from "../api";
import { Badge, DiffText, ReviewBadge, StatusBadge } from "./ui";

const OP_LABEL: Record<string, string> = {
  replace_paragraph: "Remplacer un paragraphe", insert_section: "Insérer une section", delete_section: "Supprimer",
  change_cells: "Modifier des cellules", delete_rows: "Supprimer des lignes", set_form_field: "Modifier un champ", set_metadata: "Modifier les métadonnées",
};
const FACT_LABEL: Record<string, string> = { passed: "faits préservés", flagged: "faits à vérifier", not_applicable: "n/a", failed: "échec" };

function Preview({ p, alt }: { p: Proposal; alt: Alternative }) {
  const c = alt.content as Record<string, unknown>;
  if (p.operation === "replace_paragraph" || p.operation === "set_metadata" || p.operation === "set_form_field") {
    const before = String(p.original ?? ""); const after = String(c.text ?? "");
    if (p.operation === "set_form_field" && !before) return <div className="insertprev"><div className="coltitle">Champ vide, valeur proposée (source : autres champs)</div><p className="added">{after}</p></div>;
    return (
      <div className="sidebyside">
        <div><div className="coltitle">Original</div><DiffText before={before} after={after} side="before" /></div>
        <div><div className="coltitle">Proposé</div><DiffText before={before} after={after} side="after" /></div>
      </div>
    );
  }
  if (p.operation === "insert_section") {
    const paras = (c.paragraphs as string[] | undefined) ?? [];
    return (
      <div className="insertprev">
        <div className="coltitle">Nouvelle section {p.target.after_element_id ? `après ${p.target.after_element_id}` : "au début"}</div>
        <h4>{String(c.heading)}</h4>{paras.map((t, i) => <p key={i} className="added">{t}</p>)}
      </div>
    );
  }
  if (p.operation === "delete_section") {
    return <div className="deleteprev"><div className="coltitle">Sera supprimé (action destructive)</div><p><del>{String(p.original ?? "")}</del></p></div>;
  }
  if (p.operation === "delete_rows") {
    const rows = (alt.original as { row: number; values: string[] }[] | null) ?? [];
    return (
      <div className="deleteprev"><div className="coltitle">Lignes qui seront supprimées (action destructive)</div>
        <table className="cells"><tbody>{rows.map((r) => <tr key={r.row}><td>ligne {r.row}</td>{r.values.map((v, i) => <td key={i}><del>{v}</del></td>)}</tr>)}</tbody></table></div>
    );
  }
  if (p.operation === "change_cells") {
    const changes = (c.changes as { row: number; col: number; value: string }[] | undefined) ?? [];
    const olds = (alt.original as { row: number; col: number; value: string }[] | null) ?? [];
    return (
      <table className="cells"><thead><tr><th>Ligne</th><th>Col.</th><th>Avant</th><th>Après</th></tr></thead>
        <tbody>{changes.map((ch, i) => <tr key={i}><td>{ch.row}</td><td>{ch.col}</td><td><del>{olds[i]?.value}</del></td><td><ins>{ch.value}</ins></td></tr>)}</tbody></table>
    );
  }
  return <pre>{JSON.stringify(alt.content, null, 2)}</pre>;
}

export interface CardActions {
  approve: (pid: string, alt: string, confirm: boolean) => Promise<boolean>;
  reject: (pid: string) => Promise<boolean>;
  regenerate: (pid: string, instruction: string) => Promise<boolean>;
  manual: (pid: string, text: string) => Promise<boolean>;
  apply: (p: Proposal, rebase: boolean) => Promise<boolean>;
}

function Spin() { return <span className="spin" aria-hidden />; }

export function ProposalCard({ p, chosen, onChoose, checked, onCheck, actions, currentVersion, lock }: {
  p: Proposal; chosen: string; onChoose: (alt: string) => void; checked: boolean; onCheck: (v: boolean) => void;
  actions: CardActions; currentVersion: number; lock: string | null;
}) {
  const [instruction, setInstruction] = useState("");
  const [showRegen, setShowRegen] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const [manual, setManual] = useState<string | null>(null);
  const alt = p.alternatives.find((a) => a.id === chosen) ?? p.alternatives[0];
  const pending = p.status === "pending_review";
  const destructive = p.operation === "delete_section" || p.operation === "delete_rows";
  const locked = lock !== null;  // one action at a time, across ALL cards
  const on = (name: string) => lock === `${p.id}:${name}`;

  return (
    <article className={`proposal ${p.status}`}>
      <header>
        {pending && <input type="checkbox" checked={checked} onChange={(e) => onCheck(e.target.checked)} title="Sélectionner pour l'action groupée" />}
        <b>{OP_LABEL[p.operation] ?? p.operation}</b>
        <code>{p.target.element_id ?? p.target.after_element_id ?? p.target.key ?? ""}</code>
        <StatusBadge status={p.status} />
        <Badge>base v{p.base_version}</Badge>
        {p.source === "manual" && <Badge>manuelle</Badge>}
        <span className="spacer" />
        <ReviewBadge review={p.validation.review} />
        {p.validation.confidence != null && <Badge>confiance {Math.round(p.validation.confidence * 100)}%</Badge>}
      </header>
      {p.rationale && <p className="rationale">{p.rationale}</p>}
      {p.validation.review && p.validation.review.verdict !== "supported" && <div className="warnbox">Relecteur indépendant ({p.validation.review.reviewer}) : {p.validation.review.reason}</div>}
      {p.stale && <div className="warnbox">Basée sur la v{p.base_version} alors que le document est en v{currentVersion}. L'application est bloquée sauf rebasage explicite (refusé si la cible a changé).</div>}
      {p.error && <div className="error">{p.error}</div>}

      {p.alternatives.length > 1 && (
        <div className="alts" role="radiogroup">
          {p.alternatives.map((a) => (
            <button key={a.id} className={`alt ${a.id === alt.id ? "on" : ""}`} onClick={() => pending && onChoose(a.id)} disabled={!pending && a.id !== alt.id}>
              {a.id.replace("ALT-", "Option ")} {a.id === p.recommended_alternative && <small>★ recommandée</small>}
              <Badge kind={a.validation.fact_preservation === "passed" ? "ok" : a.validation.fact_preservation === "flagged" ? "warn" : ""}>{FACT_LABEL[a.validation.fact_preservation] ?? a.validation.fact_preservation}</Badge>
            </button>
          ))}
        </div>
      )}
      {alt && <Preview p={p} alt={alt} />}
      {alt?.explanation && <p className="muted">{alt.explanation}</p>}
      {alt && alt.validation.issues.length > 0 && (
        <ul className="issues">{alt.validation.issues.map((i, k) => <li key={k}>⚠ {i}</li>)}</ul>
      )}
      {p.evidence.length > 0 && <div className="evidence">{p.evidence.map((e, i) => <span key={i} className="evchip" title={e.explanation}>📍 {e.location}</span>)}</div>}

      {pending && (
        <footer>
          {destructive && <label className="confirm"><input type="checkbox" checked={confirm} onChange={(e) => setConfirm(e.target.checked)} /> Je confirme cette suppression</label>}
          <button className="primary" disabled={locked || (destructive && !confirm)} onClick={() => void actions.approve(p.id, alt.id, confirm)}>{on("approve") && <Spin />}Approuver cette option</button>
          <button className="ghost" disabled={locked} onClick={() => void actions.reject(p.id)}>{on("reject") && <Spin />}Rejeter</button>
          {p.operation === "replace_paragraph" && <button className="ghost" disabled={locked} onClick={() => setShowRegen((v) => !v)}>Autre option…</button>}
          {["replace_paragraph", "set_form_field", "set_metadata"].includes(p.operation) && <button className="ghost" disabled={locked} onClick={() => setManual(String((alt?.content as { text?: string })?.text ?? ""))}>Modifier à la main</button>}
        </footer>
      )}
      {pending && showRegen && (
        <div className="regen">
          <input value={instruction} onChange={(e) => setInstruction(e.target.value)} placeholder="Consigne (ex. plus formel, plus court)" />
          <button className="primary" disabled={locked} onClick={() => void actions.regenerate(p.id, instruction).then((ok) => { if (ok) { setShowRegen(false); setInstruction(""); } })}>{on("regen") ? <><Spin />Génération…</> : "Générer"}</button>
        </div>
      )}
      {pending && manual !== null && (
        <div className="regen manual">
          <textarea value={manual} onChange={(e) => setManual(e.target.value)} rows={4} />
          <div><button className="primary" disabled={locked || !manual.trim()} onClick={() => void actions.manual(p.id, manual).then((ok) => { if (ok) setManual(null); })}>{on("manual") && <Spin />}Créer une proposition manuelle</button>
            <button className="ghost" onClick={() => setManual(null)}>Annuler</button>
            <small className="muted"> Votre texte devient une nouvelle proposition, validée comme les autres, à approuver avant application.</small></div>
        </div>
      )}
      {p.status === "approved" && (
        <footer>
          <button className="primary" disabled={locked || p.stale} onClick={() => void actions.apply(p, false)}>{on("apply") && <Spin />}Appliquer (crée la v{currentVersion + 1})</button>
          {p.stale && <button className="ghost" disabled={locked} onClick={() => void actions.apply(p, true)}>{on("rebase") && <Spin />}Rebaser et appliquer</button>}
          <button className="ghost" disabled={locked} onClick={() => void actions.reject(p.id)}>{on("reject") && <Spin />}Rejeter</button>
        </footer>
      )}
    </article>
  );
}
