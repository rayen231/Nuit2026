export const API: string = import.meta.env.VITE_API_URL ?? "http://localhost:8000";

export interface Doc {
  id: string; name: string; mime_type: string; source_format: string; detected_family: string;
  families: string[]; flags: string[]; title: string | null; language: string | null;
  page_count: number | null; current_version: number; status: string; created_at: string; updated_at: string;
}
export interface Element {
  id: string; type: "heading" | "paragraph" | "list_item" | "table" | "image" | "field"; content: string;
  level: number | null; parent_id: string | null;
  metadata?: { source?: string; confidence?: number; needs_review?: boolean };
  data: { asset?: string; kind?: string; confidence?: number | null; needs_review?: boolean; unreadable?: string[]; decorative?: boolean; analysis_error?: string; rows?: string[][]; name?: string; label?: string; field_type?: string; required?: boolean; required_if?: { field: string; equals?: string } | null };
  source: { page: number | null; order: number; locator: string };
}
export interface Structure {
  version: number; info: { title: string | null; language: string | null; page_count: number | null; families: string[] };
  outline: { id: string; level: number; title: string; page: number | null }[]; elements: Element[];
}
export interface Review { verdict: "supported" | "needs_attention" | "unsupported"; reason: string; reviewer: string; independent?: boolean }
export interface Validation { schema_valid: boolean; fact_preservation: string; issues: string[]; confidence?: number | null; review?: Review }
export interface Alternative { id: string; content: Record<string, unknown>; original: unknown; explanation: string; validation: Validation }
export interface Evidence { source_id: string; location: string; explanation: string }
export interface Proposal {
  id: string; document_id: string; base_version: number; task_id: string | null; operation: string;
  target: Record<string, string | null>; original: unknown; rationale: string; evidence: Evidence[];
  validation: Validation; status: string; source: string; recommended_alternative: string | null;
  error: string | null; stale: boolean; alternatives: Alternative[]; created_at: string;
}
export interface FindingEvidence { document_id?: string; element_id: string; quote: string; explanation: string; location: string; verified: boolean }
export interface Finding {
  id: string; document_id: string; task_id: string | null; agent: string | null; finding_type: string;
  severity: "low" | "medium" | "high"; description: string; evidence: FindingEvidence[]; status: string; created_at: string;
  dimension: string | null; review: Review | null; documents?: string[];
}
export interface QualityDim { dimension: string; question: string; status: "issues_found" | "no_issues_found" | "not_assessed"; findings: number; severity: { high: number; medium: number; low: number }; covered_by: string[] }
export interface Plan { strategy: string; complexity: string; rationale: string; tasks: { agent: string; goal: string; document_ids: string[] }[] }
export interface Task {
  id: string; kind: string; parent_task_id: string | null; agent: string | null; input: string; status: string;
  plan: Plan | null; output: { answer?: string; proposal_ids?: string[]; finding_ids?: string[]; summary?: string } | null;
  error: string | null; exit_reason: string | null; tokens: number; created_at: string; completed_at: string | null;
}
export interface TaskEvent { event: string; task_id: string; ts: string; seq?: number; agent?: string; [k: string]: unknown }
export interface Version { id: string; version_number: number; checksum: string; note: string | null; created_by: string; created_at: string }
export interface AuditRow { id: number; ts: string; actor_type: string; actor_id: string; action: string; resource_type: string; resource_id: string; metadata: Record<string, unknown> }
export interface ExportRec { id: string; format: string; source_version: number; filename: string; created_at: string }
export interface ChatMessage { role: "user" | "assistant"; content: string; task_id: string | null; created_at: string }

