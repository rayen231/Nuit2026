import { useRef, useState } from "react";
import { api, type Doc } from "../api";
import { Badge } from "./ui";

const FAMILY_LABEL: Record<string, string> = { textual: "Texte", structured_data: "Données", forms: "Formulaire", visual: "Visuel" };

export function Sidebar({ docs, selected, onSelect, onUploaded, health }: {
  docs: Doc[]; selected: string | null; onSelect: (id: string) => void; onUploaded: (d: Doc) => void;
  health: { gemini: boolean; groq: boolean } | null;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [drag, setDrag] = useState(false);

  async function upload(file: File) {
    setBusy(true); setError(null);
    try { onUploaded(await api.upload(file)); } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }

  return (
    <aside className="sidebar">
      <div className="brand"><span className="logo">D</span><div><b>DocAgent</b><small>Intelligence documentaire multi-agents</small></div></div>
      <div className={`drop ${drag ? "drag" : ""}`}
        onDragOver={(e) => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)}
        onDrop={(e) => { e.preventDefault(); setDrag(false); const f = e.dataTransfer.files[0]; if (f) void upload(f); }}
        onClick={() => input.current?.click()}>
        <input ref={input} type="file" hidden onChange={(e) => { const f = e.target.files?.[0]; if (f) void upload(f); e.target.value = ""; }} />
        {busy ? "Analyse du fichier (OCR/vision si besoin)…" : "Déposer un document (PDF, DOCX, CSV, XLSX, JSON, image…)"}
      </div>
      {error && <div className="error">{error}</div>}
      <ul className="doclist">
        {docs.map((d) => (
          <li key={d.id} className={d.id === selected ? "active" : ""} onClick={() => onSelect(d.id)}>
            <div className="docname" title={d.name}>{d.name}</div>
            <div className="docmeta">
              <Badge kind={`fam-${d.detected_family}`}>{FAMILY_LABEL[d.detected_family] ?? d.detected_family}</Badge>
              <Badge>{d.source_format.toUpperCase()}</Badge>
              {d.language && <Badge>{d.language}</Badge>}
              <Badge>v{d.current_version}</Badge>
            </div>
          </li>
        ))}
        {docs.length === 0 && <li className="hint">Aucun document. Déposez un fichier pour commencer.</li>}
      </ul>
      <div className="health">
        <span className={health?.gemini ? "dot ok" : "dot"} /> Gemini <span className={health?.groq ? "dot ok" : "dot"} /> Groq
      </div>
    </aside>
  );
}
