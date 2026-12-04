import { useRef, useState } from "react";
import { api, type Doc } from "../api";
import { Badge } from "./ui";

const FAMILY_LABEL: Record<string, string> = { textual: "Texte", structured_data: "Données", forms: "Formulaire", visual: "Visuel" };
interface Item { id: number; name: string; status: "wait" | "busy" | "ok" | "err"; msg?: string }

export function Sidebar({ docs, selected, onSelect, onUploaded, health, onHelp }: {
  docs: Doc[]; selected: string | null; onSelect: (id: string) => void; onUploaded: (d: Doc) => void;
  health: { gemini: boolean; groq: boolean } | null; onHelp: () => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [queue, setQueue] = useState<Item[]>([]);
  const running = useRef(false);
  const seq = useRef(0);
  const pendingFiles = useRef<{ id: number; file: File }[]>([]);
  const [drag, setDrag] = useState(false);

  // Uploads run one after the other in the background: the rest of the UI stays usable.
  async function pump() {
    if (running.current) return;
    running.current = true;
    while (pendingFiles.current.length) {
      const { id, file } = pendingFiles.current.shift()!;
      setQueue((q) => q.map((i) => (i.id === id ? { ...i, status: "busy" } : i)));
      try {
        const d = await api.upload(file);
        onUploaded(d);
        setQueue((q) => q.map((i) => (i.id === id ? { ...i, status: "ok" } : i)));
        setTimeout(() => setQueue((q) => q.filter((i) => i.id !== id)), 2500);
      } catch (e) {
        setQueue((q) => q.map((i) => (i.id === id ? { ...i, status: "err", msg: (e as Error).message } : i)));
      }
    }
    running.current = false;
  }
  function enqueue(files: FileList | File[]) {
    const items = [...files].map((file) => ({ id: ++seq.current, file }));
    pendingFiles.current.push(...items);
    setQueue((q) => [...q, ...items.map((i) => ({ id: i.id, name: i.file.name, status: "wait" as const }))]);
    void pump();
  }

  return (
    <aside className="sidebar">
      <div className="brand"><span className="logo">D</span><div><b>DocAgent</b><small>Intelligence documentaire multi-agents</small></div>
        <button className="help" data-tour="help" title="Visite guidée et exemples" onClick={onHelp}>?</button></div>
      <div className={`drop ${drag ? "drag" : ""}`} data-tour="upload"
        onDragOver={(e) => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)}
        onDrop={(e) => { e.preventDefault(); setDrag(false); if (e.dataTransfer.files.length) enqueue(e.dataTransfer.files); }}
        onClick={() => input.current?.click()}>
        <input ref={input} type="file" multiple hidden onChange={(e) => { if (e.target.files?.length) enqueue(e.target.files); e.target.value = ""; }} />
        <b>+ Importer</b><span>PDF, DOCX, CSV, XLSX, JSON, image… (glisser-déposer)</span>
      </div>
      {queue.length > 0 && (
        <ul className="upqueue">
          {queue.map((i) => (
            <li key={i.id} className={i.status}><span className="upname" title={i.msg ?? i.name}>{i.name}</span>
              <span>{i.status === "busy" ? <><span className="spin" /> analyse</> : i.status === "wait" ? "en attente" : i.status === "ok" ? "✓" : "⚠ " + (i.msg ?? "")}</span>
              {i.status === "err" && <button onClick={() => setQueue((q) => q.filter((x) => x.id !== i.id))}>×</button>}</li>
          ))}
        </ul>
      )}
      <ul className="doclist" data-tour="docs">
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
        {docs.length === 0 && <li className="hint">Aucun document pour l'instant. Importez un fichier ou chargez l'exemple (bouton ?).</li>}
      </ul>
      <div className="health" title="Fournisseurs de modèles configurés">
        <span className={health?.gemini ? "dot ok" : "dot"} /> Gemini <span className={health?.groq ? "dot ok" : "dot"} /> Groq
        {health && !health.gemini && !health.groq && <span className="muted"> · aucune clé API : voir .env</span>}
      </div>
    </aside>
  );
}
