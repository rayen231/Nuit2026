"""Role -> chat model routing with provider fallback and a global concurrency cap."""
import asyncio
from functools import lru_cache
from typing import Any

import yaml
from langchain.chat_models import init_chat_model
from langchain_core.runnables import Runnable, RunnableLambda
from pydantic import BaseModel

from app.config import get_settings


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
    """Chat model for a logical role: primary with automatic fallback, concurrency-limited.

    Tools are bound to each model before fallbacks are attached.
    """
    cfg = load_roles()[role]
    primary = _build(cfg.primary, tools)
    fallback = _build(cfg.fallback, tools) if cfg.fallback else None
    return limit_concurrency(build_chain(primary, fallback))
