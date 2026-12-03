import { useEffect, useState } from "react";
import { api, type AuditRow, type Doc, type ExportRec, type Version } from "../api";
import { fmtDate } from "./ui";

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
  const doExport = async (format: string) => { const e = await api.createExport(doc.id, format); window.open(api.downloadUrl(e.id), "_blank"); await load(); onChanged(); };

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
            </li>
          ))}
        </ul>
      </section>
      <section>
        <h3>Exporter la version actuelle</h3>
        <div className="exportbar">{["docx", "md", "txt"].map((f) => <button key={f} className="primary" onClick={() => void doExport(f)}>{f.toUpperCase()}</button>)}</div>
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
