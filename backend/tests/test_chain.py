import asyncio

import pytest
from langchain_core.messages import HumanMessage

from app.llm import chain as chain_mod
from app.llm.chain import ContextOverflow, ModelCallError, ModelChain, Slot
from tests.fakes import scripted


class Err(Exception):
    def __init__(self, msg, status=None):
        super().__init__(msg)
        self.status_code = status


def mk(*models, events=None):
    slots = [Slot(f"p{i}:m", m, m) for i, m in enumerate(models)]
    sleeps: list[float] = []

    async def fake_sleep(s):
        sleeps.append(s)

    c = ModelChain(slots, emit=(lambda e, p: events.append((e, p))) if events is not None else None,
                   sleep=fake_sleep)
    c.sleeps = sleeps
    return c


@pytest.fixture(autouse=True)
def clean_cooldowns():
    chain_mod._COOLDOWNS.clear()


async def test_transient_error_retries_with_backoff_then_succeeds():
    c = mk(scripted(Err("Internal", 500), Err("Internal", 500), "ok"))
    out = await c.ainvoke([HumanMessage("hi")])
    assert out.content == "ok" and len(c.sleeps) == 2


async def test_rate_limit_honours_retry_after_short_wait():
    c = mk(scripted(Err("429 retry in 3s", 429), "ok"))
    assert (await c.ainvoke([HumanMessage("x")])).content == "ok"
    assert c.sleeps == [3.0]


async def test_long_reset_falls_back_and_arms_cooldown():
    events = []
    primary = scripted(Err("429 RESOURCE_EXHAUSTED retry in 300s", 429))
    fallback = scripted("from-groq", "again")
    c = mk(primary, fallback, events=events)
    assert (await c.ainvoke([HumanMessage("x")])).content == "from-groq"
    assert c.sleeps == []  # did not sleep 300s
    assert any(e == "status" and p["kind"] == "fallback" for e, p in events)
    # next call skips the cooling primary entirely
    assert (await c.ainvoke([HumanMessage("y")])).content == "again"
    assert len(primary.calls) == 1


async def test_quota_429_falls_back_immediately():
    c = mk(scripted(Err("exceeded your current quota, requests per day", 429)), scripted("ok"))
    assert (await c.ainvoke([HumanMessage("x")])).content == "ok" and c.sleeps == []


async def test_auth_error_falls_back_but_last_slot_raises():
    c = mk(scripted(Err("Invalid API key", 401)), scripted(Err("Invalid API key", 401)))
    with pytest.raises(ModelCallError) as e:
        await c.ainvoke([HumanMessage("x")])
    assert e.value.error.reason.value == "auth"


async def test_context_overflow_is_signalled_not_retried():
    c = mk(scripted(Err("maximum context length is 8192 tokens", 400)), scripted("never"))
    with pytest.raises(ContextOverflow):
        await c.ainvoke([HumanMessage("x")])


async def test_exhausted_retries_then_fallback():
    c = mk(scripted(*[Err("overloaded", 503)] * 4), scripted("ok"))
    assert (await c.ainvoke([HumanMessage("x")])).content == "ok"
    assert len(c.sleeps) == 3


async def test_cancellation_propagates_and_is_not_retried():
    from langchain_core.messages import AIMessage
    from langchain_core.runnables import RunnableLambda

    started = asyncio.Event()

    async def slow(_):
        started.set()
        await asyncio.sleep(30)
        return AIMessage(content="late")

    runnable = RunnableLambda(lambda v: v, afunc=slow)
    fallback = scripted("must-not-run")
    c = mk(runnable, fallback)
    task = asyncio.create_task(c.ainvoke([HumanMessage("x")]))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert fallback.calls == [] and c.sleeps == []


async def test_concurrency_cap_is_per_call(monkeypatch):
    monkeypatch.setenv("MAX_CONCURRENT_LLM_CALLS", "2")
    from app.config import get_settings
    get_settings.cache_clear()
    chain_mod._SEMAPHORES.clear()
    running = peak = 0

    def slow(_):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        import time
        time.sleep(0.05)
        running -= 1
        return "ok"

    c = mk(*[scripted(slow) for _ in range(1)])
    models = [scripted(slow) for _ in range(5)]
    chains = [mk(m) for m in models]
    await asyncio.gather(*[ch.ainvoke([HumanMessage("x")]) for ch in chains])
    assert c is not None and peak <= 2
    get_settings.cache_clear()
