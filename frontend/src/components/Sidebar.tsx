import { useRef, useState } from "react";
import { api, type Doc } from "../api";
import { familyIcon, IconChevron, IconHelp, IconMoon, IconPanel, IconPlus, IconSun } from "../icons";
import type { Theme } from "../theme";

const FAMILY_LABEL: Record<string, string> = { textual: "Texte", structured_data: "Données", forms: "Formulaire", visual: "Visuel" };
interface Item { id: number; name: string; status: "wait" | "busy" | "ok" | "err"; msg?: string }

/** Slim icon rail (default) that expands to show document names. Everything the user needs, nothing more. */
export function Sidebar({ docs, selected, onSelect, onUploaded, health, onHelp, theme, onTheme, expanded, onExpand }: {
  docs: Doc[]; selected: string | null; onSelect: (id: string) => void; onUploaded: (d: Doc) => void;
  health: { gemini: boolean; groq: boolean } | null; onHelp: () => void; theme: Theme; onTheme: () => void;
  expanded: boolean; onExpand: () => void;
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
  const busy = queue.some((i) => i.status === "busy" || i.status === "wait");

  return (
    <aside className={`rail ${expanded ? "open" : ""} ${drag ? "drag" : ""}`}
      onDragOver={(e) => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)}
      onDrop={(e) => { e.preventDefault(); setDrag(false); if (e.dataTransfer.files.length) enqueue(e.dataTransfer.files); }}>
      <div className="railtop">
        <div className="logo" title="DocAgent" onClick={onExpand}>D</div>
        {expanded && <div className="brandtext"><b>DocAgent</b><small>Documents + agents IA</small></div>}
        <button className="iconbtn ghostbtn collapse" onClick={onExpand} title={expanded ? "Réduire" : "Développer"} aria-label="Basculer la barre latérale"><span style={{ display: "inline-flex", transform: expanded ? "rotate(180deg)" : "none" }}><IconChevron /></span></button>
      </div>

      <button className="importbtn" data-tour="upload" onClick={() => input.current?.click()} title="Importer des documents (ou glissez-les ici)">
        {busy ? <span className="spin" /> : <IconPlus />}{expanded && <span>{busy ? "Analyse…" : "Importer"}</span>}
      </button>
      <input ref={input} type="file" multiple hidden onChange={(e) => { if (e.target.files?.length) enqueue(e.target.files); e.target.value = ""; }} />

      {queue.some((i) => i.status === "err") && (
        <ul className="upqueue">{queue.filter((i) => i.status === "err").map((i) => (
          <li key={i.id} className="err" title={i.msg}><span className="upname">{i.name}</span>⚠<button onClick={() => setQueue((q) => q.filter((x) => x.id !== i.id))}>×</button></li>))}
        </ul>
      )}

      <nav className="docrail" data-tour="docs">
        {docs.map((d) => {
          const Icon = familyIcon(d.detected_family);
          return (
            <button key={d.id} className={`docitem ${d.id === selected ? "active" : ""}`} onClick={() => onSelect(d.id)} title={`${d.name} · ${FAMILY_LABEL[d.detected_family] ?? d.detected_family} · v${d.current_version}`}>
              <span className={`docicon fam-${d.detected_family}`}><Icon size={18} /></span>
              {expanded && <span className="doctext"><span className="docname">{d.name}</span><small>{FAMILY_LABEL[d.detected_family] ?? d.detected_family} · {d.source_format.toUpperCase()}{d.language ? ` · ${d.language}` : ""} · v{d.current_version}</small></span>}
            </button>
          );
        })}
        {docs.length === 0 && expanded && <p className="railhint">Importez un fichier ou chargez l'exemple (bouton ?).</p>}
      </nav>

      <div className="railbottom">
        <div className="health" title={`Fournisseurs de modèles : Gemini ${health?.gemini ? "OK" : "absent"} · Groq ${health?.groq ? "OK" : "absent"}`}>
          <span className={health?.gemini ? "dot ok" : "dot"} /><span className={health?.groq ? "dot ok" : "dot"} />
          {expanded && <small>{health && !health.gemini && !health.groq ? "Aucune clé API (.env)" : "Modèles connectés"}</small>}
        </div>
        <button className="iconbtn ghostbtn" onClick={onExpand} title={expanded ? "Réduire la barre" : "Afficher les noms"} aria-label="Basculer la barre latérale"><IconPanel /></button>
        <button className="iconbtn ghostbtn" onClick={onTheme} title={theme === "dark" ? "Thème clair" : "Thème sombre"} aria-label="Changer de thème">{theme === "dark" ? <IconSun /> : <IconMoon />}</button>
        <button className="iconbtn ghostbtn" data-tour="help" onClick={onHelp} title="Visite guidée" aria-label="Visite guidée"><IconHelp /></button>
      </div>
    </aside>
  );
}
