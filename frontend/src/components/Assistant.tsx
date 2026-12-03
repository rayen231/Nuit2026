import { useCallback, useEffect, useRef, useState } from "react";
import { api, type ChatMessage, type Doc, type Task } from "../api";
import { useTaskStream } from "../useTaskStream";
import { RunView } from "./RunView";
import { Empty } from "./ui";

const SUGGESTIONS = [
  "Analyse ce rapport : cherche les incohérences et les sections manquantes, puis propose des corrections.",
  "Combien de pages fait ce document ?",
  "Corrige les fautes et clarifie l'introduction.",
];

export function Assistant({ doc, onChanged }: { doc: Doc; onChanged: () => void }) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [taskId, setTaskId] = useState<string | null>(null);
  const [task, setTask] = useState<Task | null>(null);
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const bottom = useRef<HTMLDivElement>(null);

  const refresh = useCallback(async () => {
    setMessages(await api.chat(doc.id));
    if (taskId) setTask(await api.task(taskId));
    onChanged();
  }, [doc.id, taskId, onChanged]);

  // Recover on mount / document change: attach to the most recent task (replays its events).
  useEffect(() => {
    setTaskId(null); setTask(null); setError(null);
    void (async () => {
      setMessages(await api.chat(doc.id));
      const tasks = await api.tasks(doc.id);
      if (tasks[0]) { setTaskId(tasks[0].id); setTask(tasks[0]); }
    })();
  }, [doc.id]);

  const { events, live, done } = useTaskStream(taskId, () => { void refresh(); });
  useEffect(() => { bottom.current?.scrollIntoView({ behavior: "smooth" }); }, [messages, events.length]);

  async function send(msg: string) {
    if (!msg.trim()) return;
    setError(null);
    try {
      const t = await api.createTask(doc.id, msg);
      setMessages((m) => [...m, { role: "user", content: msg, task_id: t.id, created_at: new Date().toISOString() }]);
      setTask(t); setTaskId(t.id); setText("");
    } catch (e) { setError((e as Error).message); }
  }
  const running = task ? ["queued", "running"].includes(task.status) && !done : false;

  return (
    <div className="assistant">
      <div className="chatcol">
        <div className="messages">
          {messages.length === 0 && (
            <Empty>
              <p>Demandez à l'orchestrateur d'analyser, corriger ou interroger « {doc.name} ».</p>
              <div className="suggestions">{SUGGESTIONS.map((s) => <button key={s} className="chip" onClick={() => void send(s)}>{s}</button>)}</div>
            </Empty>
          )}
          {messages.map((m, i) => <div key={i} className={`msg ${m.role}`}><div className="bubble">{m.content}</div></div>)}
          <div ref={bottom} />
        </div>
        {error && <div className="error">{error}</div>}
        <form className="composer" onSubmit={(e) => { e.preventDefault(); void send(text); }}>
          <input value={text} onChange={(e) => setText(e.target.value)} placeholder="Votre demande…" disabled={running} />
          <button className="primary" disabled={running || !text.trim()}>{running ? "…" : "Envoyer"}</button>
        </form>
      </div>
      <div className="runcol">
        {taskId ? <RunView events={events} live={live} done={done} taskStatus={task?.status ?? null}
          onCancel={() => { void api.cancelTask(taskId).then(refresh); }} />
          : <Empty>L'exécution des agents apparaîtra ici en direct : plan, sous-agents, outils, constats.</Empty>}
      </div>
    </div>
  );
}
