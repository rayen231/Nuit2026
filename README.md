# DocAgent

Multi-agent document intelligence showcase (Nuit de l'Info 2026).
Plan and decisions: [docs/PLAN.md](docs/PLAN.md).

## Run

```bash
cp .env.example .env          # add GOOGLE_API_KEY and/or GROQ_API_KEY
cd backend && uv run uvicorn app.main:app --reload   # http://localhost:8000/health
cd frontend && pnpm install && pnpm dev               # http://localhost:5173
```

Models are configured only in `models.yaml` (roles -> provider/model).

## Try the document pipeline (stage 1)

```bash
cd backend && uv run python scripts/make_fixtures.py        # regenerates ../fixtures
curl -F "file=@fixtures/rapport_projet.pdf" localhost:8000/documents/upload
curl localhost:8000/documents                               # list
curl localhost:8000/documents/<id>/structure                # outline + elements with IDs/pages
curl localhost:8000/documents/<id>/versions                 # version 0 = initial extraction
```

Supported: PDF (born-digital, scanned, fillable forms), DOCX, TXT, MD, CSV/TSV/XLSX, JSON forms and images (OCR + description via Gemini vision, per-region confidence, embedded images in PDF/DOCX described). Images are read-only. Data lives in `./data` (git-ignored).

## Use the app

A guided scenario is in [docs/DEMO.md](docs/DEMO.md). In short:

Open http://localhost:5173, drop `fixtures/rapport_projet.pdf`, click the suggested analysis, watch the
agents work live, then review proposals in **Relecture** (diff, alternatives, evidence), approve,
apply (creates a new version), and export from **Historique**. Nothing changes without your approval.

## Checks

```bash
cd backend && uv run pytest -q && uv run ruff check .
cd backend && uv run python scripts/ping_model.py [role]   # real model call
cd backend && uv run python scripts/live_agent_check.py     # real tool-calling agent on each provider
cd backend && uv run python scripts/live_task_check.py beneficiaires_sales.csv -m "Audite ce fichier"   # full live run (temp server)
cd backend && uv run python scripts/ping_model.py --force-fallback   # test Groq fallback
```
