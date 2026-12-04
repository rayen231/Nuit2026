# DocAgent — demo script (≈ 6 minutes)

Setup: `cp .env.example .env` (add `GOOGLE_API_KEY` and/or `GROQ_API_KEY`), then
`cd backend && uv run uvicorn app.main:app` and `cd frontend && pnpm install && pnpm dev` → http://localhost:5173.
On the very first visit the **guided tour starts immediately** (welcome step, then a spotlight walkthrough; a sample report + budget are
prepared in the background); the UI is a slim icon rail + one compact header, with light/dark themes (sun/moon in the rail). It appears (skippable with "Passer"/Esc, "Ne plus afficher" is remembered;
the **?** button reopens it). "Visite guidée avec un exemple" loads a sample report + budget and can launch a real analysis.
Sample files are in `fixtures/` (regenerate with `cd backend && uv run python scripts/make_fixtures.py`).

## 1. Textual audit with parallel agents + independent review (the core)
1. Drop `fixtures/rapport_projet.pdf`. The family is detected (Texte, fr, PDF).
2. Assistant → type **« Fais un audit complet de ce rapport »**. Watch the run view: the orchestrator's plan
   (`parallel`: quality / consistency / completeness), three agents working at the same time, tool calls,
   findings appearing, then the **independent review** (a *different provider* than the authors).
3. Proposals appear **inline in the chat under the answer**: approve/reject/regenerate/edit and apply right there
   (one action at a time: while one runs the others are disabled; a journey bar shows the next step). The **Relecture** tab gives the detailed view: proposals with a word-level diff, 2 alternatives, fact-preservation flags (numbers/dates
   that changed are flagged, not hidden), evidence locations, the reviewer's verdict. Findings tab shows the
   8-dimension quality grid (no invented score: each dimension is explained by findings or marked "non évalué").
4. Approve an option → **Appliquer** → version 1. Try **Modifier à la main** (becomes a new validated proposal)
   and **Autre option…** (regenerates alternatives). Stale proposals are blocked until you *explicitly* rebase.
5. **Historique**: versions (v0 never changes), compare v0/v1, **Restaurer** (creates a new version), exports
   (DOCX/PDF/MD/TXT), full audit trail.

## 2. Cross-document consistency (report vs budget spreadsheet)
Drop `fixtures/budget_projet.xlsx`, open the report, tick **Comparer avec : budget_projet.xlsx** and ask
**« Compare le rapport et le budget »**. The cross-document agent uses deterministic fact matching and reports
conflicts (48 000 / 52 500 / 55 200 €, participants 120 / 150 / 135, 12 000 vs 13 500 …) with evidence quotes from
**both** files; proposals can target either document.

## 3. Datasets
Drop `fixtures/beneficiaires_sales.csv` → « Audite ce fichier et nettoie ce qui peut l'être » → duplicates,
missing/invalid values, mixed dates, outliers; cell-level proposals; row deletion needs an explicit confirmation.

## 4. Forms (never invents data)
Drop `fixtures/demande_inscription.json` (or the fillable `formulaire_adhesion.pdf`) → validation of required /
conditional / invalid / inconsistent fields. Empty fields are reported, not filled. Export JSON or the filled PDF.

## 5. Visual / multimodal
Drop `fixtures/scan_recu_don.png` (or `.pdf`) → OCR with per-region confidence, "à vérifier" flags, tables
recovered. `bilan_ateliers.docx/.pdf` have an embedded chart that is described. In the chat, 📎 attach
`graphique_participants.png` and ask « Quel atelier a le plus de participants ? ».

## 6. Safety invariants to show
- *No agent can modify a document*: only an approved proposal applied by the backend creates a new version.
- *Prompt injection*: document text is data (the agents report instructions found in documents as findings).
- *Approval is consumed once*; stale base versions are refused; every change is audited (append-only log).