export class ApiError extends Error {
  status: number;
  code: string;
  constructor(status: number, code: string, message: string) { super(message); this.status = status; this.code = code; }
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API}${path}`, init);
  if (!res.ok) {
    let code = "error", message = res.statusText;
    try {
      const body = await res.json();
      const d = body.detail ?? body;
      if (typeof d === "string") message = d; else { code = d.code ?? code; message = d.message ?? JSON.stringify(d); }
    } catch { /* keep statusText */ }
    throw new ApiError(res.status, code, message);
  }
  return res.json() as Promise<T>;
}
const post = <T,>(path: string, body: unknown = {}, headers: Record<string, string> = {}) =>
  req<T>(path, { method: "POST", headers: { "content-type": "application/json", ...headers }, body: JSON.stringify(body) });

export const api = {
  health: () => req<{ status: string; providers: { gemini: boolean; groq: boolean } }>("/health"),
  documents: () => req<Doc[]>("/documents"),
  upload: (file: File) => { const f = new FormData(); f.append("file", file); return req<Doc>("/documents/upload", { method: "POST", body: f }); },
  structure: (id: string, version?: number) => req<Structure>(`/documents/${id}/structure${version === undefined ? "" : `?version=${version}`}`),
  versions: (id: string) => req<Version[]>(`/documents/${id}/versions`),
  audit: (id: string) => req<AuditRow[]>(`/documents/${id}/audit`),
  exports: (id: string) => req<ExportRec[]>(`/documents/${id}/exports`),
  createExport: (id: string, format: string, version?: number) => post<ExportRec>(`/documents/${id}/exports`, { format, version }),
  proposals: (id: string) => req<Proposal[]>(`/documents/${id}/proposals`),
  findings: (id: string) => req<Finding[]>(`/documents/${id}/findings`),
  quality: (id: string) => req<{ dimensions: QualityDim[]; note: string }>(`/documents/${id}/quality`),
  setFindingStatus: (fid: string, status: string) => req<Finding>(`/findings/${fid}/status`, { method: "PATCH", headers: { "content-type": "application/json" }, body: JSON.stringify({ status }) }),
  approve: (pid: string, alternative_id: string, confirm = false) => post<Proposal>(`/proposals/${pid}/approve`, { alternative_id, confirm }),
  reject: (pid: string, reason = "") => post<Proposal>(`/proposals/${pid}/reject`, { reason }),
  manualEdit: (pid: string, content: string) => post<Proposal>(`/proposals/${pid}/manual-edit`, { content }),
  restore: (docId: string, version: number) => post<{ version: number }>(`/documents/${docId}/versions/${version}/restore`),
  diff: (docId: string, a: number, b: number) => req<{ changes: { kind: string; element_id: string; type: string; before?: string; after?: string; location?: string }[] }>(`/documents/${docId}/diff?a=${a}&b=${b}`),
  regenerate: (pid: string, instruction = "") => post<Proposal>(`/proposals/${pid}/regenerate`, { instruction }),
  apply: (docId: string, proposal_ids: string[], rebase = false) =>
    post<{ version: number; applied: string[] }>(`/documents/${docId}/proposals/apply`, { proposal_ids, rebase }, { "Idempotency-Key": crypto.randomUUID() }),
  chat: (id: string) => req<ChatMessage[]>(`/documents/${id}/chat`),
  tasks: (id: string) => req<Task[]>(`/documents/${id}/tasks`),
  task: (tid: string) => req<Task>(`/tasks/${tid}`),
  agents: (tid: string) => req<Task[]>(`/tasks/${tid}/agents`),
  createTask: (document_id: string, message: string, attachment_ids: string[] = [], document_ids: string[] = []) => post<Task>("/tasks", { document_id, message, attachment_ids, document_ids }),
  attach: (docId: string, file: File) => { const f = new FormData(); f.append("file", file); return req<{ id: string; filename: string; mime: string }>(`/documents/${docId}/attachments`, { method: "POST", body: f }); },
  assetUrl: (docId: string, elementId: string) => `${API}/documents/${docId}/assets/${elementId}`,
  cancelTask: (tid: string) => post<Task>(`/tasks/${tid}/cancel`),
  downloadUrl: (eid: string) => `${API}/exports/${eid}/download`,
};
