import { useEffect, useState } from "react";
import { api, type AuditRow, type Doc, type ExportRec, type Version } from "../api";
import { DiffText, fmtDate } from "./ui";

const ACTION_LABEL: Record<string, string> = {
  document_uploaded: "Document importé", proposal_created: "Proposition créée", proposal_approved: "Proposition approuvée",
  proposal_rejected: "Proposition rejetée", proposal_applied: "Modification appliquée", proposal_failed: "Application échouée",
  finding_created: "Constat enregistré", finding_status_changed: "Constat mis à jour", task_created: "Demande envoyée",
  export_created: "Export créé", alternatives_added: "Options ajoutées", version_restored: "Version restaurée",
};

export function History({ doc, refreshKey, onView, onChanged }: { doc: Doc; refreshKey: number; onView: (v: number) => void; onChanged: () => void }) {
  const [versions, setVersions] = useState<Version[]>([]);
  const [audit, setAudit] = useState<AuditRow[]>([]);
  const [exports, setExports] = useState<ExportRec[]>([]);
  const load = async () => {
    const [v, a, e] = await Promise.all([api.versions(doc.id), api.audit(doc.id), api.exports(doc.id)]);
    setVersions(v); setAudit(a); setExports(e);
  };
  useEffect(() => { void load(); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [doc.id, refreshKey]);
  const [error, setError] = useState<string | null>(null);
  const [cmp, setCmp] = useState<{ a: number; b: number } | null>(null);
  const [changes, setChanges] = useState<{ kind: string; element_id: string; before?: string; after?: string; location?: string }[] | null>(null);
  const formats = doc.detected_family === "structured_data" ? ["xlsx", "csv", "pdf"] : doc.detected_family === "forms" ? ["json", "pdf"]
    : doc.detected_family === "visual" ? ["pdf", "md"] : ["docx", "pdf", "md", "txt"];
  const doExport = async (format: string) => {
    setError(null);
    try { const e = await api.createExport(doc.id, format); window.open(api.downloadUrl(e.id), "_blank"); await load(); onChanged(); }
    catch (e) { setError((e as Error).message); }
  };
  const restore = async (v: number) => {
    if (!window.confirm(`Restaurer la version v${v} ? Une NOUVELLE version v${doc.current_version + 1} sera créée (l'historique n'est jamais modifié ; les propositions en attente deviendront obsolètes).`)) return;
    setError(null);
    try { await api.restore(doc.id, v); await load(); onChanged(); } catch (e) { setError((e as Error).message); }
  };
  useEffect(() => {
    if (!cmp) { setChanges(null); return; }
    void api.diff(doc.id, cmp.a, cmp.b).then((d) => setChanges(d.changes)).catch((e) => setError((e as Error).message));
  }, [cmp, doc.id]);

  return (
    <div className="history">
      <section>
        <h3>Versions</h3>
        <ul className="vlist">
          {versions.map((v) => (
            <li key={v.id}>
              <b>v{v.version_number}</b> {v.version_number === doc.current_version && <span className="badge ok">actuelle</span>}
              <span className="muted"> {v.note} · {v.created_by} · {fmtDate(v.created_at)} · <code>{v.checksum.slice(0, 8)}</code></span>
              <button className="ghost" onClick={() => onView(v.version_number)}>Voir</button>
              {v.version_number !== doc.current_version && <button className="ghost" onClick={() => void restore(v.version_number)}>Restaurer</button>}
            </li>
          ))}
        </ul>
      </section>
      {versions.length > 1 && (
        <section>
          <h3>Comparer deux versions</h3>
          <div className="exportbar">
            <select value={cmp?.a ?? ""} onChange={(e) => setCmp({ a: Number(e.target.value), b: cmp?.b ?? doc.current_version })}><option value="" disabled>de…</option>{versions.map((v) => <option key={v.id} value={v.version_number}>v{v.version_number}</option>)}</select>
            <select value={cmp?.b ?? ""} onChange={(e) => setCmp({ a: cmp?.a ?? 0, b: Number(e.target.value) })}><option value="" disabled>à…</option>{versions.map((v) => <option key={v.id} value={v.version_number}>v{v.version_number}</option>)}</select>
          </div>
          {changes && changes.length === 0 && <p className="muted">Aucune différence.</p>}
          {changes?.map((c, i) => (
            <div key={i} className="card" style={{ marginBottom: 8 }}>
              <div className="cardtitle"><code>{c.element_id}</code> <span className={`badge ${c.kind === "added" ? "ok" : c.kind === "removed" ? "sev-high" : "warn"}`}>{c.kind}</span> <small className="muted">{c.location}</small></div>
              <DiffText before={c.before ?? ""} after={c.after ?? ""} side="both" />
            </div>))}
        </section>)}
      <section>
        <h3>Exporter la version actuelle</h3>
        {error && <div className="error">{error}</div>}
        <div className="exportbar">{formats.map((f) => <button key={f} className="primary" onClick={() => void doExport(f)}>{f.toUpperCase()}</button>)}</div>
        <ul className="vlist">{exports.map((e) => <li key={e.id}><a href={api.downloadUrl(e.id)}>{e.filename}</a> <span className="muted">v{e.source_version} · {fmtDate(e.created_at)}</span></li>)}</ul>
      </section>
      <section>
        <h3>Journal d'audit</h3>
        <ul className="audit">
          {audit.map((a) => (
            <li key={a.id}><span className="muted">{fmtDate(a.ts)}</span> <b>{ACTION_LABEL[a.action] ?? a.action}</b> <span className="muted">({a.actor_type}) {a.resource_id}</span></li>
          ))}
        </ul>
      </section>
    </div>
  );
}
