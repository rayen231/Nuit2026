"""Fake chat models for tests: scripted replies / errors, no network."""
from collections.abc import Callable
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field


def fake_chat(*responses: str) -> FakeListChatModel:
    return FakeListChatModel(responses=list(responses))


class ScriptedChat(BaseChatModel):
    """Plays a script: each entry is an AIMessage, an Exception to raise, or a callable(messages)."""

    script: list[Any]
    calls: list[list[BaseMessage]] = Field(default_factory=list)
    tools_bound: bool = False

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):  # tools are ignored: the script decides
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        self.calls.append(list(messages))
        if not self.script:
            raise AssertionError("ScriptedChat script exhausted")
        step = self.script.pop(0)
        if isinstance(step, BaseException):
            raise step
        if isinstance(step, Callable):
            step = step(messages)
        if isinstance(step, str):
            step = AIMessage(content=step)
        return ChatResult(generations=[ChatGeneration(message=step)])


def scripted(*steps: Any) -> ScriptedChat:
    return ScriptedChat(script=list(steps), calls=[])


def tool_call(name: str, args: dict, id: str = "c1") -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": id, "type": "tool_call"}])
