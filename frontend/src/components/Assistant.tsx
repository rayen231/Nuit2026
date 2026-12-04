import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, type ChatMessage, type Doc, type Task } from "../api";
import { useToast } from "../toast";
import { useTaskStream } from "../useTaskStream";
import type { ProposalsCtl } from "../useProposals";
import { FindingsPanel } from "./Review";
import { ProposalList } from "./ProposalList";
import { RunView } from "./RunView";
import { IconClip, IconSend } from "../icons";
import { Badge, RichText } from "./ui";

const SUGGESTIONS: Record<string, string[]> = {
  textual: ["Fais un audit complet de ce document (qualité, cohérence, complétude).", "Corrige les fautes et clarifie l'introduction.", "Combien de pages fait ce document ?"],
  structured_data: ["Audite ce fichier : doublons, valeurs manquantes, formats, valeurs aberrantes, et nettoie ce qui peut l'être.", "Quelles colonnes contiennent des valeurs manquantes ?"],
  forms: ["Valide ce formulaire : champs manquants, formats invalides, incohérences. Sans inventer de données."],
  visual: ["Analyse ce scan : qualité de l'OCR, zones à vérifier, cohérence du tableau avec le texte.", "Décris cette image."],
};

/** Inline results of one analysis: findings + proposals you can approve and apply right here. */
function TaskResults({ doc, docs, ctl, task }: { doc: Doc; docs: Doc[]; ctl: ProposalsCtl; task: Task }) {
  const pids = task.output?.proposal_ids ?? [];
  const fids = new Set(task.output?.finding_ids ?? []);
  const findings = ctl.findings.filter((f) => fids.has(f.id));
  if (pids.length === 0 && findings.length === 0) return null;
  return (
    <div className="inlineresults" data-tour="results">
      <div className="irhead"><b>Résultat de l'analyse</b> <Badge>{findings.length} constat(s)</Badge> <Badge>{pids.length} proposition(s)</Badge>
        <small className="muted"> Rien n'est modifié tant que vous n'avez pas approuvé puis appliqué.</small></div>
      {findings.length > 0 && (
        <details className="irfindings" open={pids.length === 0}>
          <summary>Voir les {findings.length} constat(s) avec preuves</summary>
          <FindingsPanel findings={findings} dims={ctl.dims} names={Object.fromEntries(docs.map((d) => [d.id, d.name]))} ctl={ctl} limit={6} />
        </details>
      )}
      {pids.length > 0 && <ProposalList doc={doc} ctl={ctl} only={pids} compact empty="" />}
    </div>
  );
}

