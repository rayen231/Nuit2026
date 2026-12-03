"""Ask a logical role for a reply. Usage: uv run python scripts/ping_model.py [role] [--force-fallback]"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from langchain_core.runnables import RunnableLambda

from app.llm.router import _build, build_chain, get_chat_model, limit_concurrency, load_roles


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    role = args[0] if args else "orchestrator"
    prompt = "Réponds par un seul mot : prêt ?"
    if "--force-fallback" in sys.argv:
        cfg = load_roles()[role]
        assert cfg.fallback, f"role {role} has no fallback"

        def boom(_):
            raise RuntimeError("forced primary failure")

        model = limit_concurrency(build_chain(RunnableLambda(boom), _build(cfg.fallback, None)))
    else:
        model = get_chat_model(role)
    print(model.invoke(prompt).content)


if __name__ == "__main__":
    main()
