"""Role -> chat model routing with provider fallback and a global concurrency cap."""
import asyncio
from functools import lru_cache
from typing import Any

import yaml
from langchain.chat_models import init_chat_model
from langchain_core.runnables import Runnable, RunnableLambda
from pydantic import BaseModel

from app.config import get_settings
from app.llm.chain import ModelChain, Slot


class ModelSpec(BaseModel):
    provider: str
    model: str


class RoleConfig(BaseModel):
    primary: ModelSpec
    fallback: ModelSpec | None = None


@lru_cache
def load_roles() -> dict[str, RoleConfig]:
    raw = yaml.safe_load(get_settings().models_config_path.read_text())
    return {name: RoleConfig(**cfg) for name, cfg in raw["roles"].items()}


@lru_cache
def _semaphore() -> asyncio.Semaphore:
    return asyncio.Semaphore(get_settings().max_concurrent_llm_calls)


def limit_concurrency(runnable: Runnable, semaphore: asyncio.Semaphore | None = None) -> Runnable:
    """Wrap a runnable so at most N async calls run at once (free-tier rate limits)."""

    async def _acall(value: Any, config=None):
        async with semaphore or _semaphore():
            return await runnable.ainvoke(value, config)

    return RunnableLambda(lambda v, config=None: runnable.invoke(v, config), afunc=_acall)


def _build(spec: ModelSpec, tools: list | None) -> Runnable:
    model = init_chat_model(spec.model, model_provider=spec.provider)
    return model.bind_tools(tools) if tools else model


def build_chain(primary: Runnable, fallback: Runnable | None) -> Runnable:
    return primary.with_fallbacks([fallback]) if fallback else primary


def get_chat_model(role: str, tools: list | None = None) -> Runnable:
    """Simple chat model for a role (primary + with_fallbacks). Agents use get_model_chain."""
    cfg = load_roles()[role]
    primary = _build(cfg.primary, tools)
    fallback = _build(cfg.fallback, tools) if cfg.fallback else None
    return build_chain(primary, fallback)


def get_model_chain(role: str, tools: list | None = None, emit=None) -> ModelChain:
    """Agent-grade chain: classified retries, fallback, cooldown, streaming, call-level limit.

    A slot whose provider key is missing is dropped (so Groq-only or Gemini-only still works).
    """
    cfg = load_roles()[role]
    slots: list[Slot] = []
    errors: list[str] = []
    for spec in [cfg.primary, cfg.fallback]:
        if spec is None:
            continue
        try:
            slots.append(Slot(f"{spec.provider}:{spec.model}", _build(spec, tools), _build(spec, None)))
        except Exception as exc:  # noqa: BLE001 - e.g. missing API key
            errors.append(f"{spec.provider}:{spec.model}: {exc}")
    if not slots:
        raise RuntimeError(f"No usable model for role '{role}': {errors}")
    return ModelChain(slots, emit=emit)
