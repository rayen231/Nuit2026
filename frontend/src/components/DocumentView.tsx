import { useEffect, useState } from "react";
import { api, type Doc, type Structure } from "../api";
import { Badge } from "./ui";

function DocTable({ rows }: { rows: string[][] }) {
  const [all, setAll] = useState(false);
  const shown = all ? rows : rows.slice(0, 41);
  return (
    <>
      <table className="doctable"><tbody>{shown.map((r, i) => (
        <tr key={i}>{i === 0 ? <th>#</th> : <td className="muted">{i}</td>}{r.map((c, j) => i === 0 ? <th key={j}>{c}</th> : <td key={j}>{c}</td>)}</tr>))}</tbody></table>
      {rows.length > 41 && <button className="ghost" onClick={() => setAll(!all)}>{all ? "Réduire" : `Afficher les ${rows.length - 1} lignes`}</button>}
    </>
  );
}

export function DocumentView({ doc, version, onVersion, refreshKey }: { doc: Doc; version: number | null; onVersion: (v: number | null) => void; refreshKey: number }) {
  const [s, setS] = useState<Structure | null>(null);
  const [versions, setVersions] = useState<number[]>([]);
  const [q, setQ] = useState("");
  useEffect(() => { void api.versions(doc.id).then((v) => setVersions(v.map((x) => x.version_number))); }, [doc.id, refreshKey]);
  useEffect(() => { void api.structure(doc.id, version ?? undefined).then(setS); }, [doc.id, version, refreshKey]);
  if (!s) return <div className="empty">Chargement…</div>;
  const needle = q.trim().toLowerCase();
  return (
    <div className="docview">
      <div className="docbar">
        <label>Version <select value={version ?? s.version} onChange={(e) => onVersion(Number(e.target.value))}>
          {versions.map((v) => <option key={v} value={v}>v{v}{v === doc.current_version ? " (actuelle)" : ""}</option>)}</select></label>
        <input className="search" placeholder="Rechercher dans le document…" value={q} onChange={(e) => setQ(e.target.value)} />
        <Badge>{s.elements.length} éléments</Badge>{s.info.page_count && <Badge>{s.info.page_count} page(s)</Badge>}
      </div>
      <div className="docbody">
        <nav className="outline">
          <b>Plan</b>
          {s.outline.map((h) => <a key={h.id} style={{ paddingLeft: (h.level - 1) * 12 }} href={`#el-${h.id}`}>{h.title}</a>)}
        </nav>
        <div className="elements">
          {s.elements.map((e) => {
            const hit = needle && e.content.toLowerCase().includes(needle);
            const meta = <span className="elmeta">{e.id}{e.source.page ? ` · p.${e.source.page}` : ""}</span>;
            if (e.type === "heading") return <div key={e.id} id={`el-${e.id}`} className={`el h h${e.level} ${hit ? "hit" : ""}`}>{meta}<div>{e.content}</div></div>;
            if (e.type === "image") return (
              <figure key={e.id} id={`el-${e.id}`} className={`el imagefig ${hit ? "hit" : ""}`}>{meta}
                {e.data.asset && <img src={api.assetUrl(doc.id, e.id)} alt={e.content.slice(0, 80)} loading="lazy" />}
                <figcaption><Badge>{e.data.kind ?? "image"}</Badge>{e.data.confidence != null && <Badge>OCR {Math.round(e.data.confidence * 100)}%</Badge>}
                  {e.data.needs_review && <Badge kind="warn">à vérifier</Badge>}{e.data.decorative && <Badge>décoratif</Badge>}
                  <p>{e.content}</p>{(e.data.unreadable ?? []).length > 0 && <p className="muted">Illisible : {(e.data.unreadable ?? []).join(" ; ")}</p>}</figcaption></figure>);
            if (e.type === "field") return (
              <div key={e.id} id={`el-${e.id}`} className={`el formfield ${hit ? "hit" : ""} ${e.content.trim() ? "" : "empty"}`}>{meta}
                <label>{e.data.label ?? e.data.name}{e.data.required ? <b className="req"> *</b> : null}{e.data.required_if ? <small className="muted"> (conditionnel)</small> : null}</label>
                <div className="fieldvalue">{e.content.trim() ? e.content : <i>— vide —</i>}</div>
                <Badge>{e.data.field_type}</Badge></div>);
            if (e.type === "table") return (
              <div key={e.id} id={`el-${e.id}`} className={`el ${hit ? "hit" : ""}`}>{meta}
                {e.metadata?.source === "ocr" && <Badge kind={e.metadata.needs_review ? "warn" : ""}>OCR {Math.round((e.metadata.confidence ?? 0) * 100)}%</Badge>}<DocTable rows={e.data.rows ?? []} /></div>);
            const ocr = e.metadata?.source === "ocr";
            return <div key={e.id} id={`el-${e.id}`} className={`el ${e.type} ${hit ? "hit" : ""} ${ocr && e.metadata?.needs_review ? "lowconf" : ""}`}>{meta}<p>{e.type === "list_item" ? "• " : ""}{e.content}{ocr && e.metadata?.confidence != null && <Badge kind={e.metadata.needs_review ? "warn" : ""}>OCR {Math.round(e.metadata.confidence * 100)}%{e.metadata.needs_review ? " · à vérifier" : ""}</Badge>}</p></div>;
          })}
        </div>
      </div>
    </div>
  );
}
