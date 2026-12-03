import type { Plan, TaskEvent } from "../api";
import { Badge } from "./ui";

const STATUS_TEXT: Record<string, string> = {
  planning: "Planification…", fallback: "Bascule vers un autre fournisseur", model_error: "Erreur du modèle (nouvelle tentative)",
  invalid_json_retry: "JSON invalide, nouvelle tentative", empty_retry: "Réponse vide, relance", context_trim: "Réduction du contexte",
  cooldown_skip: "Fournisseur en pause (quota)", overflow_recovery: "Contexte trop long, réduction",
};

interface Props { events: TaskEvent[]; live: Record<string, string>; done: boolean; taskStatus: string | null; onCancel?: () => void }

export function RunView({ events, live, done, taskStatus, onCancel }: Props) {
  const plan = [...events].reverse().find((e) => e.event === "plan_created")?.plan as Plan | undefined;
  const agents = new Map<string, { status: string; goal?: string; summary?: string }>();
  for (const e of events) {
    if (e.event === "agent_started") agents.set(String(e.agent), { status: "running", goal: String(e.goal ?? "") });
    if (e.event === "agent_completed") agents.set(String(e.agent), { ...(agents.get(String(e.agent)) ?? {}), status: String(e.exit_reason ?? "completed"), summary: String(e.summary ?? "") });
  }
  const results = new Map<string, TaskEvent>();
  for (const e of events) if (e.event === "tool_result") results.set(String(e.call_id), e);
  const running = !done && (taskStatus === "running" || taskStatus === "queued" || taskStatus === null);
  const timeline = events.filter((e) => ["tool_called", "finding_created", "proposal_created", "status", "review_result"].includes(e.event));

  return (
    <div className="runview">
      <div className="runhead">
        <b>Exécution</b>
        {running ? <Badge kind="st-running">En cours</Badge> : <Badge kind={`st-${taskStatus}`}>{taskStatus === "completed" ? "Terminé" : taskStatus === "failed" ? "Échec" : taskStatus === "cancelled" ? "Annulé" : taskStatus}</Badge>}
        {running && onCancel && <button className="ghost danger" onClick={onCancel}>Annuler</button>}
      </div>
      {plan && (
        <div className="card plan">
          <div className="cardtitle">Plan de l'orchestrateur <Badge>{plan.strategy}</Badge> <Badge>{plan.complexity}</Badge></div>
          {plan.rationale && <p className="muted">{plan.rationale}</p>}
          {plan.tasks.map((t, i) => <div key={i} className="plantask">→ <b>{t.agent}</b> : {t.goal}</div>)}
          {plan.strategy === "direct" && <div className="plantask">Réponse directe avec outils de lecture, sans sous-agent.</div>}
        </div>
      )}
      {agents.size > 0 && (
        <div className="agents">
          {[...agents.entries()].map(([name, a]) => (
            <div key={name} className={`agentchip ${a.status === "running" ? "run" : a.status === "completed" ? "ok" : "bad"}`}>
              <span className="pulse" /> <b>{name}</b> <small>{a.status === "running" ? "travaille…" : a.status}</small>
            </div>
          ))}
        </div>
      )}
      <ol className="timeline">
        {timeline.map((e, i) => {
          if (e.event === "tool_called") {
            const r = results.get(String(e.call_id));
            return (
              <li key={i} className={r ? (r.error ? "tl bad" : "tl") : "tl pending"}>
                <span className="tl-dot" /> <code>{String(e.tool)}</code>
                <span className="muted"> {JSON.stringify(e.args ?? {}).slice(0, 110)}</span>
                {r && <div className="tl-result">{String(r.preview ?? "").slice(0, 160)}</div>}
              </li>
            );
          }
          if (e.event === "finding_created") return <li key={i} className="tl finding"><span className="tl-dot" /> <Badge kind={`sev-${e.severity}`}>{String(e.severity)}</Badge> Constat : {String(e.description)}</li>;
          if (e.event === "proposal_created") return <li key={i} className="tl proposal"><span className="tl-dot" /> Proposition <b>{String(e.proposal_id)}</b> ({String(e.operation)}) <Badge kind={e.fact_preservation === "passed" ? "ok" : e.fact_preservation === "flagged" ? "warn" : ""}>faits : {String(e.fact_preservation)}</Badge></li>;
          if (e.event === "review_result") return <li key={i} className="tl proposal"><span className="tl-dot" /> 🔎 Revue indépendante{e.reviewer ? ` (${String(e.reviewer)})` : ""} : {e.status === "skipped" ? "indisponible" : `${String(e.supported ?? 0)} étayé(s), ${String(e.needs_attention ?? 0)} à vérifier, ${String(e.unsupported ?? 0)} non étayé(s)`}</li>;
          return <li key={i} className="tl status"><span className="tl-dot" /> {STATUS_TEXT[String(e.kind)] ?? String(e.kind)}</li>;
        })}
      </ol>
      {Object.entries(live).map(([agent, text]) => text && <div key={agent} className="livetext"><small>{agent}</small>{text}<span className="cursor" /></div>)}
    </div>
  );
}
