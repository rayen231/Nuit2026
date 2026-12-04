import { useCallback, useEffect, useRef, useState } from "react";
import { api, type Doc, type Finding, type Proposal, type QualityDim } from "./api";
import { useToast } from "./toast";

/**
 * Shared controller for proposals/findings of one document.
 * ONE action at a time (global lock): while an approve/apply/regenerate runs, every other action is
 * disabled, so a user cannot spam the backend; only the clicked button shows progress.
 */
export function useProposals(doc: Doc, refreshKey: number, onChanged: () => void) {
  const toast = useToast();
  const [proposals, setProposals] = useState<Proposal[]>([]);
  const [findings, setFindings] = useState<Finding[]>([]);
  const [dims, setDims] = useState<QualityDim[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [lock, setLock] = useState<string | null>(null);
  const lockRef = useRef<string | null>(null);

  const reload = useCallback(async () => {
    try {
      const [p, f, q] = await Promise.all([api.proposals(doc.id), api.findings(doc.id), api.quality(doc.id)]);
      setProposals(p); setFindings(f); setDims(q.dimensions);
    } finally { setLoaded(true); }
  }, [doc.id]);

  useEffect(() => { setLoaded(false); void reload(); }, [reload, refreshKey]);

  /** Run one exclusive action. Returns true on success. Ignored while another action is running. */
  const run = useCallback(async (key: string, fn: () => Promise<unknown>, okMessage?: string): Promise<boolean> => {
    if (lockRef.current) return false;
    lockRef.current = key; setLock(key);
    try {
      await fn();
      await reload();
      onChanged();
      if (okMessage) toast.success(okMessage);
      return true;
    } catch (e) {
      toast.error((e as Error).message);
      return false;
    } finally { lockRef.current = null; setLock(null); }
  }, [reload, onChanged, toast]);

  const patch = (r: Proposal) => setProposals((ps) => ps.map((p) => (p.id === r.id ? r : p)));

  const actions = {
    approve: (pid: string, alt: string, confirm: boolean) =>
      run(`${pid}:approve`, async () => patch(await api.approve(pid, alt, confirm)), "Option approuvée. Il reste à l'appliquer."),
    reject: (pid: string) => run(`${pid}:reject`, () => api.reject(pid), "Proposition rejetée."),
    regenerate: (pid: string, instruction: string) => run(`${pid}:regen`, () => api.regenerate(pid, instruction), "Nouvelles options générées."),
    manual: (pid: string, text: string) => run(`${pid}:manual`, () => api.manualEdit(pid, text), "Votre version est devenue une proposition à approuver."),
    apply: (p: Proposal, rebase: boolean) =>
      run(`${p.id}:${rebase ? "rebase" : "apply"}`, async () => { const r = await api.apply(doc.id, [p.id], rebase); toast.success(`Version ${r.version} créée.`); }),
    applyMany: (ids: string[], approveFirst: { id: string; alt: string; confirm: boolean }[]) =>
      run("bulk", async () => {
        for (const a of approveFirst) await api.approve(a.id, a.alt, a.confirm);
        const r = await api.apply(doc.id, ids);
        toast.success(`Version ${r.version} créée (${r.applied.length} modification${r.applied.length > 1 ? "s" : ""}).`);
      }),
    finding: (fid: string, status: string) => run(`finding:${fid}`, () => api.setFindingStatus(fid, status)),
  };

  return { proposals, findings, dims, loaded, lock, actions, reload };
}
export type ProposalsCtl = ReturnType<typeof useProposals>;
