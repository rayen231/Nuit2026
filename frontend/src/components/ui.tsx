import { diffWords } from "diff";
import type { ReactNode } from "react";

export function Badge({ kind, children }: { kind?: string; children: ReactNode }) {
  return <span className={`badge ${kind ?? ""}`}>{children}</span>;
}

const STATUS_LABEL: Record<string, string> = {
  pending_review: "Suggestion", approved: "Approuvée", applied: "Appliquée", rejected: "Rejetée",
  failed: "Échec", cancelled: "Annulée", expired: "Expirée", running: "En cours", queued: "En attente",
  completed: "Terminé", open: "Ouvert", acknowledged: "Pris en compte", dismissed: "Écarté", resolved: "Résolu",
};
export const statusLabel = (s: string) => STATUS_LABEL[s] ?? s;

export function StatusBadge({ status }: { status: string }) {
  return <Badge kind={`st-${status}`}>{statusLabel(status)}</Badge>;
}

/** Word-level tracked-change rendering of `before` -> `after`. */
export function DiffText({ before, after, side }: { before: string; after: string; side: "both" | "before" | "after" }) {
  const parts = diffWords(before, after);
  return (
    <p className="difftext">
      {parts.map((p, i) => {
        if (p.added) return side === "before" ? null : <ins key={i}>{p.value}</ins>;
        if (p.removed) return side === "after" ? null : <del key={i}>{p.value}</del>;
        return <span key={i}>{p.value}</span>;
      })}
    </p>
  );
}

const REVIEW_LABEL: Record<string, string> = { supported: "revue : étayé", needs_attention: "revue : à vérifier", unsupported: "revue : non étayé" };
export function ReviewBadge({ review }: { review?: { verdict: string; reason: string; reviewer: string; independent?: boolean } | null }) {
  if (!review) return null;
  const kind = review.verdict === "supported" ? "ok" : review.verdict === "needs_attention" ? "warn" : "sev-high";
  return <span title={`${review.reason} (${review.reviewer})`}><Badge kind={kind}>🔎 {REVIEW_LABEL[review.verdict] ?? review.verdict}{review.independent === false ? " (même fournisseur)" : ""}</Badge></span>;
}

/** Minimal inline markdown for chat bubbles: **bold** only (plain text otherwise, never raw HTML). */
export function RichText({ text }: { text: string }) {
  return <>{text.split(/(\*\*[^*]+\*\*)/g).map((part, i) => /^\*\*[^*]+\*\*$/.test(part) ? <b key={i}>{part.slice(2, -2)}</b> : <span key={i}>{part}</span>)}</>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty">{children}</div>;
}

export const fmtDate = (iso: string) =>
  new Date(iso).toLocaleString("fr-FR", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });
