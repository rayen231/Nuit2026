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

## Checks

```bash
cd backend && uv run pytest -q && uv run ruff check .
cd backend && uv run python scripts/ping_model.py [role]   # real model call
cd backend && uv run python scripts/ping_model.py --force-fallback   # test Groq fallback
```
