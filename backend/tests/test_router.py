import asyncio

from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.runnables import RunnableLambda

from app.llm.router import build_chain, limit_concurrency, load_roles


def test_models_yaml_has_required_roles():
    roles = load_roles()
    for role in ["orchestrator", "textual_analysis", "verification", "vision"]:
        assert role in roles


def test_fallback_used_when_primary_fails():
    def boom(_):
        raise RuntimeError("429 rate limited")

    chain = build_chain(RunnableLambda(boom), FakeListChatModel(responses=["from-fallback"]))
    assert chain.invoke("hi").content == "from-fallback"


async def test_concurrency_cap():
    sem = asyncio.Semaphore(2)
    running = peak = 0

    async def work(_):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.02)
        running -= 1
        return "ok"

    limited = limit_concurrency(RunnableLambda(lambda v: v, afunc=work), sem)
    await asyncio.gather(*[limited.ainvoke(i) for i in range(6)])
    assert peak == 2
