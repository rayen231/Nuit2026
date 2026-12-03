"""Live smoke: run the hardened agent with a real tool on each provider slot. Usage: uv run python scripts/live_agent_check.py"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from langchain_core.tools import tool  # noqa: E402

from app.llm.chain import ModelChain  # noqa: E402
from app.llm.router import get_model_chain  # noqa: E402
from intelligence.runtime.agent import AgentRunner  # noqa: E402


@tool
def get_budget_total(section: str) -> str:
    """Return the budget total (euros) stated in a document section."""
    return '{"section": "%s", "total_euros": 48000, "element_id": "e0009"}' % section


async def check(role: str, slot: int) -> None:
    full = get_model_chain(role, [get_budget_total])
    chain = ModelChain([full.slots[slot]], emit=lambda e, p: print("   ", e, p))
    runner = AgentRunner("live", "Tu es un assistant. Utilise les outils pour répondre, en français.",
                         chain, [get_budget_total], emit=lambda e, p: print("   ", e, {k: v for k, v in p.items() if k != "text"}))
    res = await runner.run("Quel est le budget total de la section Budget ? Cite l'element_id.")
    print(f"[{chain.slots[0].name}] exit={res.exit_reason} iterations={res.iterations} tokens~{res.tokens}")
    print("   answer:", res.text.strip()[:200])


async def main() -> None:
    for slot in (0, 1):
        try:
            await check("orchestrator", slot)
        except Exception as exc:  # noqa: BLE001
            print(f"slot {slot} FAILED: {type(exc).__name__}: {str(exc)[:300]}")


asyncio.run(main())