export function Assistant({ doc, docs, ctl, onChanged, onJourney, autoPrompt, usedPrompt }: {
  doc: Doc; docs: Doc[]; ctl: ProposalsCtl; onChanged: () => void; onJourney: (s: { hasChat: boolean; running: boolean }) => void;
  autoPrompt: string | null; usedPrompt: () => void;
}) {
  const toast = useToast();
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [tasks, setTasks] = useState<Task[]>([]);
  const [taskId, setTaskId] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [extra, setExtra] = useState<string[]>([]);
  const [files, setFiles] = useState<{ id: string; name: string; url: string }[]>([]);
  const [showRun, setShowRun] = useState(true);
  const [sending, setSending] = useState(false);
  const picker = useRef<HTMLInputElement>(null);
  const bottom = useRef<HTMLDivElement>(null);

  const refresh = useCallback(async () => {
    const [m, t] = await Promise.all([api.chat(doc.id), api.tasks(doc.id)]);
    setMessages(m); setTasks(t);
    onChanged();
  }, [doc.id, onChanged]);

  useEffect(() => {
    setTaskId(null); setExtra([]); setMessages([]); setTasks([]);
    void (async () => {
      const [m, t] = await Promise.all([api.chat(doc.id), api.tasks(doc.id)]);
      setMessages(m); setTasks(t);
      if (t[0]) setTaskId(t[0].id);
    })();
  }, [doc.id]);

  const { events, live, done } = useTaskStream(taskId, () => { void refresh(); });
  const task = useMemo(() => tasks.find((t) => t.id === taskId) ?? null, [tasks, taskId]);
  const running = !!task && ["queued", "running"].includes(task.status) && !done;
  useEffect(() => { onJourney({ hasChat: messages.length > 0, running }); }, [messages.length, running, onJourney]);
  useEffect(() => { bottom.current?.scrollIntoView({ behavior: "smooth", block: "end" }); }, [messages.length, running, ctl.proposals.length]);

  // live one-line status shown inside the chat while agents work
  const last = [...events].reverse().find((e) => ["tool_called", "agent_started", "finding_created", "proposal_created", "review_result", "plan_created"].includes(e.event));
  const statusLine = !last ? "Planification…" : last.event === "plan_created" ? "Plan établi, les agents démarrent…"
    : last.event === "agent_started" ? `Agent « ${String(last.agent)} » démarre…` : last.event === "tool_called" ? `${String(last.agent ?? "agent")} · outil ${String(last.tool)}`
    : last.event === "finding_created" ? `Constat : ${String(last.description).slice(0, 80)}` : last.event === "proposal_created" ? `Proposition ${String(last.proposal_id)} créée`
    : "Revue indépendante…";

  async function attach(file: File) {
    try {
      const a = await api.attach(doc.id, file);
      setFiles((f) => [...f, { id: a.id, name: a.filename, url: URL.createObjectURL(file) }]);
    } catch (e) { toast.error((e as Error).message); }
  }

  async function send(msg: string) {
    if (!msg.trim() || running || sending) return;
    setSending(true);
    try {
      const t = await api.createTask(doc.id, msg, files.map((f) => f.id), extra);
      setMessages((m) => [...m, { role: "user", content: files.length ? `${msg}\n📎 ${files.map((f) => f.name).join(", ")}` : msg, task_id: t.id, created_at: new Date().toISOString() }]);
      setTasks((x) => [t, ...x]); setTaskId(t.id); setText(""); setFiles([]);
    } catch (e) { toast.error((e as Error).message); } finally { setSending(false); }
  }

  useEffect(() => {  // guided-tour demo: send the sample analysis once, when the assistant is idle
    if (autoPrompt && !running && !sending) { usedPrompt(); void send(autoPrompt); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoPrompt]);

  const taskOf = (id: string | null) => tasks.find((t) => t.id === id) ?? null;
  const suggestions = SUGGESTIONS[doc.detected_family] ?? SUGGESTIONS.textual;

  return (
    <div className={`assistant ${showRun ? "" : "norun"}`}>
      <div className="chatcol">
        <div className="messages">
          {messages.length === 0 && (
            <div className="welcome">
              <h3>Que voulez-vous faire de « {doc.name} » ?</h3>
              <p className="muted">L'orchestrateur choisit la bonne stratégie (réponse directe, un agent, ou plusieurs agents en parallèle), puis vous proposez/validez les modifications ici même.</p>
              <div className="suggestions">{suggestions.map((s) => <button key={s} className="chip" onClick={() => void send(s)}>{s}</button>)}</div>
            </div>
          )}
          {messages.map((m, i) => (
            <div key={i}>
              <div className={`msg from-${m.role}`}><div className="bubble"><RichText text={m.content} /></div></div>
              {m.role === "assistant" && taskOf(m.task_id) && <TaskResults doc={doc} docs={docs} ctl={ctl} task={taskOf(m.task_id)!} />}
            </div>
          ))}
          {running && (
            <div className="msg from-assistant"><div className="bubble working"><span className="dots"><i /><i /><i /></span> {statusLine}
              <button className="ghost danger" onClick={() => { void api.cancelTask(taskId!).then(refresh); }}>Annuler</button></div></div>
          )}
          {task && !running && (task.status === "failed" || task.status === "cancelled") && (
            <div className="msg from-assistant"><div className="bubble errorbubble">{task.status === "cancelled" ? "Analyse annulée." : `L'analyse a échoué : ${task.error ?? "erreur inconnue"}`}</div></div>
          )}
          <div ref={bottom} />
        </div>

        {docs.length > 1 && (
          <div className="attachrow" title="Les agents comparent alors les documents entre eux (agent inter-documents)">
            <small className="muted">Comparer avec :</small>
            {docs.filter((d) => d.id !== doc.id).map((d) => (
              <label key={d.id} className={`attachchip ${extra.includes(d.id) ? "on" : ""}`}>
                <input type="checkbox" checked={extra.includes(d.id)} onChange={(e) => setExtra((x) => e.target.checked ? [...x, d.id] : x.filter((y) => y !== d.id))} /> {d.name}
              </label>))}
          </div>)}
        {files.length > 0 && <div className="attachrow">{files.map((f) => (
          <span key={f.id} className="attachchip"><img src={f.url} alt="" />{f.name}<button type="button" onClick={() => setFiles((x) => x.filter((y) => y.id !== f.id))}>×</button></span>))}</div>}
        <form className="composer" data-tour="composer" onSubmit={(e) => { e.preventDefault(); void send(text); }}>
          <input ref={picker} type="file" accept="image/*" hidden onChange={(e) => { const f = e.target.files?.[0]; if (f) void attach(f); e.target.value = ""; }} />
          <button type="button" className="iconbtn ghostbtn" title="Joindre une image (analysée par le modèle de vision)" aria-label="Joindre une image" onClick={() => picker.current?.click()}><IconClip /></button>
          <input value={text} onChange={(e) => setText(e.target.value)} placeholder={running ? "Vous pourrez écrire la suite quand l'analyse sera terminée…" : "Votre demande…"} />
          <button className="primary sendbtn" disabled={running || sending || !text.trim()} aria-label="Envoyer">{sending ? <span className="spin" /> : <IconSend />}</button>
        </form>
      </div>

      <div className="runcol" data-tour="run">
        <button className="ghost runtoggle" onClick={() => setShowRun((v) => !v)}>{showRun ? "Masquer le détail d'exécution ›" : "‹ Voir le détail d'exécution"}</button>
        {showRun && (taskId
          ? <RunView events={events} live={live} done={done} taskStatus={task?.status ?? null} onCancel={() => { void api.cancelTask(taskId).then(refresh); }} />
          : <div className="empty">L'exécution des agents apparaîtra ici en direct : plan, sous-agents, outils, constats.</div>)}
      </div>
    </div>
  );
}
