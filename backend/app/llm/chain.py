"""ModelChain: ordered model slots with classified retry, fallback, cooldown and streaming.

Concurrency is capped per call (not by wrapping the runnable) so token streaming still works.
"""
import asyncio
import time
import weakref
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.runnables import Runnable

from app.config import get_settings
from app.llm.errors import ClassifiedError, Reason, classify_error, jittered_backoff

MAX_RETRIES = 3
MAX_INLINE_WAIT = 20.0  # longer provider reset hints -> fall back instead of sleeping

Emit = Callable[[str, dict], None]


class ContextOverflow(Exception):
    def __init__(self, error: ClassifiedError):
        super().__init__(error.message)
        self.error = error


class ModelCallError(Exception):
    def __init__(self, error: ClassifiedError):
        super().__init__(error.message)
        self.error = error


@dataclass
class Slot:
    name: str  # "provider:model"
    bound: Runnable  # with tools
    bare: Runnable  # without tools (forced final answers, summaries)


@dataclass
class _Cooldown:
    until: float = 0.0
    streak: int = 0


_COOLDOWNS: dict[str, _Cooldown] = {}
_SEMAPHORES: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore]" = (
    weakref.WeakKeyDictionary()
)


def get_semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    if loop not in _SEMAPHORES:
        _SEMAPHORES[loop] = asyncio.Semaphore(get_settings().max_concurrent_llm_calls)
    return _SEMAPHORES[loop]


def text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            p if isinstance(p, str) else p.get("text", "") for p in content
            if isinstance(p, str | dict)
        )
    return str(content or "")


@dataclass
class ModelChain:
    slots: list[Slot]
    emit: Emit | None = None
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    clock: Callable[[], float] = time.monotonic
    last_slot: str = field(default="", init=False)

    def _say(self, event: str, **payload: Any) -> None:
        if self.emit:
            self.emit(event, payload)

    def cooling(self, slot: Slot) -> bool:
        cd = _COOLDOWNS.get(slot.name)
        return bool(cd and cd.until > self.clock())

    def _arm_cooldown(self, slot: Slot, retry_after: float | None) -> None:
        cd = _COOLDOWNS.setdefault(slot.name, _Cooldown())
        cd.streak += 1
        secs = retry_after if retry_after else min(60 * 2 ** (cd.streak - 1), 4 * 3600)
        cd.until = self.clock() + secs

    async def _one(self, slot: Slot, messages: list[BaseMessage], use_tools: bool, on_delta) -> AIMessage:
        runnable = slot.bound if use_tools else slot.bare
        acc = None
        async with get_semaphore():
            async for chunk in runnable.astream(messages):
                acc = chunk if acc is None else acc + chunk
                if on_delta and (t := text_of(chunk.content)):
                    on_delta(t)
        if acc is None:
            return AIMessage(content="")
        return AIMessage(
            content=text_of(acc.content),
            tool_calls=getattr(acc, "tool_calls", []) or [],
            invalid_tool_calls=getattr(acc, "invalid_tool_calls", []) or [],
            additional_kwargs=getattr(acc, "additional_kwargs", {}) or {},
            response_metadata=getattr(acc, "response_metadata", {}) or {},
            usage_metadata=getattr(acc, "usage_metadata", None),
            id=getattr(acc, "id", None),
        )

    async def ainvoke(
        self, messages: list[BaseMessage], *, use_tools: bool = True, on_delta=None,
        start_slot: int = 0,
    ) -> AIMessage:
        order = list(range(start_slot, len(self.slots)))
        live = [i for i in order if not self.cooling(self.slots[i])]
        if live and len(live) < len(order):
            self._say("status", kind="cooldown_skip",
                      skipped=[self.slots[i].name for i in order if i not in live])
        order = live or order[-1:]  # everything cooling: still try the last resort
        last: ClassifiedError | None = None
        for pos, idx in enumerate(order):
            slot = self.slots[idx]
            attempt = 0
            while True:
                attempt += 1
                try:
                    msg = await self._one(slot, messages, use_tools, on_delta)
                    self.last_slot = slot.name
                    _COOLDOWNS.pop(slot.name, None)
                    return msg
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    c = classify_error(exc)
                    if c.reason == Reason.cancelled:
                        raise asyncio.CancelledError from exc
                    last = c
                    self._say("status", kind="model_error", model=slot.name, reason=c.reason.value,
                              attempt=attempt, message=c.message[:300])
                    if c.reason == Reason.context_overflow:
                        raise ContextOverflow(c) from exc
                    has_next = pos + 1 < len(order)
                    if c.retryable and attempt <= MAX_RETRIES:
                        wait = c.retry_after if c.retry_after is not None else jittered_backoff(attempt)
                        if c.retry_after is not None and c.retry_after > MAX_INLINE_WAIT and has_next:
                            self._arm_cooldown(slot, c.retry_after)
                            self._say("status", kind="fallback", from_model=slot.name,
                                      to_model=self.slots[order[pos + 1]].name)
                            break
                        await self.sleep(min(wait, 60.0))
                        continue
                    if c.reason in (Reason.rate_limit, Reason.billing, Reason.overloaded):
                        self._arm_cooldown(slot, c.retry_after)
                    if c.should_fallback and has_next:
                        self._say("status", kind="fallback", from_model=slot.name,
                                  to_model=self.slots[order[pos + 1]].name)
                        break
                    raise ModelCallError(c) from exc
            # fell out of while via break -> next slot
        raise ModelCallError(last or classify_error(RuntimeError("no model available")))
