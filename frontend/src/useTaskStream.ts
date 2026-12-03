import { useEffect, useState } from "react";
import { API, type TaskEvent } from "./api";

const NAMES = ["task_started", "status", "plan_created", "agent_started", "agent_completed", "tool_called",
  "tool_result", "finding_created", "proposal_created", "review_result", "task_completed", "task_failed",
  "task_cancelled", "message_delta"];
const TERMINAL = new Set(["task_completed", "task_failed", "task_cancelled"]);

/** Attach to a task's SSE stream. Replays persisted events, so a page refresh recovers progress. */
export function useTaskStream(taskId: string | null, onTerminal?: (ev: TaskEvent) => void) {
  const [events, setEvents] = useState<TaskEvent[]>([]);
  const [live, setLive] = useState<Record<string, string>>({});
  const [done, setDone] = useState(false);

  useEffect(() => {
    setEvents([]); setLive({}); setDone(false);
    if (!taskId) return;
    const es = new EventSource(`${API}/tasks/${taskId}/events`);
    let finished = false;
    for (const name of NAMES) {
      es.addEventListener(name, (m) => {
        const ev = JSON.parse((m as MessageEvent).data) as TaskEvent;
        if (name === "message_delta") {
          setLive((p) => ({ ...p, [ev.agent ?? "agent"]: ((p[ev.agent ?? "agent"] ?? "") + String(ev.text ?? "")).slice(-1500) }));
          return;
        }
        setEvents((p) => (ev.seq && p.some((x) => x.seq === ev.seq) ? p : [...p, ev]));
        if (name === "agent_completed") setLive((p) => { const n = { ...p }; delete n[ev.agent ?? "agent"]; return n; });
        if (TERMINAL.has(name)) { finished = true; setDone(true); es.close(); onTerminal?.(ev); }
      });
    }
    es.onerror = () => { if (finished) es.close(); };
    return () => es.close();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [taskId]);

  return { events, live, done };
}
